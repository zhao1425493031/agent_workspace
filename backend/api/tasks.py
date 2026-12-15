from __future__ import annotations

import asyncio
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token, require_roles
from backend.db.session import get_session_factory
from backend.models.collab import TaskComment, TaskShare
from backend.models.runtime import Approval, Artifact
from backend.models.task import Task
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
from backend.services.access import Actor, actor_from_request, assert_can_access_owned, ownership_key
from backend.services.task_service import TaskService

router = APIRouter(
    prefix="/api/tasks",
    tags=["tasks"],
    dependencies=[Depends(require_api_token)],
)

share_router = APIRouter(tags=["share"])


class CommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class ShareCreate(BaseModel):
    days: int = Field(default=7, ge=1, le=90)


@router.get("", response_model=TaskListResponse)
async def list_tasks(
    request: Request, session: AsyncSession = Depends(get_db)
) -> TaskListResponse:
    return await TaskService(session).list_tasks(actor_from_request(request))


@router.post("", response_model=TaskRead, status_code=201)
async def create_task(
    payload: TaskCreate,
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> TaskRead:
    actor = actor_from_request(request)
    from backend.runtime.quota import assert_can_create_task

    await assert_can_create_task(session, actor)
    row = await TaskService(session).create_task(payload, actor=actor)
    await write_audit(
        action="task.create",
        actor=str(getattr(request.state, "api_actor", "")),
        role=str(getattr(request.state, "api_role", "")),
        resource=row.id,
        detail=row.name,
    )
    return row


@router.post("/claim-orphans", dependencies=[Depends(require_roles("admin"))])
async def claim_orphans(request: Request, session: AsyncSession = Depends(get_db)):
    actor = actor_from_request(request)
    owner = ownership_key(actor) or "admin"
    count = await TaskService(session).claim_orphan_tasks(owner=owner)
    await write_audit(
        action="task.claim_orphans",
        actor=actor.actor,
        role=actor.role,
        resource="tasks",
        detail=f"claimed={count} owner={owner}",
    )
    return {"claimed": count, "owner": owner}


@router.delete("/all")
async def delete_all_tasks(
    request: Request, session: AsyncSession = Depends(get_db)
) -> dict[str, int]:
    actor = actor_from_request(request)
    deleted = await TaskService(session).delete_all_tasks(actor=actor)
    await write_audit(
        action="task.delete_all",
        actor=actor.user_id or actor.actor or actor.role,
        role=actor.role,
        resource="tasks",
        detail=f"deleted={deleted}",
    )
    return {"deleted": deleted}


@router.post("/{task_id}/messages")
async def inject_message(
    task_id: str, payload: TaskMessageCreate, request: Request, session: AsyncSession = Depends(get_db)
):
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    assert_can_access_owned(created_by=task.created_by, actor=actor_from_request(request))
    content = (payload.content or "").strip()
    has_media = bool(payload.image_urls) or bool(payload.files)
    if not content and not has_media:
        raise HTTPException(status_code=422, detail="请输入内容或附带文件/图片")
    msg_id = await post_user_message(
        task_id,
        content or ("请分析这些图片。" if payload.image_urls else "请分析这些附件。"),
        execution_mode=payload.execution_mode,
        image_urls=payload.image_urls,
        files=[f.model_dump() for f in payload.files],
    )
    return {"id": msg_id, "ok": True}


@router.get("/approvals/pending", response_model=list[ApprovalRead])
async def pending_approvals(
    request: Request, session: AsyncSession = Depends(get_db)
) -> list[ApprovalRead]:
    actor = actor_from_request(request)
    rows = (
        await session.execute(
            select(Approval).where(Approval.status == "pending").order_by(Approval.created_at.desc())
        )
    ).scalars().all()
    if actor.is_admin:
        return [ApprovalRead.model_validate(x) for x in rows]
    owner = ownership_key(actor)
    visible: list[ApprovalRead] = []
    for row in rows:
        task = await session.get(Task, row.task_id)
        if task and task.created_by == owner:
            visible.append(ApprovalRead.model_validate(row))
    return visible


@router.post("/approvals/{approval_id}/decide", response_model=ApprovalRead)
async def decide(
    approval_id: str, request: Request, approve: bool = True, session: AsyncSession = Depends(get_db)
) -> ApprovalRead:
    row = await session.get(Approval, approval_id)
    if row is None:
        raise HTTPException(status_code=404, detail="审批不存在")
    task = await session.get(Task, row.task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    actor = actor_from_request(request)
    assert_can_access_owned(created_by=task.created_by, actor=actor)
    try:
        decided = await decide_approval(approval_id, approve, actor=actor)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await write_audit(
        action="approval.decide",
        actor=actor.actor,
        role=actor.role,
        resource=approval_id,
        detail=f"approve={approve} tool={row.tool_name}",
    )
    return ApprovalRead.model_validate(decided)


@router.get("/artifacts/{artifact_id}/download")
async def download_artifact(
    artifact_id: str, request: Request, session: AsyncSession = Depends(get_db)
):
    path, row = await TaskService(session).get_artifact_file(
        artifact_id, actor=actor_from_request(request)
    )
    return FileResponse(path, filename=row.name, media_type=row.content_type)


@router.get("/{task_id}", response_model=TaskDetail)
async def get_task(
    task_id: str, request: Request, session: AsyncSession = Depends(get_db)
) -> TaskDetail:
    return await TaskService(session).get_task(task_id, actor=actor_from_request(request))


@router.post("/{task_id}/cancel", response_model=TaskRead)
async def cancel_task(
    task_id: str, request: Request, session: AsyncSession = Depends(get_db)
) -> TaskRead:
    return await TaskService(session).cancel_task(task_id, actor=actor_from_request(request))


@router.post("/{task_id}/retry", response_model=TaskRead)
async def retry_task(
    task_id: str, request: Request, session: AsyncSession = Depends(get_db)
) -> TaskRead:
    return await TaskService(session).retry_task(task_id, actor=actor_from_request(request))


@router.post("/{task_id}/rerun", response_model=TaskRead, status_code=201)
async def rerun_task(
    task_id: str, request: Request, session: AsyncSession = Depends(get_db)
) -> TaskRead:
    return await TaskService(session).rerun_task(task_id, actor=actor_from_request(request))


@router.delete("/{task_id}", status_code=204)
async def delete_task(
    task_id: str, request: Request, session: AsyncSession = Depends(get_db)
) -> None:
    actor = actor_from_request(request)
    await TaskService(session).delete_task(task_id, actor=actor)
    await write_audit(
        action="task.delete",
        actor=actor.user_id or actor.actor or actor.role,
        role=actor.role,
        resource=f"task:{task_id}",
        detail="deleted conversation",
    )


@router.get("/{task_id}/events")
async def list_events(
    task_id: str,
    request: Request,
    after_seq: int = 0,
    session: AsyncSession = Depends(get_db),
):
    items = await TaskService(session).list_events_after(
        task_id, after_seq, actor=actor_from_request(request)
    )
    return {"items": items}


@router.get("/{task_id}/stream")
async def stream_events(task_id: str, request: Request, after_seq: int = 0):
    actor = actor_from_request(request)

    async def event_generator():
        try:
            after = max(0, after_seq, int(request.headers.get("last-event-id", "0")))
        except ValueError:
            after = max(0, after_seq)
        idle = 0
        factory = get_session_factory()
        while idle < 600:
            if await request.is_disconnected():
                return
            async with factory() as session:
                service = TaskService(session)
                try:
                    detail = await service.get_task(
                        task_id, after_seq=after, include_logs=False, actor=actor
                    )
                except HTTPException:
                    yield f"event: error\ndata: {json.dumps({'detail': 'not found'})}\n\n"
                    return
                events = [e for e in detail.events if e.seq > after]
                for event in events:
                    after = event.seq
                    idle = 0
                    payload = event.model_dump(mode="json")
                    yield f"id: {event.seq}\nevent: timeline\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                status_payload = {
                    "status": detail.status,
                    "messages": detail.messages,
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
        yield "event: stalled\ndata: {}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{task_id}/artifacts/download")
async def download_archive(
    task_id: str, request: Request, session: AsyncSession = Depends(get_db)
):
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    assert_can_access_owned(created_by=task.created_by, actor=actor_from_request(request))
    from io import BytesIO
    from backend.runtime.archive import build_archive
    content, _ = await build_archive(task_id)
    return StreamingResponse(BytesIO(content), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="deliverables.zip"',
        "Content-Length": str(len(content)), "Cache-Control":"no-store"})


@router.get("/{task_id}/comments")
async def list_comments(
    task_id: str, request: Request, session: AsyncSession = Depends(get_db)
):
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    assert_can_access_owned(created_by=task.created_by, actor=actor_from_request(request))
    rows = (
        await session.execute(
            select(TaskComment)
            .where(TaskComment.task_id == task_id)
            .order_by(TaskComment.created_at.asc())
        )
    ).scalars().all()
    return [
        {
            "id": r.id,
            "author": r.author,
            "body": r.body,
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in rows
    ]


@router.post("/{task_id}/comments", status_code=201)
async def add_comment(
    task_id: str,
    payload: CommentCreate,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    assert_can_access_owned(created_by=task.created_by, actor=actor_from_request(request))
    row = TaskComment(
        id=str(uuid.uuid4()),
        task_id=task_id,
        author=str(getattr(request.state, "api_actor", "user")),
        body=payload.body.strip(),
        created_at=datetime.now(timezone.utc),
    )
    session.add(row)
    await session.commit()
    return {
        "id": row.id,
        "author": row.author,
        "body": row.body,
        "created_at": row.created_at.isoformat(),
    }


@router.post("/{task_id}/share", status_code=201)
async def create_share(
    task_id: str,
    payload: ShareCreate,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    actor = actor_from_request(request)
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    assert_can_access_owned(created_by=task.created_by, actor=actor)
    token = secrets.token_urlsafe(24)
    days = max(1, min(int(payload.days), 90))
    row = TaskShare(
        token=token,
        task_id=task_id,
        expires_at=datetime.now(timezone.utc) + timedelta(days=days),
        created_at=datetime.now(timezone.utc),
    )
    session.add(row)
    await session.commit()
    await write_audit(
        action="share.create",
        actor=actor.actor,
        role=actor.role,
        resource=task_id,
        detail=f"token={token[:8]}*** days={days}",
    )
    return {
        "token": token,
        "url": f"/share.html?token={token}",
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


@router.delete("/{task_id}/share/{token}", status_code=204)
async def revoke_share(
    task_id: str, token: str, request: Request, session: AsyncSession = Depends(get_db)
):
    actor = actor_from_request(request)
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    assert_can_access_owned(created_by=task.created_by, actor=actor)
    row = await session.get(TaskShare, token)
    if row is None or row.task_id != task_id:
        raise HTTPException(status_code=404, detail="分享不存在")
    await session.delete(row)
    await session.commit()
    await write_audit(
        action="share.revoke",
        actor=actor.actor,
        role=actor.role,
        resource=task_id,
        detail=f"token={token[:8]}***",
    )
    return None


@share_router.get("/api/share/{token}")
async def get_shared_task(token: str, session: AsyncSession = Depends(get_db)):
    row = await session.get(TaskShare, token)
    if row is None:
        raise HTTPException(status_code=404, detail="分享不存在或已失效")
    if row.expires_at is None:
        raise HTTPException(status_code=410, detail="分享已失效（缺少过期时间）")
    exp = row.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp < datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="分享已过期")
    task = await session.get(Task, row.task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    artifacts = (
        await session.execute(
            select(Artifact).where(Artifact.task_id == task.id).order_by(Artifact.created_at.asc())
        )
    ).scalars().all()
    # Redact long results for public share surface.
    result = (task.result or "")[:4000]
    return {
        "id": task.id,
        "name": task.name,
        "description": (task.description or "")[:2000],
        "agent": task.agent,
        "status": task.status,
        "result": result,
        "error_message": (task.error_message or "")[:500],
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
        "expires_at": exp.isoformat(),
        "artifacts": [
            {"id": a.id, "name": a.name, "size_bytes": a.size_bytes, "content_type": a.content_type}
            for a in artifacts
        ],
    }
