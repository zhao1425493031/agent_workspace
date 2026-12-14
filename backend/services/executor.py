from __future__ import annotations

import asyncio

from backend.db.session import session_scope
from backend.repositories.task_repo import TaskRepository


class CancelledError(Exception):
    pass


async def _ensure_not_cancelled(task_id: str) -> None:
    async with session_scope() as session:
        status = await TaskRepository(session).get_status(task_id)
    if status == "cancelling":
        raise CancelledError()


async def execute_demo_task(task_id: str, agent: str, name: str, description: str) -> str:
    """Safe workflow simulator. Does not call an LLM or run system commands."""

    async def step(message: str, delay: float = 0.8) -> None:
        await _ensure_not_cancelled(task_id)
        async with session_scope() as session:
            await TaskRepository(session).add_log(task_id, message)
        await asyncio.sleep(delay)

    await step(f"任务已分配给 {agent}。")
    await step("正在解析任务目标与说明……")
    await step("正在生成执行步骤……")
    await step("正在验证任务执行流程……")
    await _ensure_not_cancelled(task_id)

    return (
        "任务流程验证完成。\n\n"
        f"任务目标：{name}\n"
        f"执行 Agent：{agent}\n"
        f"任务说明：{description or '暂无说明'}\n\n"
        "当前使用安全的演示执行器，仅验证任务创建、后台调度、状态更新、取消/重试和日志记录。"
        "尚未调用真实 AI 模型，也不会执行系统命令、访问服务器或修改业务数据。"
    )
