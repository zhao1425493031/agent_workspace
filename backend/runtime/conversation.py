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
    """Heuristic chat/task routing (sync; used by tests and as LLM fallback)."""
    if requested in {"chat", "task"}:
        return requested
    blob = text.strip().lower()
    # Questions about how/what stay in chat even if they contain action nouns.
    if blob.startswith(("如何", "怎样", "怎么", "什么是", "解释", "why ", "how to ", "what is ", "explain ")):
        return "chat"
    if any(blob.startswith(p) for p in ("请问", "告诉我", "简单说", "一句话")) and not any(
        k in blob for k in ("写一个", "制作", "生成文件", "改仓库", "导出")
    ):
        return "chat"
    greetings = ("你好", "您好", "嗨", "hi", "hello", "谢谢", "感谢", "早上好", "晚安")
    if blob in greetings or (len(blob) <= 8 and any(g in blob for g in greetings)):
        return "chat"
    # Only explicit production/action requests activate the execution workflow.
    actions = (
        "打包", "zip", "压缩包", "制作", "创建", "生成", "写一个", "写一份", "帮我写", "开发", "修复", "重构",
        "做一个", "做一版", "执行", "保存为", "导出", "调研", "改代码", "改仓库", "审阅", "code review",
        "更新 readme", "写 readme", "对本仓库", "扫描仓库", "build ", "create ",
        "implement ", "fix ", "write ", "research ", "refactor ", "review ",
    )
    return "task" if any(k in blob for k in actions) else "chat"


async def route_mode_async(text: str, requested: str) -> str:
    """Prefer LLM classification when INTENT_ROUTE_LLM=true; else heuristics."""
    if requested in {"chat", "task"}:
        return requested
    from backend.core.config import get_settings

    if get_settings().intent_route_llm:
        classified = await _llm_route_mode(text)
        if classified in {"chat", "task"}:
            return classified
    return route_mode(text, "auto")


async def _llm_route_mode(text: str) -> str | None:
    """Classify chat vs task via default catalog model."""
    blob = (text or "").strip()
    if not blob:
        return None
    try:
        from sqlalchemy import select

        from backend.core.crypto import decrypt_secret
        from backend.db.session import session_scope
        from backend.models.agent import ModelConfig
    except Exception:  # noqa: BLE001
        return None

    try:
        async with session_scope() as session:
            row = (
                await session.execute(
                    select(ModelConfig)
                    .where(ModelConfig.enabled.is_(True))
                    .order_by(ModelConfig.is_default.desc(), ModelConfig.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            api_key = ""
            if row.api_key_encrypted:
                try:
                    api_key = decrypt_secret(row.api_key_encrypted)
                except Exception:  # noqa: BLE001
                    api_key = ""
            base_url = row.base_url
            model_name = row.model_name
    except Exception:  # noqa: BLE001
        return None

    return await _classify_intent_http(
        base_url=base_url, api_key=api_key, model=model_name, text=blob
    )


async def _classify_intent_http(
    *, base_url: str, api_key: str, model: str, text: str
) -> str | None:
    import httpx

    from backend.core.config import get_settings

    root = (base_url or "").rstrip("/")
    if not root or not model:
        return None
    settings = get_settings()
    system = (
        "You classify user messages for an agent workbench. "
        "Reply with exactly one token: chat or task.\n"
        "chat = Q&A, explanation, how-to without producing files or running tools.\n"
        "task = create/fix/build/deploy/research that needs tools or deliverables."
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": text[:4000]},
        ],
        "max_tokens": 8,
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        async with httpx.AsyncClient(
            timeout=min(20.0, float(settings.llm_timeout_sec))
        ) as client:
            resp = await client.post(
                f"{root}/chat/completions", headers=headers, json=payload
            )
            if resp.status_code >= 400:
                return None
            data = resp.json()
            content = (
                ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            )
    except Exception:  # noqa: BLE001
        return None
    token = str(content).strip().lower().split()
    if not token:
        return None
    word = token[0].strip(".,:;!\"'`")
    if word in {"chat", "task"}:
        return word
    if "task" in word:
        return "task"
    if "chat" in word:
        return "chat"
    return None
