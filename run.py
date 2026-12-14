from backend.core.config import ROOT_DIR, get_settings

if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    # Windows 下 reload 容易残留旧 Worker 抢同一 SQLite；默认尊重 .env 的 RELOAD
    reload_enabled = bool(settings.reload) and settings.app_env == "development"
    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        reload=reload_enabled,
        reload_dirs=[str(ROOT_DIR / "backend"), str(ROOT_DIR / "frontend")] if reload_enabled else None,
    )
