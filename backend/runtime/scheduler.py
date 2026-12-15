from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from backend.core.config import get_settings
from backend.db.session import session_scope
from backend.models.schedule import Schedule
from backend.models.task import Task
from backend.repositories.task_repo import TaskRepository

logger = logging.getLogger(__name__)


def _parse_cron_minute_hour(cron: str) -> tuple[set[int] | None, set[int] | None]:
    """Minimal cron: ``m h * * *`` — minute and hour fields only."""
    parts = (cron or "").strip().split()
    if len(parts) < 2:
        return None, None

    def _field(raw: str, lo: int, hi: int) -> set[int] | None:
        if raw == "*":
            return None
        out: set[int] = set()
        for piece in raw.split(","):
            piece = piece.strip()
            if piece.isdigit():
                out.add(int(piece))
            elif "/" in piece and piece.startswith("*/"):
                step = int(piece[2:] or "1")
                out.update(range(lo, hi + 1, max(1, step)))
        return out or None

    return _field(parts[0], 0, 59), _field(parts[1], 0, 23)


def cron_matches(cron: str, when: datetime) -> bool:
    minutes, hours = _parse_cron_minute_hour(cron)
    if minutes is not None and when.minute not in minutes:
        return False
    if hours is not None and when.hour not in hours:
        return False
    return True


class SchedulerLoop:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if not get_settings().scheduler_enabled:
            return
        if self._task:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="scheduler")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self._tick()
            except Exception:  # noqa: BLE001
                logger.exception("scheduler tick failed")
            try:
                await asyncio.wait_for(
                    self._stop.wait(), timeout=get_settings().scheduler_poll_sec
                )
            except asyncio.TimeoutError:
                pass

    async def _tick(self) -> None:
        now = datetime.now(timezone.utc)
        async with session_scope() as session:
            rows = list(
                (
                    await session.execute(select(Schedule).where(Schedule.enabled == 1))
                ).scalars().all()
            )
            for row in rows:
                if row.last_run_at and (now - row.last_run_at) < timedelta(minutes=1):
                    continue
                if not cron_matches(row.cron, now.astimezone()):
                    continue
                kind = (getattr(row, "job_kind", None) or "task").strip() or "task"
                if kind == "host_probe":
                    row.last_run_at = now
                    row.next_run_at = now + timedelta(minutes=1)
                    # Run outside this write txn after commit via flag
                    session.info.setdefault("host_probe_jobs", []).append(row.name)
                    logger.info("Scheduler queued host_probe from %s", row.name)
                    continue
                task = Task(
                    id=str(uuid.uuid4()),
                    name=row.task_name or row.name,
                    description=row.task_description or f"scheduled:{row.name}",
                    agent=row.agent or "Orchestrator",
                    status="pending",
                    result="",
                    error_message="",
                    attempt=0,
                    max_attempts=get_settings().task_max_attempts,
                    image_urls_json="[]",
                    checkpoint_json="{}",
                    created_by="system:scheduler",
                    created_at=now,
                    updated_at=now,
                )
                await TaskRepository(session).create(task)
                row.last_run_at = now
                row.next_run_at = now + timedelta(minutes=1)
                logger.info("Scheduler enqueued task %s from %s", task.id, row.name)
            probe_names = list(session.info.get("host_probe_jobs") or [])
            await _purge_old_audit(session, now)
        if probe_names:
            try:
                from backend.runtime.alerts import maybe_fire_host_alerts
                from backend.runtime.tools.host_tools import probe_hosts_batch

                result = await probe_hosts_batch()
                await maybe_fire_host_alerts(result)
            except Exception:  # noqa: BLE001
                logger.exception("scheduled host_probe failed (%s)", ",".join(probe_names))


async def _purge_old_audit(session, now: datetime) -> None:
    from sqlalchemy import delete

    from backend.models.audit import AuditLog

    days = int(get_settings().audit_retention_days or 0)
    if days <= 0:
        return
    cutoff = now - timedelta(days=days)
    await session.execute(delete(AuditLog).where(AuditLog.created_at < cutoff))
