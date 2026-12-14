from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from backend.core.config import get_settings
from backend.core.logging_setup import setup_logging
from backend.db.session import close_db, get_session_factory, init_db, session_scope
from backend.models.pack import MediaJob
from backend.runtime.tools.media_tools import run_ffmpeg_job, video_generate

logger = logging.getLogger(__name__)


class MediaWorker:
    def __init__(self) -> None:
        self._owner = f"media-{socket.gethostname()[:20]}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="media-worker")
        logger.info("media-worker started owner=%s", self._owner)

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        settings = get_settings()
        poll = max(0.5, float(settings.worker_poll_interval_sec))
        while not self._stop.is_set():
            try:
                claimed = await self._claim()
                if claimed is None:
                    await asyncio.sleep(poll)
                    continue
                await self._run_job(claimed)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("media-worker loop error")
                await asyncio.sleep(poll)

    async def _claim(self) -> dict | None:
        async with session_scope() as session:
            row = (
                await session.execute(
                    select(MediaJob)
                    .where(MediaJob.status == "queued")
                    .order_by(MediaJob.created_at.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            row.status = "running"
            row.lease_owner = self._owner
            row.attempt = int(row.attempt or 0) + 1
            row.updated_at = datetime.now(timezone.utc)
            await session.flush()
            return {
                "id": row.id,
                "task_id": row.task_id,
                "kind": row.kind,
                "payload_json": row.payload_json,
            }

    async def _run_job(self, job: dict) -> None:
        try:
            payload = json.loads(job.get("payload_json") or "{}")
        except json.JSONDecodeError:
            payload = {}
        ok = False
        result = ""
        kind = str(job.get("kind") or "")
        task_id = str(job.get("task_id") or "")
        try:
            if kind == "ffmpeg":
                ok, result = await run_ffmpeg_job(
                    task_id,
                    op=str(payload.get("op") or "concat"),
                    inputs=list(payload.get("inputs") or []),
                    output=str(payload.get("output") or "media/out.mp4"),
                    args=dict(payload.get("args") or payload),
                )
            elif kind == "video_generate":
                ok, result = await video_generate(task_id, payload)
            else:
                result = f"未知 media kind：{kind}"
        except Exception as exc:  # noqa: BLE001
            result = str(exc)
            ok = False

        async with session_scope() as session:
            row = await session.get(MediaJob, job["id"])
            if row is None:
                return
            row.status = "succeeded" if ok else "failed"
            row.result_json = json.dumps({"ok": ok, "message": result[:8000]}, ensure_ascii=False)
            row.error_message = "" if ok else result[:2000]
            row.finished_at = datetime.now(timezone.utc)
            row.updated_at = datetime.now(timezone.utc)


async def main() -> None:
    get_settings.cache_clear()
    settings = get_settings()
    setup_logging(
        log_dir=settings.log_dir,
        level=settings.log_level,
        max_bytes=settings.log_max_bytes,
        backup_count=settings.log_backup_count,
        retention_days=settings.log_retention_days,
    )
    # Ensure media tools run inline in this process
    object.__setattr__(settings, "worker_kind", "media")
    object.__setattr__(settings, "media_worker_enabled", True)
    await init_db(settings)
    worker = MediaWorker()
    await worker.start()
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await worker.stop()
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
