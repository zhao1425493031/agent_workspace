from __future__ import annotations

import asyncio
import contextvars
import json
from typing import Any

from backend.runtime.events import emit_event

_spawn_depth: contextvars.ContextVar[int] = contextvars.ContextVar("spawn_depth", default=0)


async def spawn_agents(task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    """Fan-out multiple specialist mini-runs and join summaries."""
    depth = _spawn_depth.get()
    if depth >= 1:
        return False, "禁止嵌套 spawn_agents（已在并行子任务中）"

    agents = args.get("agents") or []
    if not isinstance(agents, list) or not agents:
        return False, "缺少 agents 数组"
    if len(agents) > 4:
        return False, "最多并行 4 个子 Agent"

    await emit_event(
        task_id,
        "status",
        title="并行编排 spawn_agents",
        content=json.dumps(agents, ensure_ascii=False)[:1500],
        payload={"fan_out": len(agents)},
    )

    token = _spawn_depth.set(depth + 1)

    async def _one(item: dict[str, Any], idx: int) -> dict[str, Any]:
        name = str(item.get("agent_name") or "").strip()
        brief = str(item.get("brief") or "").strip()
        from backend.runtime.agent_loop import run_llm_agent

        try:
            text = await run_llm_agent(
                task_id,
                name or "Main Agent",
                f"[并行子任务#{idx + 1}] {name}",
                brief,
                child=True,
            )
            return {"agent": name, "ok": True, "summary": (text or "")[:3000]}
        except Exception as exc:  # noqa: BLE001
            return {"agent": name, "ok": False, "summary": str(exc)}

    try:
        results = await asyncio.gather(
            *[_one(a, i) for i, a in enumerate(agents) if isinstance(a, dict)]
        )
    finally:
        _spawn_depth.reset(token)

    await emit_event(
        task_id,
        "status",
        title="并行编排 join 完成",
        content=f"{sum(1 for r in results if r.get('ok'))}/{len(results)} 成功",
        payload={"results": [{"agent": r.get("agent"), "ok": r.get("ok")} for r in results]},
        log_level="success",
    )
    return all(r["ok"] for r in results) and bool(results), json.dumps(results, ensure_ascii=False)[:12000]
