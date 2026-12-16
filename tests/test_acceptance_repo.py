"""Local-repo writes must satisfy page delivery acceptance."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.db import session as db
from backend.db.base import Base
from backend.models.repos import LocalRepo
from backend.models.runtime import TaskEvent
from backend.models.task import Task
from backend.runtime.acceptance import check_delivery


@pytest_asyncio.fixture
async def repo_runtime(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db, "_session_factory", factory)

    repo_root = tmp_path / "hp"
    (repo_root / "app").mkdir(parents=True)
    html = repo_root / "app" / "index.html"
    html.write_text("<html><body><h1>WonderChat</h1></body></html>", encoding="utf-8")

    repo_id = str(uuid.uuid4())
    task_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    async with factory() as session:
        session.add(
            LocalRepo(
                id=repo_id,
                name="HomePage",
                root_path=str(repo_root.resolve()),
                description="",
                ignore_json="[]",
                enabled=True,
                created_by="admin",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            Task(
                id=task_id,
                name="做一个宣传主页",
                description="",
                agent="Orchestrator",
                status="running",
                execution_mode="task",
                repo_id=repo_id,
            )
        )
        session.add(
            TaskEvent(
                task_id=task_id,
                seq=1,
                event_type="repo_write",
                title="写入仓库文件 app/index.html",
                content="ok",
                payload_json=json.dumps(
                    {"path": "app/index.html", "repo_id": repo_id, "bytes": 40},
                    ensure_ascii=False,
                ),
            )
        )
        await session.commit()
    yield task_id
    await engine.dispose()


@pytest.mark.asyncio
async def test_check_delivery_accepts_repo_html(repo_runtime):
    task_id = repo_runtime
    issues = await check_delivery(task_id, "做一个宣传主页", "page", "已完成")
    assert issues == []


@pytest.mark.asyncio
async def test_check_delivery_still_fails_without_files(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'empty.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db, "_session_factory", factory)
    task_id = str(uuid.uuid4())
    async with factory() as session:
        session.add(
            Task(
                id=task_id,
                name="做一个宣传主页",
                description="",
                agent="Orchestrator",
                status="running",
                execution_mode="task",
            )
        )
        await session.commit()
    issues = await check_delivery(task_id, "做一个宣传主页", "page", "口头说完了")
    assert issues
    first = issues[0]
    blob = (first.get("message") if isinstance(first, dict) else str(first)).lower()
    assert "html" in blob
    await engine.dispose()
