from __future__ import annotations

import asyncio
import json
from typing import Any

from sqlalchemy import select

from backend.core.config import get_settings
from backend.core.crypto import decrypt_secret
from backend.db.session import session_scope
from backend.integrations.llm import (
    LLMError,
    chat_completion,
    chat_completion_stream,
    extract_assistant_text,
)
from backend.runtime.context import maybe_compress_messages
from backend.runtime.hitl import consume_pending_messages
from backend.runtime.metrics import incr
from backend.runtime.skills_loader import load_skills_prompt
from backend.models.agent import Agent, ModelConfig, Tool
from backend.repositories.task_repo import TaskRepository
from backend.runtime.approvals import request_and_wait_approval
from backend.runtime.delivery import (
    finalize_delivery,
    forced_delivery_prompt,
    infer_delivery_kind,
    is_incomplete_turn,
    list_artifact_names,
)
from backend.runtime.memory import format_for_prompt, search as memory_search
from backend.runtime.errors import CancelledError
from backend.runtime.events import emit_event
from backend.runtime.tools.registry import (
    TOOL_DEFINITIONS,
    ensure_sandbox,
    execute_tool,
    openai_tools_schema,
    tool_risk,
)


async def _status(task_id: str) -> str | None:
    async with session_scope() as session:
        return await TaskRepository(session).get_status(task_id)


async def _ensure_not_cancelled(task_id: str) -> None:
    if await _status(task_id) == "cancelling":
        raise CancelledError()


def _parse_allowlist(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(x) for x in data]
    except json.JSONDecodeError:
        pass
    return []


async def _load_context(agent_name: str) -> tuple[Agent | None, ModelConfig | None, list[Tool]]:
    async with session_scope() as session:
        agent = (
            await session.execute(select(Agent).where(Agent.name == agent_name))
        ).scalar_one_or_none()
        model: ModelConfig | None = None
        if agent and agent.model_config_id:
            model = await session.get(ModelConfig, agent.model_config_id)
        if model is None or not model.enabled:
            model = (
                await session.execute(
                    select(ModelConfig)
                    .where(ModelConfig.enabled.is_(True))
                    .order_by(ModelConfig.is_default.desc(), ModelConfig.created_at.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        tools = list(
            (
                await session.execute(select(Tool).where(Tool.enabled.is_(True)).order_by(Tool.name))
            ).scalars().all()
        )
        if agent is not None:
            session.expunge(agent)
        if model is not None:
            session.expunge(model)
        for t in tools:
            session.expunge(t)
        return agent, model, tools


async def _list_agent_names() -> list[str]:
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(Agent.name).where(Agent.enabled.is_(True)).order_by(Agent.sort_order.asc())
            )
        ).scalars().all()
        return list(rows)


def _tools_for_agent(agent: Agent | None, db_tools: list[Tool]) -> tuple[set[str], list[dict[str, Any]], dict[str, Any]]:
    allowlist = _parse_allowlist(agent.tool_allowlist if agent else "[]")
    enabled_names = {t.name for t in db_tools}
    builtin_names = {t["name"] for t in TOOL_DEFINITIONS}
    if allowlist:
        allowed = set(allowlist) & enabled_names & builtin_names
    else:
        allowed = enabled_names & builtin_names
    if not allowed:
        allowed = {t["name"] for t in TOOL_DEFINITIONS}

    # Orchestrators always get handoff; specialists get it only if allowlisted/empty
    if not allowlist or "handoff_to_agent" in allowlist or (agent and "Orchestrator" in agent.name):
        allowed.add("handoff_to_agent")

    mcp_configs = {
        t.name: json.loads(t.config_json or "{}")
        for t in db_tools
        if t.kind == "mcp" and t.name in (set(allowlist) if allowlist else {t.name for t in db_tools})
    }
    for mcp_name in mcp_configs:
        allowed.add(mcp_name)

    tools_schema = openai_tools_schema(allowed)
    for t in db_tools:
        if t.kind != "mcp" or t.name not in allowed:
            continue
        cfg = mcp_configs.get(t.name) or {}
        params = cfg.get("input_schema") if isinstance(cfg.get("input_schema"), dict) else None
        if not params:
            params = {
                "type": "object",
                "properties": {"payload": {"type": "object"}},
                "additionalProperties": True,
            }
        desc = t.description or cfg.get("remote_description") or f"MCP tool {t.name}"
        tools_schema.append(
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": str(desc),
                    "parameters": params,
                },
            }
        )
    return allowed, tools_schema, mcp_configs


async def _emit(
    task_id: str,
    event_type: str,
    title: str,
    content: str = "",
    *,
    agent: str = "",
    payload: dict[str, Any] | None = None,
    log_level: str = "info",
    log: bool = True,
) -> None:
    data = dict(payload or {})
    if agent:
        data.setdefault("agent", agent)
        data.setdefault("lane", agent)
    await emit_event(
        task_id,
        event_type,
        title=title,
        content=content,
        payload=data,
        log_level=log_level,
        log=log and event_type != "thought_delta",
    )


async def run_demo_agent(task_id: str, agent: str, name: str, description: str) -> str:
    """Product-demo path: shows multi-agent handoff + tools + artifact on the timeline."""
    ensure_sandbox()
    await _emit(task_id, "status", "工作台启动", f"目标：{name}", agent=agent)
    await asyncio.sleep(0.35)
    await _ensure_not_cancelled(task_id)

    await _emit(
        task_id,
        "thought",
        "Orchestrator 规划",
        "拆解为：调研 → 整理 → 交付产物",
        agent="Orchestrator",
        payload={"phase": "plan"},
    )
    await asyncio.sleep(0.35)

    await _emit(
        task_id,
        "handoff",
        "交接 → Research Agent",
        "请检索公开资料并提炼要点",
        agent="Orchestrator",
        payload={"from_agent": "Orchestrator", "to_agent": "Research Agent"},
    )
    await asyncio.sleep(0.35)
    await _ensure_not_cancelled(task_id)

    await _emit(
        task_id,
        "tool_call",
        "web_search",
        name,
        agent="Research Agent",
        payload={"tool": "web_search", "arguments": {"query": name}},
    )
    _ok, search = await execute_tool(task_id, "web_search", {"query": name, "limit": 3})
    await _emit(
        task_id,
        "tool_result",
        "web_search 完成",
        search[:1200],
        agent="Research Agent",
        payload={"tool": "web_search", "ok": _ok},
        log_level="success" if _ok else "warn",
    )
    await asyncio.sleep(0.25)
    await _ensure_not_cancelled(task_id)

    await _emit(
        task_id,
        "handoff",
        "交接 → Developer Agent",
        "请把调研整理成可交付文档",
        agent="Research Agent",
        payload={"from_agent": "Research Agent", "to_agent": "Developer Agent"},
    )
    await asyncio.sleep(0.3)

    body = (
        f"# {name}\n\n"
        f"> 由多 Agent 编排演示生成（Orchestrator → Research → Developer）\n\n"
        f"## 任务说明\n\n{description or '无补充说明'}\n\n"
        f"## 调研摘要\n\n{search[:1500]}\n\n"
        "## 交付说明\n\n"
        "- 已演示横向时间轴所需的 handoff / tool / artifact 事件\n"
        "- 配置真实模型后，将由 LLM 自主决定工具与交接\n"
    )
    await _emit(
        task_id,
        "tool_call",
        "write_file",
        "reports/demo-delivery.md",
        agent="Developer Agent",
        payload={"tool": "write_file", "arguments": {"path": "reports/demo-delivery.md"}},
    )
    _ok, written = await execute_tool(
        task_id,
        "write_file",
        {"path": "reports/demo-delivery.md", "content": body},
    )
    await _emit(
        task_id,
        "tool_result",
        "write_file 完成",
        written,
        agent="Developer Agent",
        payload={"tool": "write_file", "ok": _ok},
        log_level="success" if _ok else "warn",
    )
    await _emit(
        task_id,
        "final",
        "交付完成",
        "多 Agent 演示流程结束，产物已就绪。",
        agent="Orchestrator",
        log_level="success",
    )
    return body


async def run_llm_agent(task_id: str, agent_name: str, name: str, description: str) -> str:
    settings = get_settings()
    ensure_sandbox()
    current_agent_name = agent_name
    agent, model, db_tools = await _load_context(current_agent_name)
    if model is None:
        raise LLMError("未配置可用模型，请先在系统设置中添加模型")

    available_agents = await _list_agent_names()
    allowed, tools_schema, mcp_configs = _tools_for_agent(agent, db_tools)
    handoff_depth = 0
    max_handoffs = 4

    def _system_prompt(a: Agent | None, aname: str) -> str:
        base = a.system_prompt if a and a.system_prompt else f"你是 {aname}。"
        roster = "、".join(available_agents) or "（无）"
        skills = load_skills_prompt()
        return (
            base
            + "\n\n你是具备工具调用能力的 Agent Runtime 执行者（不是聊天客服）。"
            f"可用 Agent 名录：{roster}。"
            "\n\n【执行铁律】\n"
            "1. 默认直接交付；仅当缺少关键信息时用 ask_user。\n"
            "2. 需要同事时必须真正调用 handoff_to_agent 或 spawn_agents（并行）。\n"
            "3. 页面/网站 → write_file 写完整 .html（必要时 .css/.js）。\n"
            "4. 代码/脚本 → write_file 写对应扩展名；调研说明才用 .md。\n"
            "5. 口头描述 ≠ 交付；没有工具调用或可下载文件就不算完成。\n"
            "6. 不要伪造工具结果。"
            + (f"\n\n{skills}" if skills else "")
        )

    api_key = decrypt_secret(model.api_key_encrypted) if model.api_key_encrypted else ""
    delivery_kind = infer_delivery_kind(f"{name}\n{description}")
    memories = await memory_search(f"{name}\n{description}")
    memory_block = format_for_prompt(memories)
    user_content = (
        f"任务名称：{name}\n"
        f"任务说明：{description or '（无补充说明）'}\n\n"
        "请直接执行到最终交付为止：需要交接就调用 handoff_to_agent，"
        "可并行时用 spawn_agents；需要写页面/代码就调用 write_file。"
        "不要只输出规划。"
    )
    if memory_block:
        user_content = f"{user_content}\n\n{memory_block}"

    # Multimodal: optional image_urls on the task
    image_urls: list[str] = []
    try:
        async with session_scope() as session:
            from backend.models.task import Task as TaskModel

            trow = await session.get(TaskModel, task_id)
            if trow and trow.image_urls_json:
                image_urls = json.loads(trow.image_urls_json or "[]")
                if not isinstance(image_urls, list):
                    image_urls = []
    except Exception:  # noqa: BLE001
        image_urls = []

    if image_urls:
        content_parts: list[dict[str, Any]] = [{"type": "text", "text": user_content}]
        for u in image_urls[:5]:
            if isinstance(u, str) and u.startswith(("http://", "https://", "data:")):
                content_parts.append({"type": "image_url", "image_url": {"url": u}})
        first_user: dict[str, Any] = {"role": "user", "content": content_parts}
    else:
        first_user = {"role": "user", "content": user_content}

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _system_prompt(agent, current_agent_name)},
        first_user,
    ]

    await _emit(
        task_id,
        "status",
        "Agent Runtime 启动",
        f"{current_agent_name} · {model.name} ({model.model_name}) · 工具 {len(tools_schema)}",
        agent=current_agent_name,
    )

    final_text = ""
    nudge_count = 0
    max_nudges = 3
    for step in range(1, settings.agent_max_steps + 1):
        await _ensure_not_cancelled(task_id)
        # HITL: inject any pending user messages
        pending_msgs = await consume_pending_messages(task_id)
        for pm in pending_msgs:
            messages.append({"role": "user", "content": f"【用户追加】\n{pm}"})
            await _emit(
                task_id,
                "status",
                "注入用户消息",
                pm[:2000],
                agent=current_agent_name,
                payload={"hitl": True},
            )

        messages = maybe_compress_messages(messages)
        await _emit(
            task_id,
            "thought",
            f"Step {step}",
            f"{current_agent_name} 正在决策…",
            agent=current_agent_name,
            payload={"step": step},
        )
        incr("agent_steps")
        stream_buf: list[str] = []

        async def _on_delta(piece: str) -> None:
            stream_buf.append(piece)
            if sum(len(x) for x in stream_buf) >= 80:
                chunk = "".join(stream_buf)
                stream_buf.clear()
                await _emit(
                    task_id,
                    "thought_delta",
                    "流式输出",
                    chunk,
                    agent=current_agent_name,
                    payload={"stream": True},
                    log_level="info",
                )

        message = await chat_completion_stream(
            base_url=model.base_url,
            api_key=api_key,
            model=model.model_name,
            messages=messages,
            temperature=float(model.temperature or "0.2"),
            max_tokens=model.max_tokens,
            tools=tools_schema or None,
            on_delta=_on_delta,
        )
        if stream_buf:
            await _emit(
                task_id,
                "thought_delta",
                "流式输出",
                "".join(stream_buf),
                agent=current_agent_name,
                payload={"stream": True},
            )
        # Keep only serializable chat fields in history
        history_msg = {
            "role": message.get("role") or "assistant",
            "content": message.get("content"),
        }
        if message.get("tool_calls"):
            history_msg["tool_calls"] = message["tool_calls"]
        messages.append(history_msg)

        content = extract_assistant_text(message)
        tool_calls = message.get("tool_calls") or []
        finish_reason = message.get("_finish_reason") or ""

        if content:
            await _emit(
                task_id,
                "thought",
                "思考",
                content[:4000],
                agent=current_agent_name,
            )

        # Text-only turn: only finish if we already have a real deliverable / extractable files
        if content and not tool_calls:
            existing_names = await list_artifact_names(task_id)
            incomplete = is_incomplete_turn(
                content,
                artifact_names=existing_names,
                task_hint=f"{name}\n{description}",
            )
            if incomplete and nudge_count < max_nudges and step < settings.agent_max_steps:
                nudge_count += 1
                await _emit(
                    task_id,
                    "status",
                    "继续执行",
                    "检测到仅有规划/口头交接，尚未最终交付。Runtime 自动催促继续（不向用户确认）。",
                    agent=current_agent_name,
                    payload={"nudge": nudge_count},
                    log_level="warn",
                )
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "不要向用户确认。你上一轮没有完成最终交付："
                            "若需同事，立刻调用 handoff_to_agent（例如 Developer Agent）；"
                            "若你自己能做，立刻 write_file 写出 index.html 或对应代码文件。"
                            "禁止再次只输出规划。"
                        ),
                    }
                )
                continue

            # Last resort: still incomplete → demand concrete deliverable once
            if incomplete:
                await _emit(
                    task_id,
                    "status",
                    "强制交付",
                    "多次未完成交接/写文件，改为要求直接产出最终文件。",
                    agent=current_agent_name,
                    log_level="warn",
                )
                messages.append(
                    {
                        "role": "user",
                        "content": forced_delivery_prompt(name, delivery_kind),
                    }
                )
                forced = await chat_completion(
                    base_url=model.base_url,
                    api_key=api_key,
                    model=model.model_name,
                    messages=messages,
                    temperature=float(model.temperature or "0.2"),
                    max_tokens=model.max_tokens,
                    tools=tools_schema or None,
                )
                forced_calls = forced.get("tool_calls") or []
                forced_text = extract_assistant_text(forced)
                if forced_calls:
                    # Re-enter tool handling by appending and processing below
                    history_msg = {
                        "role": forced.get("role") or "assistant",
                        "content": forced.get("content"),
                        "tool_calls": forced_calls,
                    }
                    messages.append(history_msg)
                    if forced_text:
                        await _emit(
                            task_id,
                            "thought",
                            "思考",
                            forced_text[:4000],
                            agent=current_agent_name,
                        )
                    tool_calls = forced_calls
                    content = forced_text
                    # fall through to tool_calls loop
                else:
                    content = forced_text or content
                    final_text = content
                    await _emit(
                        task_id,
                        "final",
                        "最终答复",
                        content[:4000],
                        agent=current_agent_name,
                        log_level="success",
                    )
                    saved = await finalize_delivery(
                        task_id, name, content, agent=current_agent_name
                    )
                    await _emit(
                        task_id,
                        "status",
                        "交付归档",
                        "已生成：" + "、".join(saved),
                        agent=current_agent_name,
                        log_level="success",
                    )
                    return content
            else:
                final_text = content
                await _emit(
                    task_id,
                    "final",
                    "最终答复",
                    content[:4000],
                    agent=current_agent_name,
                    log_level="success",
                )
                saved = await finalize_delivery(
                    task_id, name, content, agent=current_agent_name
                )
                await _emit(
                    task_id,
                    "status",
                    "交付归档",
                    "已生成：" + "、".join(saved),
                    agent=current_agent_name,
                    log_level="success",
                )
                return content

            if not tool_calls:
                continue

        if not tool_calls:
            # Empty assistant turn
            await _emit(
                task_id,
                "status",
                "模型空回复",
                f"本轮无 content/tool_calls（finish_reason={finish_reason or 'unknown'}），催促继续。",
                agent=current_agent_name,
                payload={"finish_reason": finish_reason, "keys": list(message.keys())},
                log_level="warn",
            )
            if nudge_count < max_nudges and step < settings.agent_max_steps:
                nudge_count += 1
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "上一轮为空。请立即调用工具完成任务："
                            "页面 → handoff_to_agent(Developer Agent) 或 write_file(index.html)；"
                            "不要输出空内容，不要询问确认。"
                        ),
                    }
                )
                continue
            raise LLMError(
                "模型连续返回空内容。请检查模型 ID / 网关是否支持 chat.completions，"
                "或在设置中更换模型后重试。"
            )

        for call in tool_calls:
            await _ensure_not_cancelled(task_id)
            fn = call.get("function") or {}
            tool_name = fn.get("name") or "unknown"
            raw_args = fn.get("arguments") or "{}"
            try:
                arguments = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                arguments = {"_raw": raw_args}

            await _emit(
                task_id,
                "tool_call",
                tool_name,
                json.dumps(arguments, ensure_ascii=False)[:2000],
                agent=current_agent_name,
                payload={"tool": tool_name, "arguments": arguments, "call_id": call.get("id")},
            )

            # Multi-agent handoff
            if tool_name == "handoff_to_agent":
                target = str(arguments.get("agent_name") or "").strip()
                brief = str(arguments.get("brief") or "").strip()
                if target not in available_agents:
                    result = f"交接失败：未知 Agent「{target}」。可选：{', '.join(available_agents)}"
                    ok = False
                elif handoff_depth >= max_handoffs:
                    result = "交接失败：已达到最大交接次数"
                    ok = False
                else:
                    new_agent, new_model, new_tools = await _load_context(target)
                    if new_agent is None:
                        result = f"交接失败：Agent「{target}」不存在或未启用"
                        ok = False
                    else:
                        handoff_depth += 1
                        await _emit(
                            task_id,
                            "handoff",
                            f"{current_agent_name} → {target}",
                            brief or "任务交接",
                            agent=current_agent_name,
                            payload={
                                "from_agent": current_agent_name,
                                "to_agent": target,
                                "brief": brief,
                            },
                            log_level="success",
                        )
                        current_agent_name = target
                        agent = new_agent
                        if new_model is not None:
                            model = new_model
                            api_key = (
                                decrypt_secret(model.api_key_encrypted)
                                if model.api_key_encrypted
                                else ""
                            )
                        db_tools = new_tools
                        allowed, tools_schema, mcp_configs = _tools_for_agent(agent, db_tools)
                        # Fresh context for the next agent — do not keep prior tool_call history
                        messages = [
                            {"role": "system", "content": _system_prompt(agent, current_agent_name)},
                            {
                                "role": "user",
                                "content": (
                                    f"原始任务：{name}\n"
                                    f"说明：{description or '无'}\n\n"
                                    f"交接 brief：\n{brief or '（无）'}\n\n"
                                    f"已有产物：{', '.join(await list_artifact_names(task_id)) or '（无）'}\n\n"
                                    "不要只写计划。立刻产出最终可下载文件："
                                    "页面 write_file → pages/index.html；代码写对应扩展名。"
                                ),
                            },
                        ]
                        result = f"已交接给 {target}"
                        ok = True
                        await _emit(
                            task_id,
                            "tool_result",
                            "handoff 结果",
                            result,
                            agent=current_agent_name,
                            payload={"tool": "handoff_to_agent", "ok": True},
                            log_level="success",
                        )
                        nudge_count = 0
                        # Drop remaining tool_calls from the previous agent turn
                        break

                await _emit(
                    task_id,
                    "tool_result",
                    "handoff 结果",
                    result,
                    agent=current_agent_name,
                    payload={"tool": "handoff_to_agent", "ok": ok},
                    log_level="success" if ok else "warn",
                )
                messages.append(
                    {"role": "tool", "tool_call_id": call.get("id"), "content": result}
                )
                continue

            risk = tool_risk(tool_name)
            db_tool = next((t for t in db_tools if t.name == tool_name), None)
            if db_tool:
                risk = db_tool.risk_level or risk

            needs_approval = risk in {"write", "admin"} or tool_name == "run_shell"
            if needs_approval:
                approved = await request_and_wait_approval(
                    task_id,
                    tool_name,
                    arguments,
                    reason=f"风险等级 {risk}，确认是否执行 {tool_name}",
                    force=(tool_name == "run_shell"),
                )
                if not approved:
                    result = f"用户拒绝或超时，未执行工具 {tool_name}"
                    await _emit(
                        task_id,
                        "tool_result",
                        f"{tool_name} 未执行",
                        result,
                        agent=current_agent_name,
                        payload={"tool": tool_name, "ok": False},
                        log_level="warn",
                    )
                    messages.append(
                        {"role": "tool", "tool_call_id": call.get("id"), "content": result}
                    )
                    continue

            mcp_cfg = mcp_configs.get(tool_name)
            ok, result = await execute_tool(
                task_id, tool_name, arguments, mcp_config=mcp_cfg
            )
            await _emit(
                task_id,
                "tool_result",
                f"{tool_name} {'完成' if ok else '失败'}",
                result[:4000],
                agent=current_agent_name,
                payload={"tool": tool_name, "ok": ok},
                log_level="success" if ok else "warn",
            )
            messages.append(
                {"role": "tool", "tool_call_id": call.get("id"), "content": result[:12000]}
            )

    if not final_text:
        await _ensure_not_cancelled(task_id)
        messages.append(
            {
                "role": "user",
                "content": (
                    "请基于已有结果完成交付：需要页面/代码时用对应格式完整输出"
                    "（如 ```html）；并给简短中文说明。不要再调用工具。"
                ),
            }
        )
        message = await chat_completion(
            base_url=model.base_url,
            api_key=api_key,
            model=model.model_name,
            messages=messages,
            temperature=float(model.temperature or "0.2"),
            max_tokens=model.max_tokens,
            tools=None,
        )
        final_text = extract_assistant_text(message) or "已达到最大步数，任务结束。"
        await _emit(
            task_id,
            "final",
            "最终答复",
            final_text[:4000],
            agent=current_agent_name,
            log_level="success",
        )

    saved = await finalize_delivery(task_id, name, final_text, agent=current_agent_name)
    await _emit(
        task_id,
        "status",
        "交付归档",
        "已生成：" + "、".join(saved),
        agent=current_agent_name,
        log_level="success",
    )
    return final_text


async def run_agent(task_id: str, agent: str, name: str, description: str) -> str:
    settings = get_settings()
    mode = settings.executor_mode
    if mode == "demo":
        await _emit(
            task_id,
            "status",
            "演示模式",
            "EXECUTOR_MODE=demo：固定编排（不调用 LLM）。生产请改为 auto/llm。",
            agent=agent,
            payload={"executor_mode": "demo"},
            log_level="warn",
        )
        return await run_demo_agent(task_id, agent, name, description)
    if mode == "llm":
        await _emit(
            task_id,
            "status",
            "LLM 模式",
            "进入真实 Agent Loop",
            agent=agent,
            payload={"executor_mode": "llm"},
        )
        return await run_llm_agent(task_id, agent, name, description)

    # auto：有模型走 LLM；无模型直接失败（不再静默回落到 demo）
    async with session_scope() as session:
        has_model = (
            await session.execute(
                select(ModelConfig.id).where(ModelConfig.enabled.is_(True)).limit(1)
            )
        ).scalar_one_or_none()
    if not has_model:
        await _emit(
            task_id,
            "status",
            "缺少模型",
            "EXECUTOR_MODE=auto 需要先在「设置」添加 OpenAI 兼容模型；或临时设 EXECUTOR_MODE=demo。",
            agent=agent,
            log_level="error",
        )
        raise LLMError(
            "未配置可用模型。请在设置中添加模型，或将 EXECUTOR_MODE 设为 demo 仅作演示。"
        )
    await _emit(
        task_id,
        "status",
        "自动模式",
        "检测到模型，进入真实 Agent Loop",
        agent=agent,
        payload={"executor_mode": "auto"},
    )
    return await run_llm_agent(task_id, agent, name, description)
