from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api import health, tasks
from backend.core.config import FRONTEND_DIR, get_settings
from backend.db.session import close_db, init_db
from backend.workers.runner import TaskWorker

settings = get_settings()
worker = TaskWorker(settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_db(settings)
    await worker.start()
    try:
        yield
    finally:
        await worker.stop()
        await close_db()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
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
app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")


@app.get("/")
def index():
    return FileResponse(FRONTEND_DIR / "index.html")
