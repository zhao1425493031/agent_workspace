from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api import catalog, health, tasks
from backend.core.config import FRONTEND_DIR, get_settings
from backend.db.seed import seed_defaults
from backend.db.session import close_db, get_session_factory, init_db
from backend.workers.runner import TaskWorker

get_settings.cache_clear()
settings = get_settings()
worker = TaskWorker()


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_settings.cache_clear()
    current = get_settings()
    print(
        f"[agent-workspace] mode={current.executor_mode} dialect={current.db_dialect} version={current.app_version}",
        flush=True,
    )
    await init_db(current)
    async with get_session_factory()() as session:
        await seed_defaults(session)
    await worker.start()
    try:
        yield
    finally:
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
app.include_router(tasks.router)
app.include_router(catalog.router)
app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")


@app.get("/")
def index():
    return FileResponse(FRONTEND_DIR / "index.html")
