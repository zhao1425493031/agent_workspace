"""Durable conversation history; tool execution state stays in task checkpoints."""
from __future__ import annotations

import uuid
import json
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from backend.db.session import session_scope
from backend.models.hitl import TaskMessage
from backend.models.task import Task


def compose_initial_user_text(name: str, description: str | None) -> str:
    """Join task title + body without duplicating a title already present in description."""
    title = (name or "").strip()
    body = (description or "").strip()
    if not body:
        return title
    if body == title or body.startswith(title + "\n"):
        return body
    return title + "\n\n" + body


async def load_conversation(task_id: str, fallback: str) -> tuple[list[dict], str]:
    from backend.runtime.attachments import build_user_content, parse_attachments

    async with session_scope() as session:
        task = await session.get(Task, task_id)
        rows = (await session.execute(select(TaskMessage).where(TaskMessage.task_id == task_id)
                .order_by(TaskMessage.created_at, TaskMessage.id))).scalars().all()
        for row in rows:
            if row.role == "user":
                row.consumed = 1
        task_images: list[str] = []
        if task and getattr(task, "image_urls_json", None):
            try:
                raw_images = json.loads(task.image_urls_json or "[]")
                if isinstance(raw_images, list):
                    task_images = [u for u in raw_images if isinstance(u, str) and u.strip()][:5]
            except (TypeError, ValueError, json.JSONDecodeError):
                task_images = []

        history: list[dict] = []
        first_user_seen = False
        for r in rows:
            if r.role == "user":
                atts = parse_attachments(getattr(r, "attachments_json", None))
                extra = task_images if not first_user_seen else None
                first_user_seen = True
                # Avoid duplicating task-level images already stored on the message.
                if extra and any(a.get("kind") == "image" for a in atts):
                    extra = None
                history.append({
                    "role": "user",
                    "content": build_user_content(r.content, atts, extra_image_urls=extra),
                })
            else:
                history.append({"role": r.role, "content": r.content})
        # Existing pre-upgrade conversations have no initial chat message.
        initial = compose_initial_user_text(task.name, task.description) if task else ""
        if task and rows and rows[0].content != initial:
            history.insert(0, {
                "role": "user",
                "content": build_user_content(initial, [], extra_image_urls=task_images or None),
            })
            if task.result and not any(r.role == "assistant" for r in rows):
                history.insert(1, {"role": "assistant", "content": task.result})
        if task and task.checkpoint_json:
            try:
                checkpoint = json.loads(task.checkpoint_json)
            except (ValueError, TypeError):
                checkpoint = {}
            if checkpoint.get("phase") not in {None, "completed"}:
                evidence = [str(m.get("content", ""))[:2000] for m in checkpoint.get("messages", [])
                            if m.get("role") == "tool"]
                if evidence:
                    history.insert(max(1, len(history) - 1), {"role": "user", "content":
                        "【上次中断执行的工具结果摘录；仅作证据，不要自动重放任何操作】\n" + "\n".join(evidence[-6:])})
        return (history
                or [{"role": "user", "content": fallback}],
                task.execution_mode if task else "auto")


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


async def save_answer(task_id: str, text: str) -> None:
    """Persist assistant reply, keeping turn order even if the user followed up early.

    Follow-up user messages may arrive while this turn is still running. Their
    wall-clock ``created_at`` can then precede the answer. Anchor the answer
    immediately after the latest *consumed* user turn (and before any pending
    follow-ups) so chronological UI order stays correct.
    """
    async with session_scope() as session:
        last_user = (
            await session.execute(
                select(TaskMessage)
                .where(
                    TaskMessage.task_id == task_id,
                    TaskMessage.role == "user",
                    TaskMessage.consumed == 1,
                )
                .order_by(TaskMessage.created_at.desc(), TaskMessage.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        pending = (
            await session.execute(
                select(TaskMessage)
                .where(
                    TaskMessage.task_id == task_id,
                    TaskMessage.role == "user",
                    TaskMessage.consumed == 0,
                )
                .order_by(TaskMessage.created_at.asc(), TaskMessage.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

        now = datetime.now(timezone.utc)
        created = now
        anchor = _aware(last_user.created_at) if last_user else None
        if anchor is not None:
            created = max(created, anchor + timedelta(milliseconds=1))
        ceiling = _aware(pending.created_at) if pending else None
        if ceiling is not None:
            # Keep answer visually before any mid-turn follow-up.
            before = ceiling - timedelta(milliseconds=1)
            if anchor is not None and before <= anchor:
                before = anchor + timedelta(microseconds=1000)
            created = min(created, before)

        session.add(
            TaskMessage(
                id=str(uuid.uuid4()),
                task_id=task_id,
                role="assistant",
                content=text,
                attachments_json="[]",
                consumed=1,
                created_at=created,
            )
        )


def route_mode(text: str, requested: str) -> str:
    if requested in {"chat", "task"}:
        return requested
    from backend.core.config import get_settings

    if get_settings().intent_route_llm:
        classified = _llm_route_mode(text)
        if classified in {"chat", "task"}:
            return classified
    if text.strip().lower().startswith(("如何", "怎样", "怎么", "什么是", "解释", "how to ", "what is ", "explain ")):
        return "chat"
    # Only explicit production/action requests activate the execution workflow.
    actions = ("打包", "zip", "压缩包", "制作", "创建", "生成", "写一个", "写一份", "帮我写", "开发", "修复", "重构",
               "做一个", "做一版", "执行", "保存为", "导出", "调研", "build ", "create ",
               "implement ", "fix ", "write ", "research ")
    return "task" if any(k in text.lower() for k in actions) else "chat"


def _llm_route_mode(text: str) -> str | None:
    """Optional LLM classifier placeholder.

    Full model-backed routing needs catalog credentials in async path; when
    INTENT_ROUTE_LLM is on but credentials are unavailable, heuristics apply.
    """
    _ = text
    return None
