#!/bin/sh
set -e

MODE="${1:-api}"

echo "[entrypoint] mode=${MODE} env=${APP_ENV:-development}"

if [ "${SKIP_MIGRATIONS:-0}" != "1" ]; then
  echo "[entrypoint] alembic upgrade head"
  alembic upgrade head || {
    echo "[entrypoint] alembic failed; attempting create_all bootstrap then retry"
    python -c "from backend.db.session import init_db; import asyncio; asyncio.run(init_db())"
    alembic upgrade head
  }
fi

case "$MODE" in
  api)
    export RUN_MODE=api
    exec python run.py
    ;;
  worker)
    export RUN_MODE=worker
    exec python -m backend.workers
    ;;
  media)
    export RUN_MODE=worker
    exec python -m backend.workers.media
    ;;
  all)
    export RUN_MODE=all
    exec python run.py
    ;;
  *)
    exec "$@"
    ;;
esac
