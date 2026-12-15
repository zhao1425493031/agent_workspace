from __future__ import annotations

import json
from functools import lru_cache

from sqlalchemy import select

from backend.db.session import session_scope
from backend.models.pack import CapabilityPack


async def approval_required_tools() -> set[str]:
    """Union of approval_required_tools from all enabled packs."""
    names: set[str] = set()
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(CapabilityPack).where(CapabilityPack.enabled.is_(True))
            )
        ).scalars().all()
        for row in rows:
            try:
                pol = json.loads(row.policies_json or "{}")
            except json.JSONDecodeError:
                pol = {}
            if not isinstance(pol, dict):
                continue
            for name in pol.get("approval_required_tools") or []:
                if str(name).strip():
                    names.add(str(name).strip())
    return names


def tool_risk_matrix() -> dict[str, str]:
    """Static risk matrix used by UI / docs (builtin defaults)."""
    return {
        "read_file": "read",
        "list_dir": "read",
        "web_search": "read",
        "fetch_url": "read",
        "memory_search": "read",
        "db_schema": "read",
        "sql_query": "read",
        "host_status": "read",
        "write_file": "write",
        "create_archive": "write",
        "video_generate": "write",
        "ffmpeg_edit": "write",
        "deploy_compose_hint": "write",
        "run_shell": "admin",
        "deploy_static": "admin",
        "handoff_to_agent": "read",
        "spawn_agents": "write",
        "ask_user": "read",
    }
