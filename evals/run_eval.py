"""Live model acceptance harness.

Usage (from repo root, venv active):
  python evals/verify_isolated.py  # recommended: does not write evaluation tasks to current DB
  python evals/run_eval.py        # runs against current DB
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def main() -> int:
    from backend.core.config import get_settings
    from backend.db.session import close_db, init_db
    from backend.services.eval_service import run_eval_suite

    get_settings.cache_clear()
    settings = get_settings()
    await init_db(settings)
    result = await run_eval_suite()
    for item in result.get("results") or []:
        tag = "PASS" if item.get("ok") else "FAIL"
        extra = item.get("error") or f"artifacts={item.get('artifacts')}"
        print(f"[{tag}] {item.get('id')} {extra}")
    print(f"Result: {result.get('passed')}/{result.get('total')}")
    await close_db()
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
