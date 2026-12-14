from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.models.task import Task
from backend.runtime.audit import write_audit
from backend.services.access import Actor, ownership_key


async def assert_can_create_task(session: AsyncSession, actor: Actor) -> None:
    settings = get_settings()
    daily = int(getattr(settings, "quota_tasks_per_day", 0) or 0)
    if daily <= 0 or actor.is_admin:
        return
    owner = ownership_key(actor)
    if not owner:
        return
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    count = int(
        await session.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.created_by == owner, Task.created_at >= start)
        )
        or 0
    )
    if count >= daily:
        await write_audit(
            action="quota.denied",
            actor=actor.actor,
            role=actor.role,
            resource="task.create",
            detail=f"daily_limit={daily} used={count}",
        )
        raise HTTPException(status_code=429, detail=f"已达每日任务配额（{daily}）")
