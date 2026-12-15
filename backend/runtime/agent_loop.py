from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

from sqlalchemy import select

from backend.core.config import get_settings
from backend.core.crypto import decrypt_secret
from backend.db.session import session_scope
from backend.integrations.llm import (
    LLMError,
    chat_completion,
    chat_completion_stream,
    describe_empty_tool_calls_error,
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
    is_qa_style_task,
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

    # Orchestrators always get handoff; specialists get it only if allowlisted/empty
    if "handoff_to_agent" in enabled_names and (not allowlist or "handoff_to_agent" in allowlist):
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


def _runtime_now_context() -> str:
    """Local clock for grounding date-sensitive answers (weather, 'tomorrow', etc.)."""
    try:
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo("Asia/Tokyo"))
        tz_label = "Asia/Tokyo"
    except Exception:  # noqa: BLE001
        now = datetime.now().astimezone()
        tz_label = str(now.tzinfo or "local")
    month = now.month
    if month in (12, 1, 2):
        season = "北半球冬季"
    elif month in (3, 4, 5):
        season = "北半球春季"
    elif month in (6, 7, 8):
        season = "北半球夏季"
    else:
        season = "北半球秋季"
    return (
        f"当前日期时间：{now.strftime('%Y-%m-%d %H:%M')}（{now.strftime('%A')}，{tz_label}），"
        f"季节参考：{season}。"
        "涉及天气/日程时：搜索须带上具体年月日；终答中的气温必须来自工具结果，禁止臆造。"
    )


async def run_llm_agent(task_id: str, agent_name: str, name: str, description: str,
                        *, child: bool = False) -> str:
    from backend.runtime.loop_v3 import run_turn
    from backend.runtime.workspace_scope import (
        artifact_prefix,
        repo_id,
        repo_ignore,
        repo_root,
        scope_name,
        workspace_scope,
    )
    from backend.runtime.delivery import extract_embedded_files
    from backend.runtime.tools.registry import _write_file
    scope = scope_name(task_id)
    prefix = "subtasks/" + scope_name(name + description) + "/" if child else ""
    root_token = workspace_scope.set(scope + ("/" + prefix.rstrip("/") if prefix else ""))
    prefix_token = artifact_prefix.set(prefix)
    repo_tokens = await _bind_task_repo(task_id)
    try:
        result = await run_turn(task_id, agent_name, name, description, child=child)
        if child:
            for file_name, body in extract_embedded_files(result):
                await _write_file(task_id, {"path": file_name, "content": body})
        return result
    finally:
        for tok, var in repo_tokens:
            var.reset(tok)
        artifact_prefix.reset(prefix_token)
        workspace_scope.reset(root_token)


async def _bind_task_repo(task_id: str) -> list:
    """Bind ContextVars for local repo if task.repo_id is set."""
    from backend.db.session import session_scope
    from backend.models.repos import LocalRepo
    from backend.models.task import Task
    from backend.runtime.repo_workspace import parse_ignore_json, validate_repo_root
    from backend.runtime.workspace_scope import repo_id, repo_ignore, repo_root

    tokens: list = []
    try:
        async with session_scope() as session:
            task = await session.get(Task, task_id)
            rid = getattr(task, "repo_id", None) if task else None
            if not rid:
                return tokens
            row = await session.get(LocalRepo, rid)
            if row is None or not row.enabled:
                return tokens
            root = validate_repo_root(row.root_path)
            tokens.append((repo_root.set(str(root)), repo_root))
            tokens.append((repo_id.set(row.id), repo_id))
            tokens.append(
                (repo_ignore.set(tuple(parse_ignore_json(row.ignore_json))), repo_ignore)
            )
            await _emit(
                task_id,
                "status",
                "已绑定本地仓库",
                f"{row.name} → {root}",
                agent="",
                payload={"repo_id": row.id, "root": str(root)},
                log_level="info",
            )
    except Exception:  # noqa: BLE001
        for tok, var in tokens:
            try:
                var.reset(tok)
            except Exception:  # noqa: BLE001
                pass
        return []
    return tokens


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
        result = await run_demo_agent(task_id, agent, name, description)
        from backend.runtime.conversation import save_answer
        await save_answer(task_id, result)
        return result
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
