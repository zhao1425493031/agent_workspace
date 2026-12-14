from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.models.task import Task
from backend.repositories.task_repo import TaskRepository
from backend.schemas.task import TaskCreate, TaskDetail, TaskListResponse, TaskRead, TaskStats

AGENTS = {"Main Agent", "Developer Agent", "DevOps Agent", "Research Agent"}

TERMINAL = {"completed", "failed", "cancelled", "timed_out"}
RETRYABLE = {"failed", "timed_out"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TaskService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = TaskRepository(session)
        self.settings = get_settings()

    async def list_tasks(self) -> TaskListResponse:
        items = await self.repo.list_all()
        stats = await self.repo.stats()
        return TaskListResponse(
            items=[TaskRead.model_validate(item) for item in items],
            stats=TaskStats(**stats),
        )

    async def get_task(self, task_id: str) -> TaskDetail:
        task = await self.repo.get(task_id, with_logs=True)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return TaskDetail.model_validate(task)

    async def create_task(self, payload: TaskCreate) -> TaskRead:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="任务名称不能为空")
        if payload.agent not in AGENTS:
            raise HTTPException(status_code=422, detail="无效的 Agent")

        now = _utcnow()
        task = Task(
            id=str(uuid.uuid4()),
            name=name,
            description=payload.description.strip(),
            agent=payload.agent,
            status="pending",
            result="",
            error_message="",
            attempt=0,
            max_attempts=self.settings.task_max_attempts,
            created_at=now,
            updated_at=now,
        )
        await self.repo.create(task)
        await self.repo.add_log(task.id, "任务已创建，等待后台执行。")
        await self.session.commit()
        await self.session.refresh(task)
        return TaskRead.model_validate(task)

    async def cancel_task(self, task_id: str) -> TaskRead:
        task = await self.repo.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task.status in TERMINAL:
            raise HTTPException(status_code=409, detail=f"任务已结束（{task.status}），无法取消")
        if task.status == "cancelling":
            return TaskRead.model_validate(task)

        if task.status in {"pending", "queued"}:
            await self.repo.update_fields(
                task_id,
                status="cancelled",
                finished_at=_utcnow(),
                lease_owner=None,
                lease_expires_at=None,
            )
            await self.repo.add_log(task_id, "任务已取消。", "warn")
        else:
            await self.repo.update_fields(task_id, status="cancelling")
            await self.repo.add_log(task_id, "已请求取消，等待执行器停止……", "warn")

        await self.session.commit()
        refreshed = await self.repo.get(task_id)
        assert refreshed is not None
        return TaskRead.model_validate(refreshed)

    async def retry_task(self, task_id: str) -> TaskRead:
        task = await self.repo.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task.status not in RETRYABLE:
            raise HTTPException(status_code=409, detail="仅失败或超时的任务可重试")
        if task.attempt >= task.max_attempts:
            raise HTTPException(status_code=409, detail="已达到最大重试次数")

        await self.repo.update_fields(
            task_id,
            status="pending",
            result="",
            error_message="",
            finished_at=None,
            started_at=None,
            lease_owner=None,
            lease_expires_at=None,
        )
        await self.repo.add_log(task_id, "任务已重新入队，等待执行。")
        await self.session.commit()
        refreshed = await self.repo.get(task_id)
        assert refreshed is not None
        return TaskRead.model_validate(refreshed)
