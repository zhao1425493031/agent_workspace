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
            "你是 Orchestrator。先规划步骤，再把子任务交给合适的同事："
            "Research Agent（调研）、Developer Agent（整理与交付）、DevOps Agent（运维）。"
            "用 handoff_to_agent 交接，最后汇总结论。"
        ),
        "sort_order": 0,
        "tool_allowlist": ["handoff_to_agent", "web_search", "echo", "write_file"],
    },
    {
        "name": "Main Agent",
        "description": "通用执行与交付",
        "system_prompt": "你是 Main Agent，负责理解用户目标、拆解步骤、调用工具并交付结论。必要时可 handoff。",
        "sort_order": 1,
        "tool_allowlist": [],
    },
    {
        "name": "Developer Agent",
        "description": "代码分析与开发交付",
        "system_prompt": "你是 Developer Agent，擅长阅读工作区文件、整理结论并写出交付文档。",
        "sort_order": 2,
        "tool_allowlist": ["list_dir", "read_file", "write_file", "echo", "handoff_to_agent"],
    },
    {
        "name": "DevOps Agent",
        "description": "服务器与日志分析",
        "system_prompt": "你是 DevOps Agent，擅长排查与运维建议，优先用工具收集事实。",
        "sort_order": 3,
        "tool_allowlist": ["web_search", "fetch_url", "write_file", "echo", "handoff_to_agent"],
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
        if item["name"] in existing_agents:
            continue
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

    existing_tools = {
        name
        for (name,) in (await session.execute(select(Tool.name))).all()
    }
    for tool in TOOL_DEFINITIONS:
        if tool["name"] in existing_tools:
            continue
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
    await session.commit()
