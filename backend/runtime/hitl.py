from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update

from backend.core.config import get_settings
from backend.db.session import session_scope
from backend.models.hitl import TaskMessage
from backend.repositories.task_repo import TaskRepository
from backend.runtime.errors import CancelledError
from backend.runtime.events import emit_event


async def ask_user(task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    question = str(args.get("question") or "").strip()
    if not question:
        return False, "缺少 question"

    async with session_scope() as session:
        await TaskRepository(session).update_fields(task_id, status="waiting_approval")

    await emit_event(
        task_id,
        "approval",
        title="等待用户回复",
        content=question,
        payload={"hitl": True, "question": question, "status": "pending"},
        log_level="warn",
    )

    settings = get_settings()
    deadline = asyncio.get_event_loop().time() + settings.approval_timeout_sec
    while asyncio.get_event_loop().time() < deadline:
        async with session_scope() as session:
            status = await TaskRepository(session).get_status(task_id)
            if status == "cancelling":
                raise CancelledError()
            row = (
                await session.execute(
                    select(TaskMessage)
                    .where(
                        TaskMessage.task_id == task_id,
                        TaskMessage.consumed == 0,
                        TaskMessage.role == "user",
                    )
                    .order_by(TaskMessage.created_at.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if row is not None:
                content = row.content
                row.consumed = 1
                await TaskRepository(session).update_fields(task_id, status="running")
                await emit_event(
                    task_id,
                    "status",
                    title="收到用户回复",
                    content=content[:2000],
                    payload={"hitl": True},
                    log_level="success",
                )
                return True, f"用户回复：{content}"
        await asyncio.sleep(1.0)

    async with session_scope() as session:
        await TaskRepository(session).update_fields(task_id, status="running")
    return False, "等待用户回复超时"


async def post_user_message(task_id: str, content: str) -> str:
    msg_id = str(uuid.uuid4())
    async with session_scope() as session:
        session.add(
            TaskMessage(
                id=msg_id,
                task_id=task_id,
                role="user",
                content=content.strip(),
                consumed=0,
                created_at=datetime.now(timezone.utc),
            )
        )
    await emit_event(
        task_id,
        "status",
        title="用户注入消息",
        content=content.strip()[:2000],
        payload={"hitl": True, "message_id": msg_id},
    )
    return msg_id


async def consume_pending_messages(task_id: str) -> list[str]:
    async with session_scope() as session:
        rows = list(
            (
                await session.execute(
                    select(TaskMessage)
                    .where(TaskMessage.task_id == task_id, TaskMessage.consumed == 0)
                    .order_by(TaskMessage.created_at.asc())
                )
            ).scalars().all()
        )
        texts = [r.content for r in rows]
        if rows:
            await session.execute(
                update(TaskMessage)
                .where(TaskMessage.id.in_([r.id for r in rows]))
                .values(consumed=1)
            )
        return texts
