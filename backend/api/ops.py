from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token
from backend.core.config import get_settings
from backend.models.audit import AuditLog
from backend.models.schedule import Schedule
from backend.models.task import Task
from backend.repositories.task_repo import TaskRepository
from backend.runtime.metrics import prometheus_text, snapshot

router = APIRouter(tags=["ops"])


@router.get("/api/metrics")
async def metrics():
    return PlainTextResponse(prometheus_text(), media_type="text/plain; version=0.0.4")


@router.get("/api/metrics/json", dependencies=[Depends(require_api_token)])
async def metrics_json():
    return snapshot()


@router.get("/api/audit", dependencies=[Depends(require_api_token)])
async def list_audit(session: AsyncSession = Depends(get_db), limit: int = 50):
    rows = (
        await session.execute(
            select(AuditLog).order_by(AuditLog.created_at.desc()).limit(max(1, min(limit, 200)))
        )
    ).scalars().all()
    return [
        {
            "id": r.id,
            "action": r.action,
            "actor": r.actor,
            "role": r.role,
            "resource": r.resource,
            "detail": r.detail[:500],
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in rows
    ]


class ScheduleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    cron: str = Field(default="0 * * * *", max_length=64)
    agent: str = "Orchestrator"
    task_name: str = ""
    task_description: str = ""
    enabled: bool = True


@router.get("/api/schedules", dependencies=[Depends(require_api_token)])
async def list_schedules(session: AsyncSession = Depends(get_db)):
    rows = (await session.execute(select(Schedule).order_by(Schedule.created_at.desc()))).scalars().all()
    return [
        {
            "id": r.id,
            "name": r.name,
            "cron": r.cron,
            "agent": r.agent,
            "task_name": r.task_name,
            "enabled": bool(r.enabled),
            "last_run_at": r.last_run_at.isoformat() if r.last_run_at else None,
        }
        for r in rows
    ]


@router.post("/api/schedules", dependencies=[Depends(require_api_token)], status_code=201)
async def create_schedule(payload: ScheduleCreate, session: AsyncSession = Depends(get_db)):
    row = Schedule(
        id=str(uuid.uuid4()),
        name=payload.name.strip(),
        cron=payload.cron.strip(),
        agent=payload.agent.strip() or "Orchestrator",
        task_name=(payload.task_name or payload.name).strip(),
        task_description=payload.task_description.strip(),
        enabled=1 if payload.enabled else 0,
        created_at=datetime.now(timezone.utc),
    )
    session.add(row)
    await session.commit()
    return {"id": row.id, "ok": True}


class WebhookTask(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    agent: str = "Orchestrator"
    secret: str = ""


@router.post("/api/hooks/task", status_code=201)
async def webhook_create_task(payload: WebhookTask, session: AsyncSession = Depends(get_db)):
    """Webhook trigger — auth via body.secret matching API_TOKEN (or extra tokens)."""
    settings = get_settings()
    if payload.secret not in settings.api_token_roles:
        raise HTTPException(status_code=401, detail="invalid webhook secret")
    now = datetime.now(timezone.utc)
    task = Task(
        id=str(uuid.uuid4()),
        name=payload.name.strip(),
        description=payload.description.strip(),
        agent=payload.agent.strip() or "Orchestrator",
        status="pending",
        result="",
        error_message="",
        attempt=0,
        max_attempts=settings.task_max_attempts,
        image_urls_json="[]",
        checkpoint_json="{}",
        created_at=now,
        updated_at=now,
    )
    await TaskRepository(session).create(task)
    await session.commit()
    return {"id": task.id, "status": "pending"}
