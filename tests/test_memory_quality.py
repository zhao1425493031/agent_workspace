from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.core.config import Settings
from backend.db.base import Base
from backend.models.memory import TaskMemory
from backend.models.task import Task
from backend.runtime import embeddings as emb
from backend.runtime.embeddings import embed_text, embed_text_detailed, probe_embedding
from backend.runtime.memory import memory_status, record_from_task, reindex_memories, search


def test_probe_local_ok(monkeypatch):
    settings = Settings(_env_file=None, embedding_provider="local")
    monkeypatch.setattr(emb, "get_settings", lambda: settings)
    out = probe_embedding()
    assert out["ok"] is True
    assert out["provider_used"] == "local"
    assert out["dim"] == emb.DIM
    assert "hash" in (out.get("hint") or "").lower() or "本地" in (out.get("hint") or "")


def test_openai_compatible_missing_url_falls_back(monkeypatch):
    settings = Settings(
        _env_file=None,
        embedding_provider="openai_compatible",
        embedding_base_url="",
    )
    monkeypatch.setattr(emb, "get_settings", lambda: settings)
    result = embed_text_detailed("hello", allow_fallback=True)
    assert result.fallback is True
    assert result.provider_used == "local"
    assert result.embedding == embed_text("hello")


def test_openai_compatible_strict_raises(monkeypatch):
    settings = Settings(
        _env_file=None,
        embedding_provider="openai_compatible",
        embedding_base_url="",
    )
    monkeypatch.setattr(emb, "get_settings", lambda: settings)
    with pytest.raises(RuntimeError):
        embed_text_detailed("hello", allow_fallback=False)


@pytest.mark.asyncio
async def test_reindex_and_status(tmp_path, monkeypatch):
    from backend.db import session as db_session
    from backend.runtime import memory as memory_mod

    await db_session.close_db()
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'mem.db').as_posix()}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    db_session._engine = engine
    db_session._session_factory = factory

    settings = Settings(
        _env_file=None,
        embedding_provider="local",
        memory_inject_limit=3,
        memory_search_scan_limit=100,
        memory_summary_max_chars=500,
    )
    monkeypatch.setattr(emb, "get_settings", lambda: settings)
    monkeypatch.setattr(memory_mod, "get_settings", lambda: settings)

    task_id = str(uuid.uuid4())
    mem_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    async with factory() as session:
        session.add(
            Task(
                id=task_id,
                name="t",
                description="",
                agent="Orchestrator",
                status="completed",
                result="",
                error_message="",
                attempt=0,
                max_attempts=1,
                image_urls_json="[]",
                checkpoint_json="{}",
                created_by="u1",
                created_at=now,
                updated_at=now,
                finished_at=now,
            )
        )
        session.add(
            TaskMemory(
                id=mem_id,
                task_id=task_id,
                title="FastAPI 部署笔记",
                summary="使用 uvicorn 与 docker compose",
                tags_json=json.dumps(["fastapi", "deploy"]),
                embedding_json="[]",
                created_by="u1",
                created_at=now,
            )
        )
        await session.commit()

    async with factory() as session:
        result = await reindex_memories(
            session, created_by="u1", admin=False, strict=True
        )
        assert result["ok"] is True
        assert result["updated"] == 1
        row = await session.get(TaskMemory, mem_id)
        assert row is not None
        emb_list = json.loads(row.embedding_json)
        assert isinstance(emb_list, list) and len(emb_list) == emb.DIM

    hits = await search("fastapi docker", created_by="u1", admin=False, limit=5)
    assert hits
    assert hits[0]["id"] == mem_id
    assert "fastapi" in [t.lower() for t in (hits[0].get("tags") or [])]

    async with factory() as session:
        st = await memory_status(session, created_by="u1", admin=False)
        assert st["total"] == 1
        assert st["memory_inject_limit"] == 3
        assert st["embedding"]["ok"] is True
        assert st["pgvector"]["enabled"] is False

    await engine.dispose()


@pytest.mark.asyncio
async def test_record_from_task_skips_short_chat(tmp_path, monkeypatch):
    from backend.db import session as db_session
    from backend.runtime import memory as memory_mod

    await db_session.close_db()
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'mem2.db').as_posix()}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    db_session._engine = engine
    db_session._session_factory = factory

    settings = Settings(
        _env_file=None,
        embedding_provider="local",
        memory_auto_min_chars=80,
        memory_auto_task_only=True,
        memory_auto_dedupe_threshold=0.92,
    )
    monkeypatch.setattr(memory_mod, "get_settings", lambda: settings)
    monkeypatch.setattr(emb, "get_settings", lambda: settings)

    task_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    async with factory() as session:
        session.add(
            Task(
                id=task_id,
                name="你好",
                description="",
                agent="Main",
                status="completed",
                execution_mode="chat",
                result="你好",
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()

    assert await record_from_task(task_id, "你好", "短") is None
    await engine.dispose()
