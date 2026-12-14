from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token
from backend.db.session import get_session_factory
from backend.models.runtime import Approval
from backend.runtime.approvals import decide_approval
from backend.runtime.audit import write_audit
from backend.runtime.hitl import post_user_message
from backend.schemas.task import (
    ApprovalRead,
    TaskCreate,
    TaskDetail,
    TaskListResponse,
    TaskMessageCreate,
    TaskRead,
)
from backend.services.task_service import TaskService

router = APIRouter(
    prefix="/api/tasks",
    tags=["tasks"],
    dependencies=[Depends(require_api_token)],
)


@router.get("", response_model=TaskListResponse)
async def list_tasks(session: AsyncSession = Depends(get_db)) -> TaskListResponse:
    return await TaskService(session).list_tasks()


@router.post("", response_model=TaskRead, status_code=201)
async def create_task(
    payload: TaskCreate,
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> TaskRead:
    row = await TaskService(session).create_task(payload)
    await write_audit(
        action="task.create",
        actor=str(getattr(request.state, "api_actor", "")),
        role=str(getattr(request.state, "api_role", "")),
        resource=row.id,
        detail=row.name,
    )
    return row


@router.post("/{task_id}/messages")
async def inject_message(task_id: str, payload: TaskMessageCreate):
    msg_id = await post_user_message(task_id, payload.content)
    return {"id": msg_id, "ok": True}


@router.get("/approvals/pending", response_model=list[ApprovalRead])
async def pending_approvals(session: AsyncSession = Depends(get_db)) -> list[ApprovalRead]:
    rows = (
        await session.execute(
            select(Approval).where(Approval.status == "pending").order_by(Approval.created_at.desc())
        )
    ).scalars().all()
    return [ApprovalRead.model_validate(x) for x in rows]


@router.post("/approvals/{approval_id}/decide", response_model=ApprovalRead)
async def decide(approval_id: str, approve: bool = True) -> ApprovalRead:
    try:
        row = await decide_approval(approval_id, approve)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ApprovalRead.model_validate(row)


@router.get("/artifacts/{artifact_id}/download")
async def download_artifact(artifact_id: str, session: AsyncSession = Depends(get_db)):
    path, row = await TaskService(session).get_artifact_file(artifact_id)
    return FileResponse(path, filename=row.name, media_type=row.content_type)


@router.get("/{task_id}", response_model=TaskDetail)
async def get_task(task_id: str, session: AsyncSession = Depends(get_db)) -> TaskDetail:
    return await TaskService(session).get_task(task_id)


@router.post("/{task_id}/cancel", response_model=TaskRead)
async def cancel_task(task_id: str, session: AsyncSession = Depends(get_db)) -> TaskRead:
    return await TaskService(session).cancel_task(task_id)


@router.post("/{task_id}/retry", response_model=TaskRead)
async def retry_task(task_id: str, session: AsyncSession = Depends(get_db)) -> TaskRead:
    return await TaskService(session).retry_task(task_id)


@router.get("/{task_id}/events")
async def list_events(
    task_id: str, after_seq: int = 0, session: AsyncSession = Depends(get_db)
):
    items = await TaskService(session).list_events_after(task_id, after_seq)
    return {"items": items}


@router.get("/{task_id}/stream")
async def stream_events(task_id: str):
    async def event_generator():
        after = 0
        idle = 0
        factory = get_session_factory()
        while idle < 600:
            async with factory() as session:
                service = TaskService(session)
                try:
                    detail = await service.get_task(task_id)
                except HTTPException:
                    yield f"event: error\ndata: {json.dumps({'detail': 'not found'})}\n\n"
                    return
                events = [e for e in detail.events if e.seq > after]
                for event in events:
                    after = event.seq
                    idle = 0
                    payload = event.model_dump(mode="json")
                    yield f"event: timeline\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                status_payload = {
                    "status": detail.status,
                    "result": detail.result,
                    "error_message": detail.error_message,
                    "approvals": [
                        a.model_dump(mode="json")
                        for a in detail.approvals
                        if a.status == "pending"
                    ],
                    "artifacts": [a.model_dump(mode="json") for a in detail.artifacts],
                }
                yield f"event: status\ndata: {json.dumps(status_payload, ensure_ascii=False)}\n\n"
                if detail.status in {"completed", "failed", "cancelled", "timed_out"}:
                    yield "event: done\ndata: {}\n\n"
                    return
            idle += 1
            await asyncio.sleep(0.8)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
