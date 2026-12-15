"""Conversation/task delete cleans DB rows and on-disk dirs."""

from hashlib import sha256

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.core.config import Settings
from backend.db.base import Base
from backend.models.hitl import TaskMessage
from backend.models.pack import MediaJob
from backend.models.runtime import Artifact, TaskEvent
from backend.models.task import Task
from backend.runtime import artifacts as artifacts_mod
from backend.services.access import Actor
from backend.services import task_service as task_service_mod
from backend.services.task_service import TaskService


def _scope(task_id: str) -> str:
    return sha256(task_id.encode()).hexdigest()[:20]


@pytest_asyncio.fixture
async def delete_env(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")

    @event.listens_for(engine.sync_engine, "connect")
    def _fk(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("PRAGMA foreign_keys=ON"))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        _env_file=None,
        db_sqlite_path=tmp_path / "test.db",
        workspace_sandbox_dir=tmp_path / "sandbox",
    )
    monkeypatch.setattr(task_service_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(artifacts_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(task_service_mod, "get_settings", lambda: settings)

    art_dir = tmp_path / "artifacts" / "del-1"
    art_dir.mkdir(parents=True)
    (art_dir / "out.txt").write_text("x", encoding="utf-8")
    ws = tmp_path / "sandbox" / _scope("del-1")
    ws.mkdir(parents=True)
    (ws / "note.md").write_text("y", encoding="utf-8")

    async with factory() as session:
        await session.execute(text("PRAGMA foreign_keys=ON"))
        session.add(
            Task(
                id="del-1",
                name="待删对话",
                description="",
                agent="Main Agent",
                status="completed",
                execution_mode="chat",
                created_by="user-a",
            )
        )
        await session.flush()
        session.add(TaskMessage(id="m1", task_id="del-1", role="user", content="hi", consumed=1))
        session.add(TaskEvent(task_id="del-1", seq=1, event_type="status", title="", content="", payload_json="{}"))
        session.add(
            Artifact(
                id="a1",
                task_id="del-1",
                name="out.txt",
                relative_path="artifacts/del-1/out.txt",
                content_type="text/plain",
                size_bytes=1,
            )
        )
        session.add(
            MediaJob(
                id="mj1",
                task_id="del-1",
                kind="ffmpeg",
                status="done",
                payload_json="{}",
                result_json="{}",
            )
        )
        await session.commit()
    yield factory, settings, tmp_path
    await engine.dispose()


@pytest.mark.asyncio
async def test_delete_task_removes_rows_and_dirs(delete_env):
    factory, settings, root = delete_env

    async with factory() as session:
        await session.execute(text("PRAGMA foreign_keys=ON"))
        svc = TaskService(session)
        await svc.delete_task(
            "del-1",
            actor=Actor(role="user", user_id="user-a", actor="user-a", auth_type="session"),
        )

    async with factory() as session:
        assert await session.get(Task, "del-1") is None
        msgs = (await session.execute(select(TaskMessage).where(TaskMessage.task_id == "del-1"))).scalars().all()
        events = (await session.execute(select(TaskEvent).where(TaskEvent.task_id == "del-1"))).scalars().all()
        arts = (await session.execute(select(Artifact).where(Artifact.task_id == "del-1"))).scalars().all()
        jobs = (await session.execute(select(MediaJob).where(MediaJob.task_id == "del-1"))).scalars().all()
        assert msgs == [] and events == [] and arts == [] and jobs == []

    assert not (root / "artifacts" / "del-1").exists()
    assert not (root / "sandbox" / _scope("del-1")).exists()


@pytest.mark.asyncio
async def test_delete_task_forbidden_for_other_user(delete_env):
    factory, settings, _ = delete_env
    async with factory() as session:
        svc = TaskService(session)
        with pytest.raises(HTTPException) as exc:
            await svc.delete_task(
                "del-1",
                actor=Actor(role="user", user_id="other", actor="other", auth_type="session"),
            )
        assert exc.value.status_code in (403, 404)


@pytest.mark.asyncio
async def test_delete_all_tasks_only_own(delete_env):
    factory, settings, root = delete_env
    art_dir = root / "artifacts" / "del-2"
    art_dir.mkdir(parents=True)
    (art_dir / "out.txt").write_text("z", encoding="utf-8")

    async with factory() as session:
        await session.execute(text("PRAGMA foreign_keys=ON"))
        session.add(
            Task(
                id="del-2",
                name="他人对话",
                description="",
                agent="Main Agent",
                status="completed",
                execution_mode="chat",
                created_by="user-b",
            )
        )
        await session.flush()
        session.add(
            Artifact(
                id="a2",
                task_id="del-2",
                name="out.txt",
                relative_path="artifacts/del-2/out.txt",
                content_type="text/plain",
                size_bytes=1,
            )
        )
        await session.commit()

    async with factory() as session:
        await session.execute(text("PRAGMA foreign_keys=ON"))
        svc = TaskService(session)
        deleted = await svc.delete_all_tasks(
            actor=Actor(role="user", user_id="user-a", actor="user-a", auth_type="session"),
        )
        assert deleted == 1

    async with factory() as session:
        assert await session.get(Task, "del-1") is None
        assert await session.get(Task, "del-2") is not None

    assert not (root / "artifacts" / "del-1").exists()
    assert (root / "artifacts" / "del-2" / "out.txt").exists()


@pytest.mark.asyncio
async def test_delete_all_tasks_admin_clears_visible(delete_env):
    factory, settings, root = delete_env
    async with factory() as session:
        await session.execute(text("PRAGMA foreign_keys=ON"))
        session.add(
            Task(
                id="del-3",
                name="另一用户",
                description="",
                agent="Main Agent",
                status="completed",
                execution_mode="chat",
                created_by="user-b",
            )
        )
        await session.commit()

    async with factory() as session:
        await session.execute(text("PRAGMA foreign_keys=ON"))
        svc = TaskService(session)
        deleted = await svc.delete_all_tasks(
            actor=Actor(role="admin", user_id="admin", actor="admin", auth_type="session"),
        )
        assert deleted == 2

    async with factory() as session:
        assert await session.get(Task, "del-1") is None
        assert await session.get(Task, "del-3") is None
