from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from backend.core.config import get_settings
from backend.core.crypto import decrypt_secret
from backend.db.session import session_scope
from backend.integrations.llm import LLMError, chat_completion
from backend.models.agent import Agent, ModelConfig, Tool
from backend.repositories.task_repo import TaskRepository
from backend.runtime.approvals import request_and_wait_approval
from backend.runtime.artifacts import save_artifact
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
        # Detach plain values
        agent_copy = agent
        model_copy = model
        tool_copies = tools
        if agent_copy is not None:
            session.expunge(agent_copy)
        if model_copy is not None:
            session.expunge(model_copy)
        for t in tool_copies:
            session.expunge(t)
        return agent_copy, model_copy, tool_copies


async def run_demo_agent(task_id: str, agent: str, name: str, description: str) -> str:
    ensure_sandbox()
    await emit_event(task_id, "status", title="演示 Agent 启动", content=f"分配给 {agent}")
    await _ensure_not_cancelled(task_id)
    await emit_event(task_id, "thought", title="规划", content="拆解目标 → 搜索线索 → 写出结论产物")
    await emit_event(
        task_id,
        "tool_call",
        title="调用 echo",
        content=name,
        payload={"tool": "echo", "arguments": {"text": name}},
    )
    echoed = await execute_tool(task_id, "echo", {"text": f"收到任务：{name}"})
    await emit_event(
        task_id,
        "tool_result",
        title="echo 结果",
        content=echoed,
        payload={"tool": "echo"},
        log_level="success",
    )
    await _ensure_not_cancelled(task_id)
    body = (
        f"# {name}\n\n"
        f"- Agent: {agent}\n"
        f"- 说明: {description or '无'}\n\n"
        "## 演示结论\n\n"
        "当前为演示 Runtime：已跑通事件时间线、工具卡片与产物。\n"
        "配置真实模型后将进入完整 tool-calling 循环。\n"
    )
    await save_artifact(task_id, "demo-report.md", body, "text/markdown")
    await emit_event(task_id, "final", title="演示完成", content="已生成 demo-report.md", log_level="success")
    return body


async def run_llm_agent(task_id: str, agent_name: str, name: str, description: str) -> str:
    settings = get_settings()
    ensure_sandbox()
    agent, model, db_tools = await _load_context(agent_name)
    if model is None:
        raise LLMError("未配置可用模型，请先在系统设置中添加模型")

    allowlist = _parse_allowlist(agent.tool_allowlist if agent else "[]")
    enabled_names = {t.name for t in db_tools}
    builtin_names = {t["name"] for t in TOOL_DEFINITIONS}
    if allowlist:
        allowed = set(allowlist) & enabled_names & builtin_names
    else:
        allowed = enabled_names & builtin_names
    # Always allow core tools if DB seed lags
    if not allowed:
        allowed = {"echo", "web_search", "fetch_url", "list_dir", "read_file", "write_file"}

    mcp_configs = {
        t.name: json.loads(t.config_json or "{}")
        for t in db_tools
        if t.kind == "mcp" and t.name in (set(allowlist) if allowlist else {t.name for t in db_tools})
    }
    for mcp_name in mcp_configs:
        allowed.add(mcp_name)

    tools_schema = openai_tools_schema(allowed)
    # Append MCP tools as free-form function schemas from DB description
    for t in db_tools:
        if t.kind != "mcp" or t.name not in allowed:
            continue
        tools_schema.append(
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description or f"MCP tool {t.name}",
                    "parameters": {
                        "type": "object",
                        "properties": {"payload": {"type": "object"}},
                        "additionalProperties": True,
                    },
                },
            }
        )

    system_prompt = (
        (agent.system_prompt if agent and agent.system_prompt else f"你是 {agent_name}。")
        + "\n\n你是具备工具调用能力的 Agent。"
        "请通过工具收集证据并完成任务；需要持久结论时用 write_file 写出。"
        "最终用中文给出清晰结论。不要伪造工具结果。"
    )
    api_key = decrypt_secret(model.api_key_encrypted) if model.api_key_encrypted else ""
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                f"任务名称：{name}\n"
                f"任务说明：{description or '（无补充说明）'}\n\n"
                "请开始执行。"
            ),
        },
    ]

    await emit_event(
        task_id,
        "status",
        title="Agent Runtime 启动",
        content=f"{agent_name} · 模型 {model.name} ({model.model_name}) · 工具 {len(tools_schema)} 个",
    )

    final_text = ""
    for step in range(1, settings.agent_max_steps + 1):
        await _ensure_not_cancelled(task_id)
        await emit_event(task_id, "thought", title=f"第 {step} 步推理", content="请求模型决策…")
        message = await chat_completion(
            base_url=model.base_url,
            api_key=api_key,
            model=model.model_name,
            messages=messages,
            temperature=float(model.temperature or "0.2"),
            max_tokens=model.max_tokens,
            tools=tools_schema or None,
        )
        messages.append(message)
        content = (message.get("content") or "").strip()
        tool_calls = message.get("tool_calls") or []

        if content and not tool_calls:
            final_text = content
            await emit_event(task_id, "final", title="最终答复", content=content, log_level="success")
            await save_artifact(task_id, "final-answer.md", f"# {name}\n\n{content}\n", "text/markdown")
            return content

        if content:
            await emit_event(task_id, "thought", title="模型思考", content=content)

        if not tool_calls:
            final_text = content or "模型未返回内容"
            break

        for call in tool_calls:
            await _ensure_not_cancelled(task_id)
            fn = call.get("function") or {}
            tool_name = fn.get("name") or "unknown"
            raw_args = fn.get("arguments") or "{}"
            try:
                arguments = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                arguments = {"_raw": raw_args}

            await emit_event(
                task_id,
                "tool_call",
                title=f"调用 {tool_name}",
                content=json.dumps(arguments, ensure_ascii=False)[:2000],
                payload={"tool": tool_name, "arguments": arguments, "call_id": call.get("id")},
            )

            risk = tool_risk(tool_name)
            db_tool = next((t for t in db_tools if t.name == tool_name), None)
            if db_tool:
                risk = db_tool.risk_level or risk

            if risk in {"write", "admin"}:
                ok = await request_and_wait_approval(
                    task_id,
                    tool_name,
                    arguments,
                    reason=f"风险等级 {risk}，确认是否执行 {tool_name}",
                )
                if not ok:
                    result = f"用户拒绝或超时，未执行工具 {tool_name}"
                    await emit_event(
                        task_id,
                        "tool_result",
                        title=f"{tool_name} 未执行",
                        content=result,
                        payload={"tool": tool_name, "ok": False},
                        log_level="warn",
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.get("id"),
                            "content": result,
                        }
                    )
                    continue

            mcp_cfg = mcp_configs.get(tool_name)
            result = await execute_tool(task_id, tool_name, arguments, mcp_config=mcp_cfg)
            await emit_event(
                task_id,
                "tool_result",
                title=f"{tool_name} 结果",
                content=result[:4000],
                payload={"tool": tool_name, "ok": True},
                log_level="success",
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id"),
                    "content": result[:12000],
                }
            )

    if not final_text:
        # Ask model to conclude without tools
        await _ensure_not_cancelled(task_id)
        messages.append(
            {
                "role": "user",
                "content": "请基于已有工具结果给出最终中文结论，不要再调用工具。",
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
        final_text = (message.get("content") or "").strip() or "已达到最大步数，任务结束。"
        await emit_event(task_id, "final", title="最终答复", content=final_text, log_level="success")

    await save_artifact(task_id, "final-answer.md", f"# {name}\n\n{final_text}\n", "text/markdown")
    return final_text


async def run_agent(task_id: str, agent: str, name: str, description: str) -> str:
    settings = get_settings()
    mode = settings.executor_mode
    if mode == "demo":
        return await run_demo_agent(task_id, agent, name, description)
    if mode == "llm":
        return await run_llm_agent(task_id, agent, name, description)

    async with session_scope() as session:
        has_model = (
            await session.execute(
                select(ModelConfig.id).where(ModelConfig.enabled.is_(True)).limit(1)
            )
        ).scalar_one_or_none()
    if has_model:
        await emit_event(task_id, "status", title="自动模式", content="检测到模型，进入 Agent Loop")
        return await run_llm_agent(task_id, agent, name, description)
    await emit_event(task_id, "status", title="自动模式", content="无模型，进入演示 Agent")
    return await run_demo_agent(task_id, agent, name, description)
