from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from backend.core.config import get_settings
from backend.db.session import session_scope
from backend.models.memory import TaskMemory
from backend.models.task import Task
from backend.runtime.delivery import list_artifact_names
from backend.runtime.embeddings import cosine, embed_text


async def record_from_task(task_id: str, title: str, result_text: str) -> str:
    settings = get_settings()
    artifacts = await list_artifact_names(task_id)
    body = (result_text or "").strip()
    if len(body) > settings.memory_summary_max_chars:
        body = body[: settings.memory_summary_max_chars] + "…"
    summary_parts = []
    if body:
        summary_parts.append(body)
    if artifacts:
        summary_parts.append("产物：" + "、".join(artifacts[:20]))
    summary = "\n".join(summary_parts) or "(无摘要)"
    tags = _extract_tags(f"{title}\n{summary}")
    emb = embed_text(f"{title}\n{summary}")
    mem_id = str(uuid.uuid4())
    async with session_scope() as session:
        task = await session.get(Task, task_id)
        created_by = task.created_by if task is not None else None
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


async def search(
    query: str,
    *,
    limit: int | None = None,
    created_by: str | None = None,
    admin: bool = False,
) -> list[dict]:
    settings = get_settings()
    lim = limit if limit is not None else settings.memory_inject_limit
    lim = max(0, min(int(lim), 20))
    if lim == 0:
        return []
    q_emb = embed_text(query or "")
    tokens = [t for t in re.split(r"[\s,，。；;]+", (query or "").strip()) if len(t) >= 2][:8]
    async with session_scope() as session:
        stmt = select(TaskMemory).order_by(TaskMemory.created_at.desc()).limit(200)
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
            if score > 0.05 or not tokens:
                scored.append((score, row))
        scored.sort(key=lambda x: -x[0])
        chosen = [r for _, r in scored[:lim]] if scored else rows[:lim]
        return [
            {
                "id": r.id,
                "task_id": r.task_id,
                "title": r.title,
                "summary": r.summary[:2000],
                "created_at": r.created_at.isoformat() if r.created_at else "",
                "created_by": r.created_by,
                "score": next((s for s, x in scored if x.id == r.id), 0.0),
            }
            for r in chosen
        ]


def format_for_prompt(items: list[dict]) -> str:
    if not items:
        return ""
    lines = ["【相关历史任务记忆（向量检索）】"]
    for idx, item in enumerate(items, 1):
        score = item.get("score")
        prefix = f"{idx}. {item.get('title') or '(无标题)'}"
        if isinstance(score, (int, float)) and score:
            prefix += f" · sim={score:.3f}"
        lines.append(prefix)
        lines.append(str(item.get("summary") or "")[:1500])
    return "\n".join(lines)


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
