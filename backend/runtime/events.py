from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from backend.core.config import get_settings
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
    """Append a timeline event with atomic per-task seq allocation."""
    settings = get_settings()
    last_error: Exception | None = None
    for _ in range(5):
        try:
            async with session_scope() as session:
                if settings.is_sqlite:
                    # Serialize seq allocation for this task within the transaction.
                    await session.execute(text("SELECT 1"))
                else:
                    await session.execute(
                        select(TaskEvent.id)
                        .where(TaskEvent.task_id == task_id)
                        .order_by(TaskEvent.seq.desc())
                        .limit(1)
                        .with_for_update()
                    )
                seq = await session.scalar(
                    select(func.coalesce(func.max(TaskEvent.seq), 0)).where(
                        TaskEvent.task_id == task_id
                    )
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
        except IntegrityError as exc:
            last_error = exc
            continue
    raise RuntimeError(f"无法分配事件序号：{last_error}")
