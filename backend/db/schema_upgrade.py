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
    "skill_ids": {
        "sqlite": "TEXT NOT NULL DEFAULT '[]'",
        "mysql": "TEXT NOT NULL",
        "postgresql": "TEXT NOT NULL DEFAULT '[]'",
    },
    "pack_id": {
        "sqlite": "VARCHAR(120)",
        "mysql": "VARCHAR(120) NULL",
        "postgresql": "VARCHAR(120)",
    },
}

NEW_MEMORY_COLUMNS: dict[str, dict[str, str]] = {
    "embedding_json": {
        "sqlite": "TEXT NOT NULL DEFAULT '[]'",
        "mysql": "TEXT NOT NULL",
        "postgresql": "TEXT NOT NULL DEFAULT '[]'",
    },
}

NEW_TASK_EXTRA_COLUMNS: dict[str, dict[str, str]] = {
    "execution_mode": {
        "sqlite": "VARCHAR(16) NOT NULL DEFAULT 'auto'",
        "mysql": "VARCHAR(16) NOT NULL DEFAULT 'auto'",
        "postgresql": "VARCHAR(16) NOT NULL DEFAULT 'auto'",
    },
    "image_urls_json": {
        "sqlite": "TEXT NOT NULL DEFAULT '[]'",
        "mysql": "TEXT NOT NULL",
        "postgresql": "TEXT NOT NULL DEFAULT '[]'",
    },
    "checkpoint_json": {
        "sqlite": "TEXT NOT NULL DEFAULT '{}'",
        "mysql": "TEXT NOT NULL",
        "postgresql": "TEXT NOT NULL DEFAULT '{}'",
    },
    "created_by": {
        "sqlite": "VARCHAR(64)",
        "mysql": "VARCHAR(64) NULL",
        "postgresql": "VARCHAR(64)",
    },
}

NEW_MEMORY_OWNER_COLUMNS: dict[str, dict[str, str]] = {
    "created_by": {
        "sqlite": "VARCHAR(64)",
        "mysql": "VARCHAR(64) NULL",
        "postgresql": "VARCHAR(64)",
    },
}

NEW_APPROVAL_COLUMNS: dict[str, dict[str, str]] = {
    "approval_chain_json": {
        "sqlite": "TEXT NOT NULL DEFAULT '[]'",
        "mysql": "TEXT NOT NULL",
        "postgresql": "TEXT NOT NULL DEFAULT '[]'",
    },
    "approval_step": {
        "sqlite": "INTEGER NOT NULL DEFAULT 0",
        "mysql": "INTEGER NOT NULL DEFAULT 0",
        "postgresql": "INTEGER NOT NULL DEFAULT 0",
    },
}

NEW_TASK_MESSAGE_COLUMNS: dict[str, dict[str, str]] = {
    "attachments_json": {
        "sqlite": "TEXT NOT NULL DEFAULT '[]'",
        "mysql": "TEXT NOT NULL",
        "postgresql": "TEXT NOT NULL DEFAULT '[]'",
    },
    "reply_kind": {
        "sqlite": "VARCHAR(16) NOT NULL DEFAULT 'followup'",
        "mysql": "VARCHAR(16) NOT NULL DEFAULT 'followup'",
        "postgresql": "VARCHAR(16) NOT NULL DEFAULT 'followup'",
    },
}

NEW_SCHEDULE_COLUMNS: dict[str, dict[str, str]] = {
    "job_kind": {
        "sqlite": "VARCHAR(32) NOT NULL DEFAULT 'task'",
        "mysql": "VARCHAR(32) NOT NULL DEFAULT 'task'",
        "postgresql": "VARCHAR(32) NOT NULL DEFAULT 'task'",
    },
}

NEW_TASK_WORKSPACE_COLUMNS: dict[str, dict[str, str]] = {
    "workspace_id": {
        "sqlite": "VARCHAR(36)",
        "mysql": "VARCHAR(36) NULL",
        "postgresql": "VARCHAR(36)",
    },
    "repo_id": {
        "sqlite": "VARCHAR(36)",
        "mysql": "VARCHAR(36) NULL",
        "postgresql": "VARCHAR(36)",
    },
    "pending_hitl_id": {
        "sqlite": "VARCHAR(36)",
        "mysql": "VARCHAR(36) NULL",
        "postgresql": "VARCHAR(36)",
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

        mem_cols = await _existing_columns(conn, dialect, "task_memories")
        if mem_cols:
            for column, defs in {**NEW_MEMORY_COLUMNS, **NEW_MEMORY_OWNER_COLUMNS}.items():
                if column in mem_cols:
                    continue
                ddl = defs[dialect]
                sql = f"ALTER TABLE task_memories ADD COLUMN {column} {ddl}"
                logger.info("Applying schema upgrade: %s", sql)
                await conn.execute(text(sql))

        if existing:
            for column, defs in NEW_TASK_EXTRA_COLUMNS.items():
                if column in existing:
                    continue
                ddl = defs[dialect]
                sql = f"ALTER TABLE tasks ADD COLUMN {column} {ddl}"
                logger.info("Applying schema upgrade: %s", sql)
                await conn.execute(text(sql))

        approval_cols = await _existing_columns(conn, dialect, "approvals")
        if approval_cols:
            for column, defs in NEW_APPROVAL_COLUMNS.items():
                if column in approval_cols:
                    continue
                ddl = defs[dialect]
                sql = f"ALTER TABLE approvals ADD COLUMN {column} {ddl}"
                logger.info("Applying schema upgrade: %s", sql)
                await conn.execute(text(sql))

        message_cols = await _existing_columns(conn, dialect, "task_messages")
        if message_cols:
            for column, defs in NEW_TASK_MESSAGE_COLUMNS.items():
                if column in message_cols:
                    continue
                ddl = defs[dialect]
                sql = f"ALTER TABLE task_messages ADD COLUMN {column} {ddl}"
                logger.info("Applying schema upgrade: %s", sql)
                await conn.execute(text(sql))

        schedule_cols = await _existing_columns(conn, dialect, "schedules")
        if schedule_cols:
            for column, defs in NEW_SCHEDULE_COLUMNS.items():
                if column in schedule_cols:
                    continue
                ddl = defs[dialect]
                sql = f"ALTER TABLE schedules ADD COLUMN {column} {ddl}"
                logger.info("Applying schema upgrade: %s", sql)
                await conn.execute(text(sql))

        if existing:
            for column, defs in NEW_TASK_WORKSPACE_COLUMNS.items():
                if column in existing:
                    continue
                ddl = defs[dialect]
                sql = f"ALTER TABLE tasks ADD COLUMN {column} {ddl}"
                logger.info("Applying schema upgrade: %s", sql)
                await conn.execute(text(sql))

        await _ensure_task_event_unique_seq(conn, dialect)


async def _ensure_task_event_unique_seq(conn, dialect: str) -> None:  # type: ignore[no-untyped-def]
    """Ensure UNIQUE(task_id, seq) exists for atomic event ordering."""
    index_name = "uq_task_events_task_seq"
    try:
        if dialect == "sqlite":
            rows = await conn.execute(text("PRAGMA index_list(task_events)"))
            names = {row[1] for row in rows.fetchall()}
            if index_name not in names and "idx_events_task_seq" not in names:
                # Deduplicate colliding seqs then add unique index
                await _dedupe_event_seqs(conn)
                await conn.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS uq_task_events_task_seq "
                        "ON task_events(task_id, seq)"
                    )
                )
            elif "idx_events_task_seq" in names:
                # recreate as unique if possible
                await _dedupe_event_seqs(conn)
                await conn.execute(text("DROP INDEX IF EXISTS idx_events_task_seq"))
                await conn.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS uq_task_events_task_seq "
                        "ON task_events(task_id, seq)"
                    )
                )
        elif dialect == "postgresql":
            await _dedupe_event_seqs(conn)
            await conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_task_events_task_seq "
                    "ON task_events(task_id, seq)"
                )
            )
        elif dialect == "mysql":
            rows = await conn.execute(
                text(
                    "SELECT INDEX_NAME FROM information_schema.STATISTICS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task_events' "
                    "AND INDEX_NAME = :name"
                ),
                {"name": index_name},
            )
            if rows.first() is None:
                await _dedupe_event_seqs(conn)
                await conn.execute(
                    text(
                        "CREATE UNIQUE INDEX uq_task_events_task_seq ON task_events(task_id, seq)"
                    )
                )
    except Exception:  # noqa: BLE001
        logger.exception("Failed to ensure unique (task_id, seq) on task_events")


async def _dedupe_event_seqs(conn) -> None:  # type: ignore[no-untyped-def]
    """Reassign seq within each task to be contiguous and unique."""
    rows = await conn.execute(
        text("SELECT id, task_id, seq FROM task_events ORDER BY task_id, seq, id")
    )
    by_task: dict[str, list[tuple[int, int]]] = {}
    for event_id, task_id, seq in rows.fetchall():
        by_task.setdefault(task_id, []).append((event_id, seq))
    for task_id, items in by_task.items():
        for new_seq, (event_id, old_seq) in enumerate(items, start=1):
            if new_seq == old_seq:
                continue
            await conn.execute(
                text("UPDATE task_events SET seq = :seq WHERE id = :id"),
                {"seq": new_seq, "id": event_id},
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
