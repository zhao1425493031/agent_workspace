from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.core.config import Settings, get_settings
from backend.db.base import Base
from backend.db.schema_upgrade import ensure_schema
from backend.models import agent as _agent_models  # noqa: F401
from backend.models import audit as _audit_models  # noqa: F401
from backend.models import collab as _collab_models  # noqa: F401
from backend.models import connectors as _connectors_models  # noqa: F401
from backend.models import hitl as _hitl_models  # noqa: F401
from backend.models import memory as _memory_models  # noqa: F401
from backend.models import pack as _pack_models  # noqa: F401
from backend.models import runtime as _runtime_models  # noqa: F401
from backend.models import schedule as _schedule_models  # noqa: F401
from backend.models import task as _task_models  # noqa: F401
from backend.models import user as _user_models  # noqa: F401
from backend.models import repos as _repos_models  # noqa: F401
from backend.models import workspace as _workspace_models  # noqa: F401

logger = logging.getLogger(__name__)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_sqlite_pragma_attached = False


def _build_engine(settings: Settings) -> AsyncEngine:
    kwargs: dict = {
        "echo": settings.db_echo,
        "pool_pre_ping": True,
    }
    if settings.is_sqlite:
        # timeout: wait on locks instead of failing immediately under concurrent writers
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    else:
        kwargs.update(
            {
                "pool_size": settings.db_pool_size,
                "max_overflow": settings.db_max_overflow,
                "pool_recycle": settings.db_pool_recycle,
            }
        )
    assert settings.database_url is not None
    return create_async_engine(settings.database_url, **kwargs)


async def init_db(settings: Settings | None = None) -> None:
    """Create tables + additive upgrades.

    Do **not** invoke ``alembic.command.upgrade`` inside the uvicorn process:
    Alembic's async env uses ``asyncio.run()``, which exits the host process
    (seen as immediate return to the shell after migration logs).

    Production/Compose should run ``alembic upgrade head`` in the entrypoint
    before starting the API. Local SQLite uses create_all + ensure_schema.
    """
    global _engine, _session_factory, _sqlite_pragma_attached
    settings = settings or get_settings()
    if _engine is None:
        _engine = _build_engine(settings)
        _session_factory = async_sessionmaker(_engine, expire_on_commit=False)

    assert _engine is not None
    if settings.is_sqlite and not _sqlite_pragma_attached:
        from sqlalchemy import event

        def _sqlite_on_connect(connection, _record) -> None:  # type: ignore[no-untyped-def]
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

        event.listen(_engine.sync_engine, "connect", _sqlite_on_connect)
        _sqlite_pragma_attached = True

    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    if settings.schema_bootstrap != "alembic_only":
        await ensure_schema(_engine, settings)
    else:
        logger.info(
            "SCHEMA_BOOTSTRAP=alembic_only — expecting prior `alembic upgrade head` "
            "(Compose entrypoint); create_all already ensured base tables exist"
        )


async def close_db() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        raise RuntimeError("Database is not initialized. Call init_db() first.")
    return _session_factory


async def get_session() -> AsyncIterator[AsyncSession]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
