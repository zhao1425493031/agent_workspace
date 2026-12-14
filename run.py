from backend.core.config import ROOT_DIR, get_settings

if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    reload_enabled = settings.reload and settings.app_env == "development"
    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        reload=reload_enabled,
        reload_dirs=[str(ROOT_DIR / "backend"), str(ROOT_DIR / "frontend")] if reload_enabled else None,
    )
