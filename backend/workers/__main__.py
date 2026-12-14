from __future__ import annotations

import asyncio
import os


async def _amain() -> None:
    os.environ.setdefault("RUN_MODE", "worker")
    from backend.core.config import get_settings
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
    await init_db(settings)
    async with get_session_factory()() as session:
        await seed_defaults(session)
    worker = TaskWorker()
    scheduler = SchedulerLoop()
    await worker.start()
    if settings.scheduler_enabled:
        await scheduler.start()
    print(
        f"[agent-workspace-worker] v{settings.app_version} dialect={settings.db_dialect}",
        flush=True,
    )
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        if settings.scheduler_enabled:
            await scheduler.stop()
        await worker.stop()
        await close_db()


def main() -> None:
    asyncio.run(_amain())


if __name__ == "__main__":
    main()
