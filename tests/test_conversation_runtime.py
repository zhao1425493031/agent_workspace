import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.db.base import Base
from backend.db import session as db
from backend.models.task import Task
from backend.models.hitl import TaskMessage
from backend.models.runtime import TaskEvent
from backend.core.config import Settings
from backend.runtime import loop_v3, agent_loop, artifacts, memory, events
from backend.runtime.conversation import compose_initial_user_text, route_mode
from backend.runtime.context import maybe_compress_messages
from backend.runtime.hitl import post_user_message
from backend.services.eval_service import check_result


def test_compose_initial_user_text_avoids_title_duplication():
    title = "WEB开发，做一个IT相关行业的主页"
    body = "请产出可预览的 HTML 首页"
    assert compose_initial_user_text(title, body) == f"{title}\n\n{body}"
    assert compose_initial_user_text(title, f"{title}\n{body}") == f"{title}\n{body}"
    assert compose_initial_user_text(title, title) == title
    assert compose_initial_user_text(title, "") == title


@pytest_asyncio.fixture
async def runtime(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db, "_session_factory", factory)
    settings = Settings(_env_file=None, db_sqlite_path=tmp_path / "test.db",
        workspace_sandbox_dir=tmp_path / "sandbox", executor_mode="llm", agent_max_steps=4)
    monkeypatch.setattr(loop_v3, "get_settings", lambda: settings)
    monkeypatch.setattr(events, "get_settings", lambda: settings)
    monkeypatch.setattr(artifacts, "DATA_DIR", tmp_path)
    monkeypatch.setattr(loop_v3, "ensure_sandbox", lambda: None)
    monkeypatch.setattr(memory, "search", AsyncMock(return_value=[]))
    agent = SimpleNamespace(name="Main Agent", system_prompt="", enabled=True, tool_allowlist="[]")
    model = SimpleNamespace(name="test", model_name="test", base_url="https://invalid.example",
                            api_key_encrypted=None, temperature="0.2", max_tokens=2048, enabled=True)
    monkeypatch.setattr(agent_loop, "_load_context", AsyncMock(return_value=(agent, model, [])))
    monkeypatch.setattr(agent_loop, "_tools_for_agent", lambda *_: (
        {"echo", "web_search", "handoff_to_agent"}, [{"type":"function","function":{"name":"echo"}}], {}))
    async with factory() as session:
        session.add(Task(id="t", name="你好", description="", agent="Main Agent", status="running", execution_mode="chat"))
        await session.flush()
        session.add(TaskMessage(id="u", task_id="t", role="user", content="你好", consumed=0))
        await session.commit()
    yield factory, settings
    await engine.dispose()


@pytest.mark.asyncio
async def test_short_answer_finishes_once_and_is_persisted(runtime, monkeypatch):
    complete = AsyncMock(return_value={"role":"assistant", "content":"你好！", "_finish_reason":"stop"})
    monkeypatch.setattr(loop_v3, "chat_completion_stream", complete)
    monkeypatch.setattr(loop_v3, "execute_tool", AsyncMock(side_effect=AssertionError("no tools")))
    result = await loop_v3.run_turn("t", "Main Agent", "你好", "")
    assert result == "你好！" and complete.await_count == 1
    factory, _ = runtime
    async with factory() as session:
        rows = (await session.execute(select(TaskMessage).where(TaskMessage.task_id == "t"))).scalars().all()
        assert [(m.role, m.content) for m in rows] == [("user", "你好"), ("assistant", "你好！")]
        assert all(m.consumed for m in rows)


@pytest.mark.asyncio
async def test_completed_conversation_continues_with_history(runtime, monkeypatch):
    factory, _ = runtime
    async with factory() as session:
        task = await session.get(Task, "t")
        task.status = "completed"
        session.add(TaskMessage(id="a", task_id="t", role="assistant", content="你叫小林。", consumed=1))
        await session.commit()
    await post_user_message("t", "更正，我叫小周。")
    seen = []
    async def complete(**kwargs):
        seen.extend(kwargs["messages"])
        return {"content":"小周"}
    monkeypatch.setattr(loop_v3, "chat_completion_stream", complete)
    assert await loop_v3.run_turn("t", "Main Agent", "你好", "") == "小周"
    assert any(m.get("content") == "你叫小林。" for m in seen)
    assert seen[-1]["content"] == "更正，我叫小周。"
    async with factory() as session:
        assert (await session.get(Task, "t")).status == "pending"


@pytest.mark.asyncio
async def test_output_length_continues_instead_of_failing(runtime, monkeypatch):
    """finish_reason=length should nudge and continue, not hard-fail the turn."""
    seen_batches: list[list] = []

    async def complete(**kwargs):
        msgs = list(kwargs.get("messages") or [])
        seen_batches.append(msgs)
        if len(seen_batches) == 1:
            return {
                "role": "assistant",
                "content": "<html>partial…",
                "_finish_reason": "length",
            }
        return {"role": "assistant", "content": "已分段写完首页骨架。", "_finish_reason": "stop"}

    monkeypatch.setattr(loop_v3, "chat_completion_stream", complete)
    monkeypatch.setattr(loop_v3, "execute_tool", AsyncMock(side_effect=AssertionError("no tools")))
    result = await loop_v3.run_turn("t", "Main Agent", "你好", "")
    assert "骨架" in result or "写完" in result
    assert len(seen_batches) == 2
    assert any("触达模型上限" in str(m.get("content") or "") for m in seen_batches[1])


@pytest.mark.asyncio
async def test_repeated_tools_stop_and_force_final(runtime, monkeypatch):
    calls = 0
    async def complete(**kwargs):
        nonlocal calls
        calls += 1
        if kwargs.get("tool_choice") == "none":
            return {"content":"检索未取得进展，已停止。"}
        return {"tool_calls":[{"id":str(calls), "type":"function",
                "function":{"name":"web_search", "arguments":'{"query":"same"}'}}]}
    execute = AsyncMock(return_value=(True, "same result"))
    monkeypatch.setattr(loop_v3, "chat_completion_stream", complete)
    monkeypatch.setattr(loop_v3, "execute_tool", execute)
    answer = await loop_v3.run_turn("t", "Main Agent", "你好", "")
    assert "停止" in answer
    assert calls == 4 and execute.await_count == 2


@pytest.mark.asyncio
async def test_handoff_keeps_evidence_and_requirements(runtime, monkeypatch):
    first = {"tool_calls":[{"id":"x", "type":"function", "function":{
        "name":"handoff_to_agent", "arguments":'{"agent_name":"Writer","brief":"保留原始约束"}'}}]}
    complete = AsyncMock(side_effect=[first, {"content":"完成"}])
    monkeypatch.setattr(loop_v3, "chat_completion_stream", complete)
    assert await loop_v3.run_turn("t", "Main Agent", "你好", "") == "完成"
    history = complete.call_args.kwargs["messages"]
    assert any(m.get("content") == "你好" for m in history)
    assert any(m.get("tool_call_id") == "x" for m in history)


@pytest.mark.asyncio
async def test_missing_html_fails_acceptance_after_one_retry(runtime, monkeypatch):
    factory, _ = runtime
    async with factory() as session:
        task = await session.get(Task, "t")
        task.execution_mode = "task"
        user = await session.get(TaskMessage, "u")
        user.content = "制作一个网页"
        await session.commit()
    complete = AsyncMock(return_value={"content":"已经完成网页。"})
    monkeypatch.setattr(loop_v3, "chat_completion_stream", complete)
    with pytest.raises(Exception, match="交付验收失败|未通过交付验收|missing_file"):
        await loop_v3.run_turn("t", "Main Agent", "制作一个网页", "")
    assert complete.await_count == 2


@pytest.mark.asyncio
async def test_cancellation_aborts_inflight_model(runtime, monkeypatch):
    from backend.workers import runner
    factory, settings = runtime
    started, stopped = asyncio.Event(), asyncio.Event()
    async def hanging(*_):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()
    monkeypatch.setattr(runner, "execute_task", hanging)
    worker = runner.TaskWorker(settings)
    run = asyncio.create_task(worker._execute("t", "Main Agent", "你好", "", 1, 3))
    await started.wait()
    async with factory() as session:
        task = await session.get(Task, "t")
        task.status = "cancelling"
        await session.commit()
    await asyncio.wait_for(run, 2)
    assert stopped.is_set()
    async with factory() as session:
        assert (await session.get(Task, "t")).status == "cancelled"


@pytest.mark.asyncio
async def test_timeout_is_terminal_without_requeue(runtime, monkeypatch):
    from backend.workers import runner
    factory, settings = runtime
    settings.task_timeout_sec = 0
    async def hanging(*_):
        await asyncio.Event().wait()
    execute = AsyncMock(side_effect=hanging)
    monkeypatch.setattr(runner, "execute_task", execute)
    await runner.TaskWorker(settings)._execute("t", "Main Agent", "你好", "", 1, 3)
    async with factory() as session:
        assert (await session.get(Task, "t")).status == "timed_out"
    assert execute.await_count == 1


@pytest.mark.asyncio
async def test_child_does_not_publish_parent_answer(runtime, monkeypatch):
    monkeypatch.setattr(loop_v3, "chat_completion_stream", AsyncMock(return_value={"content":"子任务结果"}))
    await loop_v3.run_turn("t", "Main Agent", "子任务", "", child=True)
    factory, _ = runtime
    async with factory() as session:
        rows = (await session.execute(select(TaskMessage).where(TaskMessage.role == "assistant"))).scalars().all()
        finals = (await session.execute(select(TaskEvent).where(TaskEvent.event_type == "final"))).scalars().all()
        assert not rows and not finals


def test_auto_routing_and_real_acceptance_checks():
    assert route_mode("你好", "auto") == "chat"
    assert route_mode("什么是 Python？", "auto") == "chat"
    assert route_mode("制作一个网页", "auto") == "task"
    assert route_mode("制作一个网页", "chat") == "chat"
    assert route_mode("如何制作一个网页？", "auto") == "chat"
    assert check_result({"no_tools":True}, "回答", [], ["web_search"], .1)
    assert check_result({"contains":["青鸟"]}, "空泛回答", ["answer.md"], [], .1)


def test_compression_keeps_tool_pairs_and_latest_user():
    messages = [{"role":"system", "content":"sys"}, {"role":"user", "content":"原始要求：预算三万"}]
    for i in range(30):
        messages.extend([{"role":"assistant", "content":None, "tool_calls":[{"id":str(i)}]},
            {"role":"tool", "tool_call_id":str(i), "content":"evidence https://example.org"}])
    messages.append({"role":"user", "content":"最新更正：预算两万"})
    compacted = maybe_compress_messages(messages)
    known = set()
    for m in compacted:
        if m.get("tool_calls"):
            known.update(c["id"] for c in m["tool_calls"])
        if m["role"] == "tool":
            assert m["tool_call_id"] in known
    assert compacted[1]["content"] == "原始要求：预算三万"
    assert compacted[-1]["content"] == "最新更正：预算两万"


@pytest.mark.asyncio
async def test_user_message_at_completion_is_queued_not_lost(runtime, monkeypatch):
    from backend.workers import runner
    factory, settings = runtime
    async with factory() as session:
        (await session.get(TaskMessage, "u")).consumed = 1
        await session.commit()
    async def finishing(*_):
        await post_user_message("t", "补充：请比较方案 B")
        return "第一轮回答"
    monkeypatch.setattr(runner, "execute_task", finishing)
    await runner.TaskWorker(settings)._execute("t", "Main Agent", "你好", "", 1, 3)
    async with factory() as session:
        task = await session.get(Task, "t")
        assert task.status == "pending" and task.result == ""
        pending = (await session.execute(select(TaskMessage).where(TaskMessage.consumed == 0))).scalars().all()
        assert len(pending) == 1 and "方案 B" in pending[0].content


@pytest.mark.asyncio
async def test_human_reply_commits_before_event_write(runtime):
    from backend.runtime.hitl import ask_user
    factory, _ = runtime
    async with factory() as session:
        (await session.get(TaskMessage, "u")).consumed = 1
        await session.commit()
    asking = asyncio.create_task(ask_user("t", {"question":"请选择语言"}))
    await asyncio.sleep(.05)
    await post_user_message("t", "中文")
    ok, text = await asyncio.wait_for(asking, 3)
    assert ok and "中文" in text


@pytest.mark.asyncio
async def test_hitl_ignores_followup_kind(runtime):
    from backend.runtime.hitl import ask_user, consume_pending_messages
    factory, _ = runtime
    async with factory() as session:
        (await session.get(TaskMessage, "u")).consumed = 1
        await session.commit()
    asking = asyncio.create_task(ask_user("t", {"question": "选一个"}))
    await asyncio.sleep(0.05)
    await post_user_message("t", "这是追问不是 HITL", reply_kind="followup")
    await asyncio.sleep(0.2)
    assert not asking.done()
    pending = await consume_pending_messages("t")
    assert pending and "追问" in str(pending[0])
    await post_user_message("t", "选 A", reply_kind="hitl")
    ok, text = await asyncio.wait_for(asking, 3)
    assert ok and "选 A" in text


@pytest.mark.asyncio
async def test_sse_reconnect_resumes_after_cursor(runtime):
    from backend.api.tasks import stream_events
    factory, _ = runtime
    async with factory() as session:
        (await session.get(Task, "t")).status = "completed"
        for seq in range(1, 4):
            session.add(TaskEvent(task_id="t", seq=seq, event_type="status", title=f"event{seq}", content="", payload_json="{}"))
        await session.commit()
    request = SimpleNamespace(
        headers={"last-event-id": "2"},
        is_disconnected=AsyncMock(return_value=False),
        state=SimpleNamespace(api_role="admin", api_actor="admin", auth_type="session", user_id="admin"),
    )
    response = await stream_events("t", request)
    body = "".join([chunk async for chunk in response.body_iterator])
    assert "id: 3\n" in body and "id: 1\n" not in body and "id: 2\n" not in body
    assert "event: done" in body


@pytest.mark.asyncio
async def test_existing_sqlite_schema_upgrade(runtime):
    from sqlalchemy import text
    from backend.db.schema_upgrade import ensure_schema
    factory, settings = runtime
    engine = factory.kw["bind"]
    async with engine.begin() as conn:
        await conn.execute(text("ALTER TABLE tasks DROP COLUMN execution_mode"))
    await ensure_schema(engine, settings)
    async with factory() as session:
        assert (await session.get(Task, "t")).execution_mode == "auto"


def test_file_acceptance_checks_real_syntax():
    from backend.runtime.acceptance import validate_content
    assert validate_content("page.html", "<html>unfinished")
    assert validate_content("main.py", "def broken(")
    assert validate_content("data.json", "{broken}")
    assert validate_content("page.html", "<html><body>Hello</body></html>") is None
    assert validate_content("main.py", "print('hello')") is None


def test_disabled_tools_do_not_become_all_tools():
    agent = SimpleNamespace(tool_allowlist='["write_file"]')
    allowed, _, _ = agent_loop._tools_for_agent(agent, [])
    assert not allowed


@pytest.mark.asyncio
async def test_orphaned_execution_is_failed_without_replay(runtime):
    from datetime import datetime, timedelta, timezone
    from backend.repositories.task_repo import TaskRepository
    factory, _ = runtime
    async with factory() as session:
        task = await session.get(Task, "t")
        task.updated_at = datetime.now(timezone.utc) - timedelta(days=1)
        task.lease_expires_at = None
        await session.commit()
    async with factory() as session:
        assert await TaskRepository(session).claim_next("new-worker", 60) is None
        await session.commit()
        assert (await session.get(Task, "t")).status == "failed"


@pytest.mark.asyncio
async def test_parallel_files_have_separate_namespaces(runtime, monkeypatch):
    from backend.runtime.tools import registry
    from backend.models.runtime import Artifact
    from backend.runtime.workspace_scope import workspace_scope
    factory, settings = runtime
    monkeypatch.setattr(registry, "get_settings", lambda: settings)
    html = "```html\n<html><body>Hello</body></html>\n```"
    monkeypatch.setattr(loop_v3, "chat_completion_stream", AsyncMock(return_value={"content":html}))
    await agent_loop.run_llm_agent("t", "Main Agent", "制作网页 A", "", child=True)
    await agent_loop.run_llm_agent("t", "Main Agent", "制作网页 B", "", child=True)
    async with factory() as session:
        names = (await session.execute(select(Artifact.name))).scalars().all()
        assert len(names) == len(set(names)) == 2
        assert all(n.startswith("subtasks/") and n.endswith("pages/index.html") for n in names)
    assert workspace_scope.get() == ""


@pytest.mark.asyncio
async def test_legacy_result_survives_first_followup(runtime, monkeypatch):
    factory, _ = runtime
    async with factory() as session:
        await session.delete(await session.get(TaskMessage, "u"))
        task = await session.get(Task, "t")
        task.status = "completed"
        task.result = "旧会话已确认预算两万元。"
        await session.commit()
    await post_user_message("t", "刚才确认的预算是多少？")
    complete = AsyncMock(return_value={"content":"两万元"})
    monkeypatch.setattr(loop_v3, "chat_completion_stream", complete)
    await loop_v3.run_turn("t", "Main Agent", "你好", "")
    history = complete.call_args.kwargs["messages"]
    assert any(m.get("role") == "assistant" and "旧会话已确认" in m.get("content", "") for m in history)


@pytest.mark.asyncio
async def test_zip_contains_real_files_and_preserves_directories(runtime):
    from io import BytesIO
    from zipfile import ZipFile
    from backend.runtime.archive import build_archive, create_archive
    await artifacts.save_artifact("t", "pages/form.html", "<html><body>表单</body></html>")
    await artifacts.save_artifact("t", "styles/form.css", "body { color: red; }")
    ok, result = await create_archive("t", {})
    assert ok and json.loads(result)["download_ready"]
    content, names = await build_archive("t")
    with ZipFile(BytesIO(content)) as bundle:
        assert bundle.namelist() == ["pages/form.html", "styles/form.css"]
        assert "表单" in bundle.read("pages/form.html").decode()
        assert bundle.testzip() is None
    assert not any(n.endswith(".zip") for n in names)


@pytest.mark.asyncio
async def test_zip_missing_files_is_an_error_not_partial_success(runtime):
    from fastapi import HTTPException
    from backend.runtime.archive import build_archive
    await artifacts.save_artifact("t", "pages/form.html", "hello")
    factory, _ = runtime
    from backend.models.runtime import Artifact
    async with factory() as session:
        row = (await session.execute(select(Artifact))).scalar_one()
        (artifacts.DATA_DIR / row.relative_path).unlink()
    with pytest.raises(HTTPException, match="409"):
        await build_archive("t")


@pytest.mark.asyncio
async def test_zip_download_response_is_attachment(runtime):
    from backend.api.tasks import download_archive
    await artifacts.save_artifact("t", "note.txt", "ready")
    request = SimpleNamespace(state=SimpleNamespace(api_role="admin", api_actor="admin", auth_type="session", user_id="admin"))
    factory, _ = runtime
    async with factory() as session:
        response = await download_archive("t", request, session)
    body = b"".join([chunk async for chunk in response.body_iterator])
    assert body.startswith(b"PK")
    assert response.headers["content-type"] == "application/zip"
    assert 'attachment;' in response.headers["content-disposition"]
    assert int(response.headers["content-length"]) == len(body)
