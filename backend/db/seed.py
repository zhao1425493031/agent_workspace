from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.agent import Agent, Tool
from backend.runtime.tools.registry import TOOL_DEFINITIONS, ensure_sandbox

DEFAULT_AGENTS = [
    {
        "name": "Orchestrator",
        "description": "多 Agent 编排与交接",
        "system_prompt": (
            "你是 Orchestrator（调度器）。目标是拿到最终可下载产物，不是写计划给用户看。"
            "页面/开发类任务：立刻调用 handoff_to_agent，agent_name=Developer Agent，"
            "brief 写清要交付的文件（如 index.html）。"
            "调研类：交给 Research Agent。禁止只说「现在交给…」而不调用工具；禁止询问用户确认。"
        ),
        "sort_order": 0,
        "tool_allowlist": [
            "handoff_to_agent",
            "spawn_agents",
            "web_search",
            "echo",
            "write_file",
            "ask_user",
        ],
    },
    {
        "name": "Main Agent",
        "description": "通用执行与交付",
        "system_prompt": (
            "你是 Main Agent。直接执行到最终交付；需要协作就 handoff_to_agent 或 spawn_agents；"
            "需要文件就 write_file。缺少关键信息时用 ask_user。"
        ),
        "sort_order": 1,
        "tool_allowlist": [],
    },
    {
        "name": "Developer Agent",
        "description": "代码/页面开发与可下载交付",
        "system_prompt": (
            "你是 Developer Agent，负责把需求做成可下载文件。"
            "接到主页/页面任务时：第一步就 write_file 写出完整可打开的 index.html"
            "（单文件内含必要 CSS/JS 即可）。不要先写计划，不要询问确认，不要只回复 Markdown。"
        ),
        "sort_order": 2,
        "tool_allowlist": [
            "list_dir",
            "read_file",
            "write_file",
            "echo",
            "handoff_to_agent",
            "run_shell",
        ],
    },
    {
        "name": "DevOps Agent",
        "description": "服务器与日志分析",
        "system_prompt": "你是 DevOps Agent，擅长排查与运维建议，优先用工具收集事实。",
        "sort_order": 3,
        "tool_allowlist": [
            "web_search",
            "fetch_url",
            "write_file",
            "echo",
            "handoff_to_agent",
            "run_shell",
            "list_dir",
            "read_file",
        ],
    },
    {
        "name": "Research Agent",
        "description": "资料搜索与调研",
        "system_prompt": (
            "你是 Research Agent，必须先搜索/抓取公开资料，再归纳有依据的结论。"
            "完成后可用 handoff_to_agent 交给 Developer Agent 写交付文档。"
        ),
        "sort_order": 4,
        "tool_allowlist": ["web_search", "fetch_url", "write_file", "echo", "handoff_to_agent"],
    },
]


async def seed_defaults(session: AsyncSession) -> None:
    ensure_sandbox()
    now = datetime.now(timezone.utc)

    existing_agents = {
        row.name: row
        for row in (await session.execute(select(Agent))).scalars().all()
    }
    for item in DEFAULT_AGENTS:
        row = existing_agents.get(item["name"])
        if row is None:
            session.add(
                Agent(
                    id=str(uuid.uuid4()),
                    name=item["name"],
                    description=item["description"],
                    system_prompt=item["system_prompt"],
                    sort_order=item["sort_order"],
                    tool_allowlist=json.dumps(item["tool_allowlist"], ensure_ascii=False),
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                )
            )
            continue
        # Keep stock agents' delivery guidance up to date (user-created agents untouched)
        if item["name"] in {"Developer Agent", "Orchestrator", "DevOps Agent", "Main Agent"}:
            row.description = item["description"]
            row.system_prompt = item["system_prompt"]
            row.tool_allowlist = json.dumps(item["tool_allowlist"], ensure_ascii=False)
            row.updated_at = now

    existing_tools = {
        row.name: row
        for row in (await session.execute(select(Tool))).scalars().all()
    }
    for tool in TOOL_DEFINITIONS:
        row = existing_tools.get(tool["name"])
        if row is None:
            session.add(
                Tool(
                    id=str(uuid.uuid4()),
                    name=tool["name"],
                    description=tool["description"],
                    kind="builtin",
                    risk_level=tool.get("risk_level", "read"),
                    enabled=True,
                    config_json="{}",
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            row.description = tool["description"]
            row.risk_level = tool.get("risk_level", row.risk_level)
            row.updated_at = now
    await session.commit()
