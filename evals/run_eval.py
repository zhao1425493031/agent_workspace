"""Minimal agent eval harness.

Usage (from repo root, venv active):
  set EXECUTOR_MODE=demo
  python evals/run_eval.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def main() -> int:
    from backend.core.config import get_settings
    from backend.db.session import close_db, get_session_factory, init_db
    from backend.runtime.agent_loop import run_agent
    from backend.runtime.delivery import list_artifact_names
    from backend.models.task import Task
    from backend.repositories.task_repo import TaskRepository
    import uuid
    from datetime import datetime, timezone

    get_settings.cache_clear()
    settings = get_settings()
    await init_db(settings)

    cases = json.loads((ROOT / "evals" / "cases.json").read_text(encoding="utf-8"))
    passed = 0
    for case in cases:
        task_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        async with get_session_factory()() as session:
            repo = TaskRepository(session)
            await repo.create(
                Task(
                    id=task_id,
                    name=case["name"],
                    description=case.get("description") or "",
                    agent=case.get("agent") or "Orchestrator",
                    status="running",
                    result="",
                    error_message="",
                    attempt=1,
                    max_attempts=1,
                    image_urls_json="[]",
                    checkpoint_json="{}",
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.commit()

        # Force demo path for deterministic eval unless case says otherwise
        object.__setattr__(settings, "executor_mode", case.get("mode") or "demo")
        try:
            await run_agent(
                task_id,
                case.get("agent") or "Orchestrator",
                case["name"],
                case.get("description") or "",
            )
            names = await list_artifact_names(task_id)
            suffixes = case.get("expect_artifacts_suffix") or []
            ok = all(any(n.lower().endswith(s) for n in names) for s in suffixes) if suffixes else bool(names)
            print(f"[{'PASS' if ok else 'FAIL'}] {case['id']} artifacts={names}")
            passed += int(ok)
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] {case['id']} error={exc}")

    await close_db()
    total = len(cases)
    print(f"Result: {passed}/{total}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
