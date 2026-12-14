from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Select, case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.models.task import Task, TaskLog


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, task: Task) -> Task:
        self.session.add(task)
        await self.session.flush()
        return task

    async def get(self, task_id: str, *, with_logs: bool = False) -> Task | None:
        stmt: Select[tuple[Task]] = select(Task).where(Task.id == task_id)
        if with_logs:
            stmt = stmt.options(selectinload(Task.logs))
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_all(self, *, created_by: str | None = None, admin: bool = False) -> list[Task]:
        stmt = select(Task).order_by(Task.updated_at.desc(), Task.created_at.desc())
        if not admin:
            if created_by:
                stmt = stmt.where(Task.created_by == created_by)
            else:
                stmt = stmt.where(Task.id == "__none__")
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def stats(self, *, created_by: str | None = None, admin: bool = False) -> dict[str, int]:
        stmt = select(Task.status, func.count()).group_by(Task.status)
        if not admin:
            if created_by:
                stmt = stmt.where(Task.created_by == created_by)
            else:
                stmt = stmt.where(Task.id == "__none__")
        result = await self.session.execute(stmt)
        counts = {status: total for status, total in result.all()}
        total = sum(counts.values())
        return {
            "total": total,
            "pending": counts.get("pending", 0),
            "queued": counts.get("queued", 0),
            "running": counts.get("running", 0),
            "waiting_approval": counts.get("waiting_approval", 0),
            "completed": counts.get("completed", 0),
            "failed": counts.get("failed", 0),
            "cancelled": counts.get("cancelled", 0),
            "cancelling": counts.get("cancelling", 0),
            "timed_out": counts.get("timed_out", 0),
        }

    async def add_log(self, task_id: str, message: str, level: str = "info") -> TaskLog:
        log = TaskLog(task_id=task_id, message=message, level=level, created_at=utcnow())
        self.session.add(log)
        await self.session.execute(
            update(Task).where(Task.id == task_id).values(updated_at=utcnow())
        )
        await self.session.flush()
        return log

    async def update_fields(self, task_id: str, **fields: Any) -> None:
        fields["updated_at"] = utcnow()
        await self.session.execute(update(Task).where(Task.id == task_id).values(**fields))

    async def claim_next(self, worker_id: str, lease_sec: int) -> Task | None:
        """Claim one runnable task using a short lease. Dialect-safe optimistic claim.

        Also reclaim expired leases for running / waiting_approval so a crash
        during approval cannot leave the task stuck forever.
        """
        from backend.core.config import get_settings
        from backend.models.runtime import Approval

        now = utcnow()
        lease_until = now + timedelta(seconds=lease_sec)
        expired_lease = (
            (Task.lease_expires_at.is_not(None) & (Task.lease_expires_at < now))
            | (Task.lease_expires_at.is_(None)
               & (Task.updated_at < now - timedelta(seconds=get_settings().task_timeout_sec)))
        )
        reclaimable = Task.status.in_(("running", "waiting_approval")) & expired_lease
        # A crashed tool may already have changed external state. Never replay it silently.
        expired_ids = list((await self.session.execute(select(Task.id).where(
            Task.status.in_(("running", "waiting_approval", "cancelling")), expired_lease
        ))).scalars().all())
        if expired_ids:
            await self.session.execute(update(Approval).where(Approval.task_id.in_(expired_ids),
                Approval.status == "pending").values(status="expired", decided_at=now))
            await self.session.execute(update(Task).where(Task.id.in_(expired_ids), expired_lease).values(
                status="failed", error_message="执行进程中断，已保留会话和检查点。请检查已有产物后手动继续。",
                finished_at=now, lease_owner=None, lease_expires_at=None))

        stmt = (
            select(Task)
            .where(Task.status.in_(("pending", "queued")) | reclaimable)
            .order_by(
                case((Task.status.in_(("pending", "queued")), 0), else_=1),
                Task.created_at.asc(),
            )
            .limit(1)
        )
        if not get_settings().is_sqlite:
            stmt = stmt.with_for_update(skip_locked=True)

        candidates = await self.session.execute(stmt)
        task = candidates.scalar_one_or_none()
        if task is None:
            return None

        was_waiting = task.status == "waiting_approval"

        # Optimistic guard: only claim if still claimable.
        result = await self.session.execute(
            update(Task)
            .where(
                Task.id == task.id,
                (
                    Task.status.in_(("pending", "queued"))
                    | (
                        Task.status.in_(("running", "waiting_approval"))
                        & Task.lease_expires_at.is_not(None)
                        & (Task.lease_expires_at < now)
                    )
                ),
            )
            .values(
                status="running",
                lease_owner=worker_id,
                lease_expires_at=lease_until,
                attempt=int(task.attempt or 0) + 1,
                started_at=task.started_at or now,
                updated_at=now,
            )
        )
        if (result.rowcount or 0) == 0:
            return None

        if was_waiting:
            await self.session.execute(
                update(Approval)
                .where(Approval.task_id == task.id, Approval.status == "pending")
                .values(status="expired", decided_at=now)
            )
            await self.add_log(
                task.id,
                "审批等待中进程/租约过期，已将 pending 审批标记为 expired 并重新认领。",
                "warn",
            )

        await self.session.refresh(task)
        return task

    async def renew_lease(self, task_id: str, worker_id: str, lease_sec: int) -> bool:
        now = utcnow()
        result = await self.session.execute(
            update(Task)
            .where(
                Task.id == task_id,
                Task.lease_owner == worker_id,
                Task.status.in_(("running", "cancelling", "waiting_approval")),
            )
            .values(lease_expires_at=now + timedelta(seconds=lease_sec), updated_at=now)
        )
        return (result.rowcount or 0) > 0

    async def get_status(self, task_id: str) -> str | None:
        result = await self.session.execute(select(Task.status).where(Task.id == task_id))
        return result.scalar_one_or_none()
