from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.schemas.task import TaskCreate, TaskDetail, TaskListResponse, TaskRead
from backend.services.task_service import TaskService

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


@router.get("", response_model=TaskListResponse)
async def list_tasks(session: AsyncSession = Depends(get_db)) -> TaskListResponse:
    return await TaskService(session).list_tasks()


@router.post("", response_model=TaskRead, status_code=201)
async def create_task(
    payload: TaskCreate, session: AsyncSession = Depends(get_db)
) -> TaskRead:
    return await TaskService(session).create_task(payload)


@router.get("/{task_id}", response_model=TaskDetail)
async def get_task(task_id: str, session: AsyncSession = Depends(get_db)) -> TaskDetail:
    return await TaskService(session).get_task(task_id)


@router.post("/{task_id}/cancel", response_model=TaskRead)
async def cancel_task(task_id: str, session: AsyncSession = Depends(get_db)) -> TaskRead:
    return await TaskService(session).cancel_task(task_id)


@router.post("/{task_id}/retry", response_model=TaskRead)
async def retry_task(task_id: str, session: AsyncSession = Depends(get_db)) -> TaskRead:
    return await TaskService(session).retry_task(task_id)
