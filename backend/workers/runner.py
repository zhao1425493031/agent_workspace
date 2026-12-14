from __future__ import annotations

import asyncio
import logging
import socket
import uuid
from datetime import datetime, timezone

from backend.core.config import Settings, get_settings
from backend.db.session import session_scope
from backend.repositories.task_repo import TaskRepository
from backend.runtime.errors import CancelledError
from backend.services.executor import execute_task


logger = logging.getLogger(__name__)


def _worker_id() -> str:
    return f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"


class TaskWorker:
    async def _run_cancellable(self, task_id: str, agent: str, name: str, description: str) -> str:
        execution = asyncio.create_task(execute_task(task_id, agent, name, description))
        try:
            deadline = asyncio.get_running_loop().time() + self.settings.task_timeout_sec
            while True:
                done, _ = await asyncio.wait({execution}, timeout=0.25)
                async with session_scope() as session:
                    if await TaskRepository(session).get_status(task_id) == "cancelling":
                        raise CancelledError()
                if done:
                    return execution.result()
                if asyncio.get_running_loop().time() >= deadline:
                    raise asyncio.TimeoutError()
        finally:
            if not execution.done():
                execution.cancel()
            await asyncio.gather(execution, return_exceptions=True)

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings_override = settings
        self.worker_id = _worker_id()
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._running: set[asyncio.Task[None]] = set()

    @property
    def settings(self) -> Settings:
        return self._settings_override or get_settings()

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="task-worker")
        logger.info("Task worker started: %s", self.worker_id)

    async def stop(self) -> None:
        self._stop.set()
        for t in list(self._running):
            t.cancel()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._running:
            await asyncio.gather(*self._running, return_exceptions=True)
            self._running.clear()
        logger.info("Task worker stopped: %s", self.worker_id)

    async def _loop(self) -> None:
        concurrency = max(1, int(self.settings.worker_concurrency))
        while not self._stop.is_set():
            try:
                # prune finished
                self._running = {t for t in self._running if not t.done()}
                if len(self._running) < concurrency:
                    claimed = await self._claim_and_run_bg()
                    if claimed:
                        continue
                try:
                    await asyncio.wait_for(
                        self._stop.wait(),
                        timeout=self.settings.worker_poll_interval_sec,
                    )
                except asyncio.TimeoutError:
                    pass
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Worker loop error")
                await asyncio.sleep(self.settings.worker_poll_interval_sec)

    async def _claim_and_run_bg(self) -> bool:
        async with session_scope() as session:
            repo = TaskRepository(session)
            task = await repo.claim_next(self.worker_id, self.settings.worker_lease_sec)
            if task is None:
                return False
            meta = (
                task.id,
                task.agent,
                task.name,
                task.description,
                task.attempt,
                task.max_attempts,
            )
            await repo.add_log(task.id, f"Worker {self.worker_id} 开始执行（第 {task.attempt} 次）。")

        async def _runner() -> None:
            await self._execute(*meta)

        t = asyncio.create_task(_runner())
        self._running.add(t)
        return True

    async def _execute(
        self,
        task_id: str,
        agent: str,
        name: str,
        description: str,
        attempt: int,
        max_attempts: int,
    ) -> None:
        heartbeat = asyncio.create_task(self._heartbeat(task_id))
        completed_ok = False
        result = ""
        try:
            result = await self._run_cancellable(task_id, agent, name, description)
            async with session_scope() as session:
                from sqlalchemy import update
                from backend.models.task import Task
                await session.execute(update(Task).where(Task.id == task_id).values(updated_at=datetime.now(timezone.utc)))
                repo = TaskRepository(session)
                status = await repo.get_status(task_id)
                if status == "cancelling":
                    await repo.update_fields(
                        task_id,
                        status="cancelled",
                        finished_at=datetime.now(timezone.utc),
                        lease_owner=None,
                        lease_expires_at=None,
                    )
                    await repo.add_log(task_id, "任务已取消。", "warn")
                else:
                    from sqlalchemy import select
                    from backend.models.hitl import TaskMessage
                    pending = (await session.execute(select(TaskMessage.id).where(
                        TaskMessage.task_id == task_id, TaskMessage.role == "user",
                        TaskMessage.consumed == 0).limit(1))).first() is not None
                    await repo.update_fields(
                        task_id,
                        status="pending" if pending else "completed",
                        result="" if pending else result,
                        finished_at=None if pending else datetime.now(timezone.utc),
                        lease_owner=None,
                        lease_expires_at=None,
                        error_message="",
                    )
                    await repo.add_log(task_id, "Agent 执行结束。", "success")
                    completed_ok = not pending
            if completed_ok:
                try:
                    from backend.runtime.memory import record_from_task

                    await record_from_task(task_id, name, result)
                except Exception:  # noqa: BLE001
                    logger.exception("Failed to record task memory for %s", task_id)
        except asyncio.CancelledError:
            async with session_scope() as session:
                await TaskRepository(session).update_fields(task_id, status="failed",
                    error_message="服务停止，执行已中断；已保留会话与检查点，可手动继续。",
                    finished_at=datetime.now(timezone.utc), lease_owner=None, lease_expires_at=None)
            raise
        except CancelledError:
            async with session_scope() as session:
                repo = TaskRepository(session)
                await repo.update_fields(
                    task_id,
                    status="cancelled",
                    finished_at=datetime.now(timezone.utc),
                    lease_owner=None,
                    lease_expires_at=None,
                )
                await repo.add_log(task_id, "任务已取消。", "warn")
        except asyncio.TimeoutError:
            async with session_scope() as session:
                repo = TaskRepository(session)
                await repo.update_fields(
                    task_id,
                    status="timed_out",
                    error_message="任务执行超时",
                    finished_at=datetime.now(timezone.utc),
                    lease_owner=None,
                    lease_expires_at=None,
                )
                await repo.add_log(task_id, "任务执行超时。", "error")
                await repo.add_log(task_id, "执行已停止，保留会话与产物。请缩小范围或手动重试。", "warn")
        except Exception as exc:
            logger.exception("Task %s failed", task_id)
            msg = str(exc)
            async with session_scope() as session:
                repo = TaskRepository(session)
                await repo.update_fields(
                    task_id,
                    status="failed",
                    error_message=msg,
                    finished_at=datetime.now(timezone.utc),
                    lease_owner=None,
                    lease_expires_at=None,
                )
                await repo.add_log(task_id, f"任务失败：{exc}", "error")
        finally:
            from sqlalchemy import update
            from backend.models.runtime import Approval
            async with session_scope() as session:
                status = await TaskRepository(session).get_status(task_id)
                if status in {"completed", "failed", "cancelled", "timed_out"}:
                    await session.execute(update(Approval).where(Approval.task_id == task_id,
                        Approval.status == "pending").values(status="expired", decided_at=datetime.now(timezone.utc)))
            heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass

    async def _heartbeat(self, task_id: str) -> None:
        try:
            while True:
                await asyncio.sleep(self.settings.worker_heartbeat_sec)
                async with session_scope() as session:
                    ok = await TaskRepository(session).renew_lease(
                        task_id, self.worker_id, self.settings.worker_lease_sec
                    )
                if not ok:
                    return
        except asyncio.CancelledError:
            return
