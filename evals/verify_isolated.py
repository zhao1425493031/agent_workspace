"""Run live acceptance against configured models in an isolated temporary database.

Only model configurations are read from the current database. Existing tasks,
files, schedules and approvals are never changed. No secrets enter the report.
"""
from __future__ import annotations
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.orm import make_transient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def main() -> int:
    from backend.core.config import get_settings
    from backend.models.agent import ModelConfig
    from backend.db import session as db
    from backend.db.seed import seed_defaults
    from backend.runtime import artifacts
    from backend.services.eval_service import run_eval_suite
    settings = get_settings()
    source = create_async_engine(settings.database_url)
    async with async_sessionmaker(source)() as session:
        models = list((await session.execute(select(ModelConfig).where(ModelConfig.enabled.is_(True)))).scalars().all())
        for model in models:
            session.expunge(model)
            make_transient(model)
    await source.dispose()
    if not models:
        print("No enabled model configured; live evaluation was not run.")
        return 2
    with tempfile.TemporaryDirectory(prefix="agent-eval-") as directory:
        root = Path(directory)
        settings.database_url = f"sqlite+aiosqlite:///{(root / 'eval.db').as_posix()}"
        settings.db_dialect = "sqlite"
        settings.workspace_sandbox_dir = root / "workspace"
        settings.executor_mode = "llm"
        artifacts.DATA_DIR = root
        await db.init_db(settings)
        async with db.session_scope() as session:
            await seed_defaults(session)
            session.add_all(models)
        try:
            result = await run_eval_suite()
            report = Path(__file__).resolve().parents[1] / "doc" / "live-eval-results.json"
            report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            for item in result["results"]:
                print(f"{'PASS' if item['ok'] else 'FAIL'} {item['id']}: {item.get('seconds')}s {item.get('error', '')}", flush=True)
            print(f"Live acceptance: {result['passed']}/{result['total']}", flush=True)
            return 0 if result["ok"] else 1
        finally:
            await db.close_db()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(asyncio.run(main()))
