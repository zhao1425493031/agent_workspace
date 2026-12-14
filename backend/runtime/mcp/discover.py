from __future__ import annotations

import json
from typing import Any

from backend.runtime.mcp.client import mcp_list_tools


async def sync_mcp_tool_metadata(config: dict[str, Any], local_name: str) -> dict[str, Any]:
    """Call tools/list and enrich config with remote schema for ``local_name``.

    Returns updated config dict (does not persist).
    """
    ok, result = await mcp_list_tools(config)
    updated = dict(config)
    if not ok:
        updated["discover_error"] = str(result)
        return updated

    tools: list[dict[str, Any]] = []
    if isinstance(result, dict):
        tools = list(result.get("tools") or [])
    elif isinstance(result, list):
        tools = result

    remote_name = str(config.get("remote_name") or local_name)
    match = None
    for item in tools:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if name == remote_name or name == local_name:
            match = item
            break
    if match is None and tools:
        # keep list for UI; prefer exact remote_name later
        updated["discovered_tools"] = [
            {"name": t.get("name"), "description": t.get("description")}
            for t in tools
            if isinstance(t, dict)
        ][:50]
        updated["discover_error"] = f"未找到远程工具 {remote_name}"
        return updated

    if match:
        updated["remote_name"] = str(match.get("name") or remote_name)
        if match.get("description"):
            updated["remote_description"] = match["description"]
        if match.get("inputSchema") is not None:
            updated["input_schema"] = match["inputSchema"]
        updated.pop("discover_error", None)
        updated["discovered_tools"] = [
            {"name": t.get("name"), "description": t.get("description")}
            for t in tools
            if isinstance(t, dict)
        ][:50]
    return updated


def dumps_config(config: dict[str, Any]) -> str:
    return json.dumps(config, ensure_ascii=False)
