from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select

from backend.db.session import session_scope
from backend.models.runtime import TaskEvent
from backend.repositories.task_repo import TaskRepository


async def emit_event(
    task_id: str,
    event_type: str,
    title: str = "",
    content: str = "",
    payload: dict[str, Any] | None = None,
    *,
    log: bool = True,
    log_level: str = "info",
) -> TaskEvent:
    async with session_scope() as session:
        seq = await session.scalar(
            select(func.coalesce(func.max(TaskEvent.seq), 0)).where(TaskEvent.task_id == task_id)
        )
        event = TaskEvent(
            task_id=task_id,
            seq=int(seq or 0) + 1,
            event_type=event_type,
            title=title,
            content=content,
            payload_json=json.dumps(payload or {}, ensure_ascii=False),
            created_at=datetime.now(timezone.utc),
        )
        session.add(event)
        if log:
            await TaskRepository(session).add_log(
                task_id, title or content or event_type, log_level
            )
        await session.flush()
        await session.refresh(event)
        return event
