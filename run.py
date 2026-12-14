from backend.core.config import ROOT_DIR, get_settings
from backend.core.logging_setup import setup_logging, uvicorn_log_config

if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    setup_logging(
        log_dir=settings.log_dir,
        level=settings.log_level,
        max_bytes=settings.log_max_bytes,
        backup_count=settings.log_backup_count,
        retention_days=settings.log_retention_days,
    )
    # Windows 下 reload 容易残留旧 Worker 抢同一 SQLite；默认尊重 .env 的 RELOAD
    reload_enabled = bool(settings.reload) and settings.app_env == "development"
    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        reload=reload_enabled,
        reload_dirs=[str(ROOT_DIR / "backend"), str(ROOT_DIR / "frontend")] if reload_enabled else None,
        log_config=uvicorn_log_config(),
    )
