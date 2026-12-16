from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.db.session import session_scope
from backend.models.memory import TaskMemory
from backend.models.task import Task
from backend.runtime.delivery import list_artifact_names
from backend.runtime.embeddings import (
    cosine,
    embed_text,
    embed_text_detailed,
    get_embedding_runtime_state,
    probe_embedding,
)


async def record_from_task(task_id: str, title: str, result_text: str) -> str | None:
    """Auto-record durable memory. Returns mem id or None when gated/skipped."""
    settings = get_settings()
    async with session_scope() as session:
        task = await session.get(Task, task_id)
        if task is None:
            return None
        if task.status != "completed":
            return None
        created_by = task.created_by
        mode = task.execution_mode or "auto"

    if settings.memory_auto_task_only and mode == "chat":
        return None

    artifacts = await list_artifact_names(task_id)
    body = (result_text or "").strip()
    if len(body) > settings.memory_summary_max_chars:
        body = body[: settings.memory_summary_max_chars] + "…"
    summary_parts = []
    if body:
        summary_parts.append(body)
    if artifacts:
        summary_parts.append("产物：" + "、".join(artifacts[:20]))
    summary = "\n".join(summary_parts) or ""
    if len(summary.strip()) < int(settings.memory_auto_min_chars):
        return None
    if mode == "auto" and not artifacts and len(summary) < max(120, int(settings.memory_auto_min_chars) * 2):
        # Short auto chats without files are usually not worth remembering.
        if not any(k in f"{title}\n{summary}".lower() for k in ("记住", "偏好", "我的名字", "代号", "预算")):
            return None

    tags = _extract_tags(f"{title}\n{summary}")
    emb = _embed_for_write(f"{title}\n{summary}")
    # Near-duplicate skip against recent memories (looser than prompt inject threshold).
    recent = await search(
        f"{title}\n{summary}",
        limit=5,
        created_by=created_by,
        admin=False,
        min_score=0.05,
        require_score=False,
    )
    threshold = float(settings.memory_auto_dedupe_threshold)
    for hit in recent:
        if float(hit.get("score") or 0) >= threshold:
            return None
        if (hit.get("title") or "") == (title or "")[:200] and (hit.get("summary") or "")[:200] == summary[:200]:
            return None

    mem_id = str(uuid.uuid4())
    async with session_scope() as session:
        session.add(
            TaskMemory(
                id=mem_id,
                task_id=task_id,
                title=(title or "")[:200],
                summary=summary,
                tags_json=json.dumps(tags, ensure_ascii=False),
                embedding_json=json.dumps(emb),
                created_by=created_by,
                created_at=datetime.now(timezone.utc),
            )
        )
    return mem_id


def _embed_for_write(text: str) -> list[float]:
    settings = get_settings()
    if settings.embedding_strict_write:
        return embed_text_detailed(text, allow_fallback=False).embedding
    return embed_text(text)


def should_inject_memory(query: str, *, mode: str = "task") -> bool:
    """Skip inject for short acknowledgements / continuations with no retrieval value."""
    blob = (query or "").strip()
    if not blob:
        return False
    if len(blob) < 8:
        return False
    low = blob.lower()
    skip = {
        "继续",
        "继续改",
        "继续写",
        "好的",
        "好",
        "嗯",
        "ok",
        "okay",
        "yes",
        "重试",
        "再试一次",
        "再来",
        "谢谢",
        "收到",
    }
    if low in skip or blob in skip:
        return False
    # Pure punctuation / very short follow-ups
    if len(re.sub(r"[\s\W_]+", "", blob, flags=re.UNICODE)) < 4:
        return False
    if mode == "chat" and len(blob) < 12:
        return False
    return True


async def search(
    query: str,
    *,
    limit: int | None = None,
    created_by: str | None = None,
    admin: bool = False,
    min_score: float | None = None,
    require_score: bool = True,
) -> list[dict]:
    settings = get_settings()
    lim = limit if limit is not None else settings.memory_inject_limit
    lim = max(0, min(int(lim), 20))
    if lim == 0:
        return []
    threshold = (
        float(settings.memory_inject_min_score)
        if min_score is None
        else float(min_score)
    )
    scan = max(50, min(int(settings.memory_search_scan_limit), 5000))
    q_emb = embed_text(query or "")
    tokens = [t for t in re.split(r"[\s,，。；;]+", (query or "").strip()) if len(t) >= 2][:8]
    async with session_scope() as session:
        stmt = select(TaskMemory).order_by(TaskMemory.created_at.desc()).limit(scan)
        if not admin:
            if created_by:
                stmt = stmt.where(TaskMemory.created_by == created_by)
            else:
                stmt = stmt.where(TaskMemory.id == "__none__")
        rows = list((await session.execute(stmt)).scalars().all())
        scored: list[tuple[float, TaskMemory]] = []
        for row in rows:
            try:
                emb = json.loads(row.embedding_json or "[]")
            except json.JSONDecodeError:
                emb = []
            if not isinstance(emb, list) or not emb:
                emb = embed_text(f"{row.title}\n{row.summary}")
            sim = cosine(q_emb, [float(x) for x in emb])
            blob = f"{row.title}\n{row.summary}\n{row.tags_json}".lower()
            lex = sum(1 for t in tokens if t.lower() in blob) * 0.05
            score = sim + lex
            if score >= threshold:
                scored.append((score, row))
            elif not require_score and (score > 0.05 or not tokens):
                scored.append((score, row))
        scored.sort(key=lambda x: -x[0])
        if require_score:
            chosen_pairs = scored[:lim]
        else:
            chosen_pairs = scored[:lim] if scored else [(0.0, r) for r in rows[:lim]]
        return [
            {
                "id": r.id,
                "task_id": r.task_id,
                "title": r.title,
                "summary": r.summary[:2000],
                "tags": _safe_tags(r.tags_json),
                "created_at": r.created_at.isoformat() if r.created_at else "",
                "created_by": r.created_by,
                "score": float(s),
            }
            for s, r in chosen_pairs
        ]


async def reindex_memories(
    session: AsyncSession,
    *,
    created_by: str | None,
    admin: bool,
    memory_ids: list[str] | None = None,
    strict: bool = True,
) -> dict:
    """Recompute embeddings after switching EMBEDDING_PROVIDER / model."""
    stmt = select(TaskMemory).order_by(TaskMemory.created_at.desc())
    if memory_ids:
        stmt = stmt.where(TaskMemory.id.in_(memory_ids))
    elif not admin:
        if created_by:
            stmt = stmt.where(TaskMemory.created_by == created_by)
        else:
            return {"ok": False, "updated": 0, "failed": 0, "errors": ["无归属身份"]}
    rows = list((await session.execute(stmt)).scalars().all())
    updated = 0
    failed = 0
    errors: list[str] = []
    provider_used = ""
    for row in rows:
        text = f"{row.title}\n{row.summary}"
        try:
            result = embed_text_detailed(text, allow_fallback=not strict)
            row.embedding_json = json.dumps(result.embedding)
            provider_used = result.provider_used
            updated += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            if len(errors) < 8:
                errors.append(f"{row.id[:8]}…: {exc}")
    await session.commit()
    return {
        "ok": failed == 0,
        "updated": updated,
        "failed": failed,
        "total": len(rows),
        "provider_used": provider_used,
        "errors": errors,
    }


async def memory_status(
    session: AsyncSession,
    *,
    created_by: str | None,
    admin: bool,
) -> dict:
    settings = get_settings()
    count_stmt = select(func.count()).select_from(TaskMemory)
    if not admin:
        if created_by:
            count_stmt = count_stmt.where(TaskMemory.created_by == created_by)
        else:
            count_stmt = count_stmt.where(TaskMemory.id == "__none__")
    total = int(await session.scalar(count_stmt) or 0)
    probe = probe_embedding()
    runtime = get_embedding_runtime_state()
    return {
        "total": total,
        "memory_inject_limit": settings.memory_inject_limit,
        "memory_summary_max_chars": settings.memory_summary_max_chars,
        "memory_search_scan_limit": settings.memory_search_scan_limit,
        "embedding": {**probe, **runtime},
        "pgvector": {
            "enabled": False,
            "note": "个人自用量级使用进程内 cosine 即可，无需 pgvector。",
        },
    }


def format_for_prompt(items: list[dict]) -> str:
    if not items:
        return ""
    lines = ["【相关历史任务记忆（向量检索）】"]
    for idx, item in enumerate(items, 1):
        score = item.get("score")
        prefix = f"{idx}. {item.get('title') or '(无标题)'}"
        if isinstance(score, (int, float)) and score:
            prefix += f" · sim={score:.3f}"
        tags = item.get("tags") or []
        if tags:
            prefix += f" · tags={','.join(str(t) for t in tags[:6])}"
        lines.append(prefix)
        lines.append(str(item.get("summary") or "")[:1500])
    return "\n".join(lines)


def _safe_tags(raw: str | None) -> list[str]:
    try:
        tags = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    return [str(t) for t in tags] if isinstance(tags, list) else []


def _extract_tags(text: str) -> list[str]:
    words = re.findall(r"[\w\u4e00-\u9fff-]{2,20}", text or "")
    uniq: list[str] = []
    for w in words:
        low = w.lower()
        if low not in {x.lower() for x in uniq}:
            uniq.append(w)
        if len(uniq) >= 12:
            break
    return uniq
