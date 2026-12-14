from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from backend.core.config import get_settings
from backend.db.session import session_scope
from backend.models.runtime import Approval
from backend.repositories.task_repo import TaskRepository
from backend.runtime.errors import CancelledError
from backend.runtime.events import emit_event


async def request_and_wait_approval(
    task_id: str,
    tool_name: str,
    arguments: dict,
    reason: str = "",
    *,
    force: bool = False,
) -> bool:
    """Ask the user to approve a risky tool call.

    ``force=True`` (e.g. run_shell) ignores AUTO_APPROVE_WRITE_TOOLS.
    While waiting, task status is ``waiting_approval`` and the worker lease
    continues to renew so the wait survives short stalls; process crash after
    lease expiry is recoverable via ``claim_next``.
    """
    settings = get_settings()
    if settings.auto_approve_write_tools and not force:
        await emit_event(
            task_id,
            "approval",
            title=f"自动批准工具 {tool_name}",
            content="AUTO_APPROVE_WRITE_TOOLS=true",
            payload={"tool": tool_name, "status": "approved"},
            log_level="warn",
        )
        return True

    approval_id = str(uuid.uuid4())
    async with session_scope() as session:
        session.add(
            Approval(
                id=approval_id,
                task_id=task_id,
                tool_name=tool_name,
                arguments_json=json.dumps(arguments, ensure_ascii=False),
                reason=reason or f"工具 {tool_name} 需要确认后才能执行",
                status="pending",
                created_at=datetime.now(timezone.utc),
            )
        )
        await TaskRepository(session).update_fields(task_id, status="waiting_approval")

    await emit_event(
        task_id,
        "approval",
        title=f"等待审批：{tool_name}",
        content=reason or "高风险工具调用需要你确认",
        payload={
            "approval_id": approval_id,
            "tool": tool_name,
            "arguments": arguments,
            "status": "pending",
        },
        log_level="warn",
    )

    deadline = asyncio.get_event_loop().time() + settings.approval_timeout_sec
    while asyncio.get_event_loop().time() < deadline:
        async with session_scope() as session:
            status = await TaskRepository(session).get_status(task_id)
            if status == "cancelling":
                raise CancelledError()
            row = await session.get(Approval, approval_id)
            if row and row.status == "approved":
                await TaskRepository(session).update_fields(task_id, status="running")
                await emit_event(
                    task_id,
                    "approval",
                    title=f"已批准：{tool_name}",
                    payload={"approval_id": approval_id, "status": "approved"},
                    log_level="success",
                )
                return True
            if row and row.status == "rejected":
                await TaskRepository(session).update_fields(task_id, status="running")
                await emit_event(
                    task_id,
                    "approval",
                    title=f"已拒绝：{tool_name}",
                    payload={"approval_id": approval_id, "status": "rejected"},
                    log_level="error",
                )
                return False
            if row and row.status == "expired":
                await TaskRepository(session).update_fields(task_id, status="running")
                await emit_event(
                    task_id,
                    "approval",
                    title=f"审批已过期：{tool_name}",
                    payload={"approval_id": approval_id, "status": "expired"},
                    log_level="error",
                )
                return False
        await asyncio.sleep(1.0)

    async with session_scope() as session:
        row = await session.get(Approval, approval_id)
        if row and row.status == "pending":
            row.status = "expired"
            row.decided_at = datetime.now(timezone.utc)
        await TaskRepository(session).update_fields(task_id, status="running")
    await emit_event(
        task_id,
        "approval",
        title=f"审批超时：{tool_name}",
        payload={"approval_id": approval_id, "status": "expired"},
        log_level="error",
    )
    return False


async def decide_approval(approval_id: str, approve: bool) -> Approval:
    async with session_scope() as session:
        row = await session.get(Approval, approval_id)
        if row is None:
            raise ValueError("审批不存在")
        if row.status != "pending":
            raise ValueError(f"审批已结束（{row.status}）")
        row.status = "approved" if approve else "rejected"
        row.decided_at = datetime.now(timezone.utc)
        await session.flush()
        await session.refresh(row)
        # Detach for response after session closes
        session.expunge(row)
        return row


async def list_pending_approvals(task_id: str | None = None) -> list[Approval]:
    async with session_scope() as session:
        stmt = select(Approval).where(Approval.status == "pending").order_by(Approval.created_at.desc())
        if task_id:
            stmt = stmt.where(Approval.task_id == task_id)
        rows = (await session.execute(stmt)).scalars().all()
        for row in rows:
            session.expunge(row)
        return list(rows)
