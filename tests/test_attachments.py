import base64
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from types import SimpleNamespace
from unittest.mock import AsyncMock

from backend.core.config import Settings
from backend.db.base import Base
from backend.db import session as db
from backend.models.hitl import TaskMessage
from backend.models.task import Task
from backend.runtime import attachments as att
from backend.runtime import loop_v3, agent_loop, events, memory
from backend.runtime.attachments import (
    build_user_content,
    prepare_messages_for_llm,
    resolve_image_url,
)
from backend.runtime.hitl import post_user_message


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    root = tmp_path / "sandbox" / "_uploads"
    root.mkdir(parents=True)
    settings = Settings(
        _env_file=None,
        workspace_sandbox_dir=tmp_path / "sandbox",
        db_sqlite_path=tmp_path / "t.db",
    )
    monkeypatch.setattr(att, "get_settings", lambda: settings)
    return root, settings


def test_resolve_upload_path_to_data_url(upload_dir):
    root, _ = upload_dir
    data = b"fake-png-bytes"
    path = root / "abc.png"
    path.write_bytes(data)
    url = resolve_image_url("/api/uploads/files/abc.png")
    assert url.startswith("data:image/png;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == data


def test_service_unit_file_is_accepted_as_text(tmp_path, monkeypatch):
    from backend.api import uploads as uploads_api
    from starlette.datastructures import UploadFile
    import io

    root = tmp_path / "sandbox" / "_uploads"
    root.mkdir(parents=True)
    monkeypatch.setattr(
        uploads_api,
        "uploads_root",
        lambda: root,
    )
    body = b"[Unit]\nDescription=Demo\n\n[Service]\nExecStart=/bin/true\n"
    upload = UploadFile(filename="demo.service", file=io.BytesIO(body))

    import asyncio

    result = asyncio.run(uploads_api.upload_attachments([upload]))
    assert result["count"] == 1
    item = result["attachments"][0]
    assert item["kind"] == "text"
    assert "ExecStart" in item["text"]


def test_build_user_content_multimodal_and_files():
    content = build_user_content(
        "看看这个",
        [
            {"kind": "image", "url": "/api/uploads/files/a.png"},
            {"kind": "text", "name": "notes.txt", "text": "hello file"},
        ],
    )
    assert isinstance(content, list)
    assert content[0]["type"] == "text"
    assert "hello file" in content[0]["text"]
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"] == "/api/uploads/files/a.png"


def test_prepare_messages_resolves_images(upload_dir):
    root, _ = upload_dir
    (root / "x.jpg").write_bytes(b"jpeg-bytes")
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "分析"},
            {"type": "image_url", "image_url": {"url": "/api/uploads/files/x.jpg"}},
        ],
    }]
    prepared = prepare_messages_for_llm(messages)
    url = prepared[0]["content"][1]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")


@pytest_asyncio.fixture
async def runtime(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db, "_session_factory", factory)
    settings = Settings(
        _env_file=None,
        db_sqlite_path=tmp_path / "test.db",
        workspace_sandbox_dir=tmp_path / "sandbox",
        executor_mode="llm",
        agent_max_steps=4,
    )
    (tmp_path / "sandbox" / "_uploads").mkdir(parents=True)
    monkeypatch.setattr(loop_v3, "get_settings", lambda: settings)
    monkeypatch.setattr(events, "get_settings", lambda: settings)
    monkeypatch.setattr(att, "get_settings", lambda: settings)
    monkeypatch.setattr(loop_v3, "ensure_sandbox", lambda: None)
    monkeypatch.setattr(memory, "search", AsyncMock(return_value=[]))
    agent = SimpleNamespace(name="Main Agent", system_prompt="", enabled=True, tool_allowlist="[]")
    model = SimpleNamespace(
        name="test",
        model_name="test",
        base_url="https://invalid.example",
        api_key_encrypted=None,
        temperature="0.2",
        max_tokens=2048,
        enabled=True,
    )
    monkeypatch.setattr(agent_loop, "_load_context", AsyncMock(return_value=(agent, model, [])))
    monkeypatch.setattr(
        agent_loop,
        "_tools_for_agent",
        lambda *_: (set(), [], {}),
    )
    async with factory() as session:
        session.add(
            Task(
                id="t",
                name="分析图片",
                description="",
                agent="Main Agent",
                status="running",
                execution_mode="chat",
                image_urls_json='["/api/uploads/files/shot.png"]',
            )
        )
        (tmp_path / "sandbox" / "_uploads" / "shot.png").write_bytes(b"img")
        session.add(
            TaskMessage(
                id="u",
                task_id="t",
                role="user",
                content="分析图片",
                attachments_json='[{"kind":"image","url":"/api/uploads/files/shot.png"}]',
                consumed=0,
            )
        )
        await session.commit()
    yield factory, settings, tmp_path
    await engine.dispose()


@pytest.mark.asyncio
async def test_turn_sends_multimodal_content_to_model(runtime, monkeypatch):
    seen = []

    async def complete(**kwargs):
        seen.extend(kwargs["messages"])
        return {"content": "图里是一只猫", "_finish_reason": "stop"}

    monkeypatch.setattr(loop_v3, "chat_completion_stream", complete)
    result = await loop_v3.run_turn("t", "Main Agent", "分析图片", "")
    assert result == "图里是一只猫"
    user = next(m for m in reversed(seen) if m.get("role") == "user")
    assert isinstance(user["content"], list)
    assert user["content"][0]["type"] == "text"
    assert user["content"][1]["type"] == "image_url"
    assert user["content"][1]["image_url"]["url"].startswith("data:")


@pytest.mark.asyncio
async def test_followup_message_keeps_images(runtime, monkeypatch):
    factory, _, tmp_path = runtime
    (tmp_path / "sandbox" / "_uploads" / "b.png").write_bytes(b"b")
    await post_user_message(
        "t",
        "再看这张",
        image_urls=["/api/uploads/files/b.png"],
    )
    async with factory() as session:
        rows = (
            await session.execute(
                select(TaskMessage).where(TaskMessage.task_id == "t").order_by(TaskMessage.created_at)
            )
        ).scalars().all()
        latest = rows[-1]
        assert "b.png" in (latest.attachments_json or "")
