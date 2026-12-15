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
        "job_kind": getattr(r, "job_kind", None) or "task",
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
    job_kind: str = Field(default="task", pattern="^(task|host_probe)$")
    agent: str = "Orchestrator"
    task_name: str = ""
    task_description: str = ""
    enabled: bool = True


class ScheduleUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    cron: str | None = Field(default=None, max_length=64)
    job_kind: str | None = Field(default=None, pattern="^(task|host_probe)$")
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
        job_kind=payload.job_kind or "task",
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
    if payload.job_kind is not None:
        row.job_kind = payload.job_kind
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


@router.get("/api/media-jobs", dependencies=[Depends(require_api_token)])
async def list_media_jobs(
    status: str = "",
    limit: int = 50,
    session: AsyncSession = Depends(get_db),
):
    from backend.models.pack import MediaJob

    lim = max(1, min(int(limit or 50), 200))
    q = select(MediaJob).order_by(MediaJob.created_at.desc()).limit(lim)
    if status.strip():
        q = q.where(MediaJob.status == status.strip())
    rows = (await session.execute(q)).scalars().all()
    counts = (
        await session.execute(
            select(MediaJob.status, func.count()).group_by(MediaJob.status)
        )
    ).all()
    return {
        "counts": {str(s): int(c) for s, c in counts},
        "items": [
            {
                "id": r.id,
                "task_id": r.task_id,
                "kind": r.kind,
                "status": r.status,
                "error_message": (r.error_message or "")[:500],
                "attempt": r.attempt,
                "created_at": r.created_at.isoformat() if r.created_at else "",
                "finished_at": r.finished_at.isoformat() if r.finished_at else "",
            }
            for r in rows
        ],
    }


@router.get("/api/hosts/probe-history", dependencies=[Depends(require_api_token)])
async def host_probe_history(
    host_id: str = "",
    limit: int = 50,
    session: AsyncSession = Depends(get_db),
):
    from backend.models.workspace import HostProbeHistory

    lim = max(1, min(int(limit or 50), 200))
    q = select(HostProbeHistory).order_by(HostProbeHistory.created_at.desc()).limit(lim)
    if host_id.strip():
        q = q.where(HostProbeHistory.host_id == host_id.strip())
    rows = (await session.execute(q)).scalars().all()
    return [
        {
            "id": r.id,
            "host_id": r.host_id,
            "level": r.level,
            "summary": r.summary[:500],
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in rows
    ]


@router.get("/api/approval-matrix", dependencies=[Depends(require_api_token)])
async def approval_matrix():
    from backend.core.config import get_settings
    from backend.runtime.pack_policies import approval_required_tools, tool_risk_matrix

    settings = get_settings()
    pack_tools = sorted(await approval_required_tools())
    return {
        "approval_chain": [
            x.strip() for x in (settings.approval_chain or "").split(",") if x.strip()
        ],
        "auto_approve_write_tools": settings.auto_approve_write_tools,
        "tool_risk_matrix": tool_risk_matrix(),
        "pack_approval_required_tools": pack_tools,
        "notes": [
            "run_shell 与 admin 风险工具默认需审批",
            "能力包 policies.approval_required_tools 强制审批",
            "生产环境未配置 APPROVAL_CHAIN 时 force 工具默认 operator→admin",
        ],
    }


@router.get("/api/deploys", dependencies=[Depends(require_api_token)])
async def list_deploys(limit: int = 50, session: AsyncSession = Depends(get_db)):
    from backend.models.workspace import DeployRelease

    lim = max(1, min(int(limit or 50), 200))
    rows = (
        await session.execute(
            select(DeployRelease).order_by(DeployRelease.created_at.desc()).limit(lim)
        )
    ).scalars().all()
    return [
        {
            "id": r.id,
            "task_id": r.task_id,
            "target": r.target,
            "dest_path": r.dest_path,
            "backup_path": r.backup_path,
            "preview_url": r.preview_url,
            "file_count": r.file_count,
            "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in rows
    ]


@router.post("/api/deploys/{release_id}/rollback", dependencies=[Depends(require_api_token)])
async def rollback_deploy(release_id: str, session: AsyncSession = Depends(get_db)):
    from pathlib import Path
    import shutil

    from backend.models.workspace import DeployRelease

    row = await session.get(DeployRelease, release_id)
    if row is None:
        raise HTTPException(status_code=404, detail="发布记录不存在")
    backup = Path(row.backup_path or "")
    dest = Path(row.dest_path or "")
    if not backup.is_dir():
        raise HTTPException(status_code=400, detail="无可用备份目录")
    dest.mkdir(parents=True, exist_ok=True)
    for child in dest.iterdir():
        if child.is_file():
            child.unlink(missing_ok=True)
        elif child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
    for path in backup.rglob("*"):
        if path.is_file():
            rel = path.relative_to(backup)
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, out)
    row.status = "rolled_back"
    await session.commit()
    return {"ok": True, "id": row.id, "dest_path": str(dest), "preview_url": row.preview_url}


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
