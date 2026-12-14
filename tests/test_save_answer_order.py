"""Assistant answers stay before mid-turn follow-up user messages."""

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.db.base import Base
from backend.db import session as db
from backend.models.hitl import TaskMessage
from backend.models.task import Task
from backend.runtime.conversation import save_answer


@pytest_asyncio.fixture
async def conv_db(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 't.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db, "_session_factory", factory)
    t0 = datetime(2026, 12, 15, 0, 6, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=30)
    async with factory() as session:
        session.add(
            Task(
                id="t1",
                name="hi",
                description="",
                agent="Main Agent",
                status="running",
                execution_mode="chat",
            )
        )
        await session.flush()
        session.add(
            TaskMessage(
                id="u1",
                task_id="t1",
                role="user",
                content="没找到这个文件",
                consumed=1,
                created_at=t0,
            )
        )
        session.add(
            TaskMessage(
                id="u2",
                task_id="t1",
                role="user",
                content="你给我生成",
                consumed=0,
                created_at=t1,
            )
        )
        await session.commit()
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_save_answer_inserts_before_pending_followup(conv_db):
    await save_answer("t1", "正在检查沙箱环境…")
    async with conv_db() as session:
        rows = (
            await session.execute(
                select(TaskMessage)
                .where(TaskMessage.task_id == "t1")
                .order_by(TaskMessage.created_at, TaskMessage.id)
            )
        ).scalars().all()
        assert [r.role for r in rows] == ["user", "assistant", "user"]
        assert rows[0].content == "没找到这个文件"
        assert rows[1].content.startswith("正在检查")
        assert rows[2].content == "你给我生成"
