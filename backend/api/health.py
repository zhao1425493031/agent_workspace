from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import text

from backend.core.config import get_settings
from backend.db.session import get_session_factory

router = APIRouter(tags=["health"])


@router.get("/api/health")
async def health():
    settings = get_settings()
    return {
        "status": "ok",
        "service": "agent-workspace",
        "version": settings.app_version,
        "env": settings.app_env,
        "db_dialect": settings.db_dialect,
    }


@router.get("/api/ready")
async def ready():
    settings = get_settings()
    db_ok = False
    db_error = None
    try:
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(text("SELECT 1"))
        db_ok = True
    except Exception as exc:  # noqa: BLE001 — surface readiness failure
        db_error = str(exc)

    status = "ok" if db_ok else "degraded"
    payload = {
        "status": status,
        "service": "agent-workspace",
        "version": settings.app_version,
        "db": {"ok": db_ok, "dialect": settings.db_dialect, "error": db_error},
    }
    return payload
