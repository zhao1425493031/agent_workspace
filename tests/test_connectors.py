from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.core.crypto import encrypt_secret
from backend.db.base import Base
from backend.models.connectors import DataSource, HostTarget
from backend.runtime.ssh_runner import host_dict
from backend.runtime.tools.db_tools import (
    _tables_mentioned,
    _validate_select,
    build_dsn,
    db_schema,
    parse_dsn,
    probe_datasource,
    resolve_dsn,
    sql_query,
)
from backend.runtime.tools.registry import BUILTIN_TOOL_NAMES
from backend.services.pack_service import discover_local_packs


def test_validate_select_allows_with():
    sql = _validate_select("WITH x AS (SELECT 1 AS n) SELECT * FROM x")
    assert "WITH" in sql.upper()


def test_validate_select_rejects_writes():
    with pytest.raises(ValueError):
        _validate_select("DELETE FROM users")
    with pytest.raises(ValueError):
        _validate_select("SELECT 1; DROP TABLE users")
    with pytest.raises(ValueError):
        _validate_select("UPDATE users SET a=1")


def test_tables_mentioned():
    assert _tables_mentioned("SELECT * FROM users u JOIN orders o ON u.id=o.uid") == {
        "users",
        "orders",
    }


def test_new_connector_tools_and_packs():
    for name in ("db_schema", "sql_query", "host_status"):
        assert name in BUILTIN_TOOL_NAMES
    ids = {p["pack_id"] for p in discover_local_packs()}
    assert "data-query" in ids
    assert "infra-watch" in ids


@pytest.mark.asyncio
async def test_datasource_readonly_query(tmp_path, monkeypatch):
    from backend.db import session as db_session

    await db_session.close_db()
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'meta.db').as_posix()}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    db_session._engine = engine
    db_session._session_factory = factory

    biz = tmp_path / "biz.db"
    con = sqlite3.connect(biz)
    con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    con.execute("INSERT INTO items(name) VALUES ('alpha')")
    con.commit()
    con.close()

    source_id = str(uuid.uuid4())
    async with factory() as session:
        session.add(
            DataSource(
                id=source_id,
                name="biz",
                kind="sqlite",
                dsn_encrypted=encrypt_secret(str(biz)),
                table_allowlist_json='["items"]',
                enabled=True,
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )
        )
        await session.commit()

    ok, text = await db_schema("_", {"source_id": source_id})
    assert ok, text
    assert "items" in text

    ok, text = await sql_query("_", {"source_id": source_id, "sql": "SELECT name FROM items"})
    assert ok, text
    assert "alpha" in text

    ok, text = await sql_query("_", {"source_id": source_id, "sql": "DELETE FROM items"})
    assert not ok

    await engine.dispose()
    db_session._engine = None
    db_session._session_factory = None


@pytest.mark.asyncio
async def test_probe_datasource_ephemeral(tmp_path):
    biz = tmp_path / "probe.db"
    con = sqlite3.connect(biz)
    con.execute("CREATE TABLE t1 (id INTEGER)")
    con.commit()
    con.close()
    ok, detail = await probe_datasource(
        kind="sqlite",
        dsn=str(biz),
        table_allowlist=["t1"],
    )
    assert ok, detail
    assert "连接成功" in detail


@pytest.mark.asyncio
async def test_host_dict_shape(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'hosts.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        row = HostTarget(
            id=str(uuid.uuid4()),
            name="lab",
            host="127.0.0.1",
            port=22,
            username="ops",
            auth_type="key",
            secret_encrypted=encrypt_secret("fake-key"),
            check_allowlist_json='["uptime"]',
            enabled=True,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        session.add(row)
        await session.commit()
        data = host_dict(row)
    assert data["name"] == "lab"
    assert data["has_secret"] is True
    assert data["check_allowlist"] == ["uptime"]
    await engine.dispose()


def test_build_and_parse_mysql_dsn():
    dsn = build_dsn(
        "mysql",
        host="127.0.0.1",
        port=3306,
        username="root",
        password="s3cret!",
        database="shop",
    )
    assert dsn.startswith("mysql://")
    parsed = parse_dsn("mysql", dsn)
    assert parsed["host"] == "127.0.0.1"
    assert parsed["port"] == 3306
    assert parsed["username"] == "root"
    assert parsed["password"] == "s3cret!"
    assert parsed["database"] == "shop"


def test_resolve_dsn_keeps_password_when_blank():
    existing = build_dsn(
        "postgresql",
        host="db.internal",
        port=5432,
        username="app",
        password="keep-me",
        database="orders",
    )
    merged = resolve_dsn(
        "postgresql",
        connection={
            "host": "db.internal",
            "port": 5432,
            "username": "app",
            "password": "",
            "database": "orders",
        },
        existing_dsn=existing,
        keep_password_if_blank=True,
    )
    assert parse_dsn("postgresql", merged)["password"] == "keep-me"
