from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api import auth, catalog, evals_api, health, memory, ops, tasks
from backend.core.config import FRONTEND_DIR, get_settings
from backend.core.logging_setup import setup_logging
from backend.db.seed import seed_defaults
from backend.db.session import close_db, get_session_factory, init_db
from backend.runtime.scheduler import SchedulerLoop
from backend.workers.runner import TaskWorker

get_settings.cache_clear()
settings = get_settings()
setup_logging(
    log_dir=settings.log_dir,
    level=settings.log_level,
    max_bytes=settings.log_max_bytes,
    backup_count=settings.log_backup_count,
    retention_days=settings.log_retention_days,
)
worker = TaskWorker()
scheduler = SchedulerLoop()


def _assert_startup_safe(current) -> None:
    if not (current.api_token or "").strip():
        raise RuntimeError(
            "必须设置 API_TOKEN（非空）。请在 .env 中配置后重启。"
        )
    if current.app_env != "production":
        return
    weak = {"", "dev-change-me-agent-workspace-secret", "change-me", "secret"}
    if current.secret_key.strip().lower() in weak or len(current.secret_key) < 24:
        raise RuntimeError(
            "APP_ENV=production 需要设置足够强的 SECRET_KEY（至少 24 字符，勿用开发默认值）"
        )
    if current.reload:
        raise RuntimeError("APP_ENV=production 时请将 RELOAD=false")
    if current.cors_origins.strip() == "*":
        print(
            "[agent-workspace] warn: production CORS_ORIGINS=* 仅适合本机；对外请改为具体来源",
            flush=True,
        )


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_settings.cache_clear()
    current = get_settings()
    _assert_startup_safe(current)
    print(
        f"[agent-workspace] v{current.app_version} env={current.app_env} "
        f"mode={current.executor_mode} dialect={current.db_dialect} "
        f"http://{current.host}:{current.port}",
        flush=True,
    )
    await init_db(current)
    async with get_session_factory()() as session:
        await seed_defaults(session)
    await worker.start()
    await scheduler.start()
    try:
        yield
    finally:
        await scheduler.stop()
        await worker.stop()
        await close_db()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,  # v2 agent runtime
    lifespan=lifespan,
)

if settings.cors_origin_list != ["*"] or settings.app_env == "development":
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(ops.router)
app.include_router(tasks.router)
app.include_router(tasks.share_router)
app.include_router(catalog.router)
app.include_router(memory.router)
app.include_router(evals_api.router)
app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")


@app.get("/")
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/share.html")
def share_page():
    return FileResponse(FRONTEND_DIR / "share.html")
