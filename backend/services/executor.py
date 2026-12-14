from __future__ import annotations

from backend.runtime.agent_loop import run_agent
from backend.runtime.errors import CancelledError

__all__ = ["CancelledError", "execute_task"]


async def execute_task(task_id: str, agent: str, name: str, description: str) -> str:
    return await run_agent(task_id, agent, name, description)
