from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from backend.core.config import Settings

logger = logging.getLogger(__name__)

# Columns introduced after v0.2 SQLite schema.
NEW_TASK_COLUMNS: dict[str, dict[str, str]] = {
    "error_message": {
        "sqlite": "TEXT NOT NULL DEFAULT ''",
        "mysql": "TEXT NOT NULL",
        "postgresql": "TEXT NOT NULL DEFAULT ''",
    },
    "attempt": {
        "sqlite": "INTEGER NOT NULL DEFAULT 0",
        "mysql": "INTEGER NOT NULL DEFAULT 0",
        "postgresql": "INTEGER NOT NULL DEFAULT 0",
    },
    "max_attempts": {
        "sqlite": "INTEGER NOT NULL DEFAULT 3",
        "mysql": "INTEGER NOT NULL DEFAULT 3",
        "postgresql": "INTEGER NOT NULL DEFAULT 3",
    },
    "lease_owner": {
        "sqlite": "VARCHAR(64)",
        "mysql": "VARCHAR(64) NULL",
        "postgresql": "VARCHAR(64)",
    },
    "lease_expires_at": {
        "sqlite": "DATETIME",
        "mysql": "DATETIME(6) NULL",
        "postgresql": "TIMESTAMPTZ",
    },
    "started_at": {
        "sqlite": "DATETIME",
        "mysql": "DATETIME(6) NULL",
        "postgresql": "TIMESTAMPTZ",
    },
    "finished_at": {
        "sqlite": "DATETIME",
        "mysql": "DATETIME(6) NULL",
        "postgresql": "TIMESTAMPTZ",
    },
}


NEW_AGENT_COLUMNS: dict[str, dict[str, str]] = {
    "tool_allowlist": {
        "sqlite": "TEXT NOT NULL DEFAULT '[]'",
        "mysql": "TEXT NOT NULL",
        "postgresql": "TEXT NOT NULL DEFAULT '[]'",
    },
}


async def ensure_schema(engine: AsyncEngine, settings: Settings) -> None:
    """Add missing columns when upgrading an existing database in place."""
    dialect = settings.db_dialect
    async with engine.begin() as conn:
        existing = await _existing_columns(conn, dialect, "tasks")
        if existing:
            for column, defs in NEW_TASK_COLUMNS.items():
                if column in existing:
                    continue
                ddl = defs[dialect]
                sql = f"ALTER TABLE tasks ADD COLUMN {column} {ddl}"
                logger.info("Applying schema upgrade: %s", sql)
                await conn.execute(text(sql))
                if dialect == "mysql" and column == "error_message":
                    await conn.execute(
                        text("UPDATE tasks SET error_message = '' WHERE error_message IS NULL")
                    )

        agent_cols = await _existing_columns(conn, dialect, "agents")
        if agent_cols:
            for column, defs in NEW_AGENT_COLUMNS.items():
                if column in agent_cols:
                    continue
                ddl = defs[dialect]
                sql = f"ALTER TABLE agents ADD COLUMN {column} {ddl}"
                logger.info("Applying schema upgrade: %s", sql)
                await conn.execute(text(sql))
                if dialect == "mysql" and column == "tool_allowlist":
                    await conn.execute(
                        text("UPDATE agents SET tool_allowlist = '[]' WHERE tool_allowlist IS NULL")
                    )


async def _existing_columns(conn, dialect: str, table: str) -> set[str]:  # type: ignore[no-untyped-def]
    if dialect == "sqlite":
        rows = await conn.execute(text(f"PRAGMA table_info({table})"))
        return {row[1] for row in rows.fetchall()}
    if dialect == "mysql":
        rows = await conn.execute(
            text(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table"
            ),
            {"table": table},
        )
        return {row[0] for row in rows.fetchall()}
    rows = await conn.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = :table"
        ),
        {"table": table},
    )
    return {row[0] for row in rows.fetchall()}
