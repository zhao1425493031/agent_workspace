from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update
from fastapi import HTTPException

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
        received = None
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
                received = row.content
                row.consumed = 1
                await TaskRepository(session).update_fields(task_id, status="running")
        if received is not None:
            await emit_event(task_id, "status", title="收到用户回复", content=received[:2000],
                payload={"hitl": True}, log_level="success")
            return True, f"用户回复：{received}"
        await asyncio.sleep(1.0)

    async with session_scope() as session:
        await TaskRepository(session).update_fields(task_id, status="running")
    return False, "等待用户回复超时"


async def post_user_message(
    task_id: str,
    content: str,
    *,
    execution_mode: str | None = None,
    image_urls: list[str] | None = None,
    files: list[dict[str, Any]] | None = None,
) -> str:
    from backend.models.task import Task
    from backend.runtime.attachments import attachments_from_payload

    msg_id = str(uuid.uuid4())
    attachments = attachments_from_payload(image_urls, files)
    async with session_scope() as session:
        # Serialize terminal-transition decisions with the worker (also on SQLite).
        await session.execute(update(Task).where(Task.id == task_id).values(updated_at=datetime.now(timezone.utc)))
        task = await session.get(Task, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        if execution_mode in {"auto", "chat", "task"}:
            task.execution_mode = execution_mode
        if task.status == "cancelling":
            raise HTTPException(status_code=409, detail="正在停止，请稍后发送")
        if task.status in {"completed", "failed", "cancelled", "timed_out"}:
            # Backfill pre-upgrade turns before clearing the legacy result column.
            first = (await session.execute(select(TaskMessage).where(TaskMessage.task_id == task_id)
                .order_by(TaskMessage.created_at, TaskMessage.id).limit(1))).scalar_one_or_none()
            from backend.runtime.conversation import compose_initial_user_text

            initial = compose_initial_user_text(task.name, task.description)
            if first is None or first.content != initial:
                session.add(TaskMessage(id=str(uuid.uuid4()), task_id=task_id, role="user",
                    content=initial, attachments_json="[]", consumed=1, created_at=task.created_at))
            last_answer = (await session.execute(select(TaskMessage).where(TaskMessage.task_id == task_id,
                TaskMessage.role == "assistant").order_by(TaskMessage.created_at.desc()).limit(1))).scalar_one_or_none()
            if task.result and (last_answer is None or last_answer.content != task.result):
                session.add(TaskMessage(id=str(uuid.uuid4()), task_id=task_id, role="assistant",
                    content=task.result, attachments_json="[]", consumed=1,
                    created_at=task.finished_at or task.updated_at))
            changed = await session.execute(update(Task).where(Task.id == task_id,
                Task.status == task.status).values(status="pending", result="", error_message="",
                attempt=0, started_at=None, finished_at=None, lease_owner=None,
                lease_expires_at=None))
            if not changed.rowcount:
                raise HTTPException(status_code=409, detail="会话状态已改变，请重试")
        session.add(
            TaskMessage(
                id=msg_id,
                task_id=task_id,
                role="user",
                content=content.strip(),
                attachments_json=json.dumps(attachments, ensure_ascii=False),
                consumed=0,
                created_at=datetime.now(timezone.utc),
            )
        )
    await emit_event(
        task_id,
        "status",
        title="用户注入消息",
        content=content.strip()[:2000],
        payload={"hitl": True, "message_id": msg_id, "attachments": len(attachments)},
    )
    return msg_id


async def consume_pending_messages(task_id: str) -> list[dict[str, Any]]:
    from backend.runtime.attachments import build_user_content, parse_attachments

    async with session_scope() as session:
        rows = list(
            (
                await session.execute(
                    select(TaskMessage)
                    .where(TaskMessage.task_id == task_id, TaskMessage.consumed == 0,
                           TaskMessage.role == "user")
                    .order_by(TaskMessage.created_at.asc())
                )
            ).scalars().all()
        )
        payloads = [
            build_user_content(r.content, parse_attachments(getattr(r, "attachments_json", None)))
            for r in rows
        ]
        if rows:
            await session.execute(
                update(TaskMessage)
                .where(TaskMessage.id.in_([r.id for r in rows]))
                .values(consumed=1)
            )
        return payloads
