from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token
from backend.core.config import get_settings
from backend.db.session import get_session_factory
from backend.models.agent import ModelConfig
from backend.models.audit import AuditLog
from backend.models.runtime import Approval
from backend.models.schedule import Schedule
from backend.models.task import Task
from backend.repositories.task_repo import TaskRepository
from backend.runtime.metrics import ai_breakdown, prometheus_text, snapshot
from backend.runtime.resources import collect_resources

router = APIRouter(tags=["ops"])


def _schedule_dict(r: Schedule) -> dict:
    return {
        "id": r.id,
        "name": r.name,
        "cron": r.cron,
        "agent": r.agent,
        "task_name": r.task_name,
        "task_description": r.task_description or "",
        "enabled": bool(r.enabled),
        "last_run_at": r.last_run_at.isoformat() if r.last_run_at else None,
        "next_run_at": r.next_run_at.isoformat() if r.next_run_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@router.get("/api/metrics", dependencies=[Depends(require_api_token)])
async def metrics():
    return PlainTextResponse(prometheus_text(), media_type="text/plain; version=0.0.4")


@router.get("/api/metrics/json", dependencies=[Depends(require_api_token)])
async def metrics_json():
    return snapshot()


@router.get("/api/dashboard", dependencies=[Depends(require_api_token)])
async def dashboard(session: AsyncSession = Depends(get_db)):
    settings = get_settings()
    stats = await TaskRepository(session).stats()
    metrics_snap = snapshot()
    counters = metrics_snap.get("counters") or {}

    model_count = int(
        await session.scalar(
            select(func.count()).select_from(ModelConfig).where(ModelConfig.enabled.is_(True))
        )
        or 0
    )
    schedule_total = int(await session.scalar(select(func.count()).select_from(Schedule)) or 0)
    schedule_enabled = int(
        await session.scalar(select(func.count()).select_from(Schedule).where(Schedule.enabled == 1))
        or 0
    )
    pending_approvals = int(
        await session.scalar(
            select(func.count()).select_from(Approval).where(Approval.status == "pending")
        )
        or 0
    )

    db_ok = False
    db_error = None
    try:
        await session.execute(text("SELECT 1"))
        db_ok = True
    except Exception as exc:  # noqa: BLE001
        db_error = str(exc)

    recent = (
        await session.execute(select(Task).order_by(Task.updated_at.desc()).limit(8))
    ).scalars().all()
    schedules = (
        await session.execute(
            select(Schedule).where(Schedule.enabled == 1).order_by(Schedule.created_at.desc()).limit(5)
        )
    ).scalars().all()

    total = int(stats.get("total") or 0)
    completed = int(stats.get("completed") or 0)
    failed = int(stats.get("failed") or 0)
    success_rate = round((completed / total) * 100, 1) if total else None

    return {
        "health": {
            "status": "ok" if db_ok else "degraded",
            "version": settings.app_version,
            "env": settings.app_env,
            "executor_mode": settings.executor_mode,
            "db_ok": db_ok,
            "db_error": db_error,
            "scheduler_enabled": settings.scheduler_enabled,
            "has_model": model_count > 0,
            "model_count": model_count,
        },
        "queue": {
            "total": total,
            "running": int(stats.get("running") or 0) + int(stats.get("waiting_approval") or 0),
            "pending": int(stats.get("pending") or 0) + int(stats.get("queued") or 0),
            "completed": completed,
            "failed": failed,
            "success_rate": success_rate,
            "pending_approvals": pending_approvals,
        },
        "usage": {
            "uptime_sec": metrics_snap.get("uptime_sec", 0),
            "llm_calls": counters.get("llm_calls", 0),
            "prompt_tokens": counters.get("llm_prompt_tokens", 0),
            "completion_tokens": counters.get("llm_completion_tokens", 0),
        },
        "schedules": {
            "total": schedule_total,
            "enabled": schedule_enabled,
            "items": [_schedule_dict(s) for s in schedules],
        },
        "recent_tasks": [
            {
                "id": t.id,
                "name": t.name,
                "status": t.status,
                "agent": t.agent,
                "updated_at": t.updated_at.isoformat() if t.updated_at else None,
            }
            for t in recent
        ],
        "resources": collect_resources(),
    }


@router.get("/api/ai-monitor", dependencies=[Depends(require_api_token)])
async def ai_monitor(session: AsyncSession = Depends(get_db)):
    """Per-process AI usage breakdown + recent task outcome by agent."""
    breakdown = ai_breakdown()
    recent = (
        await session.execute(select(Task).order_by(Task.updated_at.desc()).limit(40))
    ).scalars().all()
    by_agent: dict[str, dict[str, int]] = {}
    for t in recent:
        key = t.agent or "unknown"
        bucket = by_agent.setdefault(key, {"completed": 0, "failed": 0, "running": 0, "other": 0})
        if t.status == "completed":
            bucket["completed"] += 1
        elif t.status in {"failed", "timed_out"}:
            bucket["failed"] += 1
        elif t.status in {"running", "waiting_approval", "queued", "pending"}:
            bucket["running"] += 1
        else:
            bucket["other"] += 1
    return {
        **breakdown,
        "recent_by_agent": [
            {"name": k, **v} for k, v in sorted(by_agent.items(), key=lambda x: -(sum(x[1].values())))
        ],
    }


@router.get("/api/monitor", dependencies=[Depends(require_api_token)])
async def monitor():
    settings = get_settings()
    db_ok = False
    db_error = None
    try:
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(text("SELECT 1"))
        db_ok = True
    except Exception as exc:  # noqa: BLE001
        db_error = str(exc)

    snap = snapshot()
    resources = collect_resources()
    return {
        "service": {
            "name": "agent-workspace",
            "version": settings.app_version,
            "env": settings.app_env,
            "status": "ok" if db_ok else "degraded",
        },
        "components": [
            {"id": "api", "name": "API 服务", "ok": True, "detail": "进程在线"},
            {
                "id": "db",
                "name": "数据库",
                "ok": db_ok,
                "detail": settings.db_dialect if db_ok else (db_error or "不可用"),
            },
            {
                "id": "scheduler",
                "name": "定时调度",
                "ok": settings.scheduler_enabled,
                "detail": f"轮询 {settings.scheduler_poll_sec}s"
                if settings.scheduler_enabled
                else "已关闭（SCHEDULER_ENABLED）",
            },
            {
                "id": "executor",
                "name": "执行模式",
                "ok": settings.executor_mode != "demo",
                "detail": settings.executor_mode,
            },
        ],
        "resources": resources,
        "thresholds": {
            "fail_rate_warn": 20,
            "pending_queue_warn": 10,
            "approval_warn": 3,
        },
        "usage": snap,
        "hints": [
            "告警阈值可在前端「监控」页调整，并用于总览页提示。",
            "定时任务依赖 SCHEDULER_ENABLED=true。",
            "生产环境建议配置真实模型并关闭 demo 模式。",
        ],
    }


@router.get("/api/ops/alert-settings", dependencies=[Depends(require_api_token)])
async def get_alert_settings():
    settings = get_settings()
    return {
        "alert_webhook_url_set": bool(settings.alert_webhook_url),
        "alert_cpu_percent": settings.alert_cpu_percent,
        "alert_memory_percent": settings.alert_memory_percent,
    }


@router.post("/api/ops/check-alerts", dependencies=[Depends(require_api_token)])
async def check_alerts():
    from backend.runtime.alerts import maybe_fire_resource_alerts

    return await maybe_fire_resource_alerts()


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


class ScheduleUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    cron: str | None = Field(default=None, max_length=64)
    agent: str | None = None
    task_name: str | None = None
    task_description: str | None = None
    enabled: bool | None = None


@router.get("/api/schedules", dependencies=[Depends(require_api_token)])
async def list_schedules(session: AsyncSession = Depends(get_db)):
    rows = (await session.execute(select(Schedule).order_by(Schedule.created_at.desc()))).scalars().all()
    return [_schedule_dict(r) for r in rows]


@router.post(
    "/api/schedules",
    dependencies=[Depends(require_api_token)],
    status_code=201,
)
async def create_schedule(
    payload: ScheduleCreate, request: Request, session: AsyncSession = Depends(get_db)
):
    from backend.services.access import actor_from_request
    from backend.runtime.audit import write_audit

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
    actor = actor_from_request(request)
    await write_audit(
        action="schedule.create",
        actor=actor.actor,
        role=actor.role,
        resource=row.id,
        detail=row.name,
    )
    return _schedule_dict(row)


@router.patch("/api/schedules/{schedule_id}", dependencies=[Depends(require_api_token)])
async def update_schedule(
    schedule_id: str,
    payload: ScheduleUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    from backend.services.access import actor_from_request
    from backend.runtime.audit import write_audit

    row = await session.get(Schedule, schedule_id)
    if row is None:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.cron is not None:
        row.cron = payload.cron.strip()
    if payload.agent is not None:
        row.agent = payload.agent.strip() or row.agent
    if payload.task_name is not None:
        row.task_name = payload.task_name.strip()
    if payload.task_description is not None:
        row.task_description = payload.task_description.strip()
    if payload.enabled is not None:
        row.enabled = 1 if payload.enabled else 0
    await session.commit()
    await session.refresh(row)
    actor = actor_from_request(request)
    await write_audit(
        action="schedule.update",
        actor=actor.actor,
        role=actor.role,
        resource=schedule_id,
        detail=row.name,
    )
    return _schedule_dict(row)


@router.delete("/api/schedules/{schedule_id}", dependencies=[Depends(require_api_token)], status_code=204)
async def delete_schedule(
    schedule_id: str, request: Request, session: AsyncSession = Depends(get_db)
):
    from backend.services.access import actor_from_request
    from backend.runtime.audit import write_audit

    row = await session.get(Schedule, schedule_id)
    if row is None:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    await session.delete(row)
    await session.commit()
    actor = actor_from_request(request)
    await write_audit(
        action="schedule.delete",
        actor=actor.actor,
        role=actor.role,
        resource=schedule_id,
        detail="",
    )
    return None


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
    role = settings.api_token_roles[payload.secret]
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
        created_by=f"token:{payload.secret[:8]}***",
        created_at=now,
        updated_at=now,
    )
    await TaskRepository(session).create(task)
    await session.commit()
    return {"id": task.id, "status": "pending", "role": role}
