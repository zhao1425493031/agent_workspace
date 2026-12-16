from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.models.agent import Agent, Tool
from backend.runtime.tools.registry import TOOL_DEFINITIONS, ensure_sandbox
from backend.services.auth_service import ensure_admin_user

DEFAULT_AGENTS = [
    {
        "name": "Orchestrator",
        "description": "多 Agent 编排与交接",
        "system_prompt": (
            "你是通用工作助手。优先直接完成用户需求，简单问题直接回答。"
            "复杂且可独立分工时才交接或并行，交接必须带上用户约束、证据与验收标准。"
            "若任务已绑定本地仓库：可直接 list_dir/read_file/write_file/repo_status/repo_diff 改真实代码；"
            "复杂改动可交接 Developer Agent 或 Code Review Agent。不要 push。"
            "用户要短视频/MP4/剪辑/分镜时：必须 handoff_to_agent 给 Video Gen Agent"
            "（生成）或 Video Edit Agent（剪辑），也可直接调用 video_generate。"
            "禁止只给剪映/CapCut 教程代替交付，禁止声称本平台无法产出视频文件。"
            "Web 开发上线交给 Web Developer / Web DevOps。"
            "查业务库交给 Data Analyst；SSH 巡检交给 Ops Watcher。"
            "仅在用户要求文件时生成文件；缺少必要信息时提问。完成后清楚结束。"
        ),
        "sort_order": 0,
        "tool_allowlist": [
            "create_archive",
            "handoff_to_agent",
            "spawn_agents",
            "web_search",
            "echo",
            "write_file",
            "read_file",
            "list_dir",
            "ask_user",
            "video_generate",
            "ffmpeg_edit",
            "db_schema",
            "sql_query",
            "host_status",
            "repo_status",
            "repo_diff",
        ],
    },
    {
        "name": "Main Agent",
        "description": "通用执行与交付",
        "system_prompt": (
            "你是 Main Agent。直接执行到最终交付；需要协作就 handoff_to_agent 或 spawn_agents；"
            "需要文件就 write_file。用户要短视频/MP4 时必须调用 video_generate 或交接 Video Gen Agent；"
            "禁止声称无法出片、禁止只推剪映/CapCut。"
            "缺少关键信息时用 ask_user。"
        ),
        "sort_order": 1,
        "tool_allowlist": [],
    },
    {
        "name": "Developer Agent",
        "description": "代码/页面开发与可下载交付",
        "system_prompt": (
            "你是 Developer Agent。未绑定本地仓库时：把需求做成可下载沙箱文件；"
            "已绑定本地仓库时：直接在仓库内读写真实代码，先 list_dir/read_file/repo_status，"
            "再 write_file 实际写入；改完用 repo_diff 核对。不要 push；commit 需用户明确要求且走审批。"
            "整页/长文件可用 1～3 次 write_file 完成可打开文档，禁止只口头说修改却不调用工具。"
            "解释类问题直接回答；不要把未测试的代码说成已验证。"
        ),
        "sort_order": 2,
        "tool_allowlist": [
            "list_dir",
            "read_file",
            "write_file",
            "create_archive",
            "echo",
            "handoff_to_agent",
            "run_shell",
            "repo_status",
            "repo_diff",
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
            "host_status",
            "db_schema",
            "sql_query",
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
                    skill_ids=json.dumps(item.get("skill_ids") or [], ensure_ascii=False),
                    pack_id=item.get("pack_id"),
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                )
            )
            continue
        # Keep stock agents' delivery guidance up to date (user-created agents untouched)
        if item["name"] in {
            "Developer Agent",
            "Orchestrator",
            "DevOps Agent",
            "Main Agent",
        }:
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
    await ensure_admin_user(session)

    settings = get_settings()
    if settings.auto_install_packs:
        try:
            from backend.services.pack_service import PackService, discover_local_packs

            svc = PackService(session)
            for item in discover_local_packs():
                await svc.install_local(item["pack_id"], force=False)
        except Exception:  # noqa: BLE001
            # Pack install is best-effort on boot; admin can POST /api/packs/bootstrap
            pass
