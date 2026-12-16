from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token, require_roles
from backend.models.memory import TaskMemory
from backend.runtime.embeddings import embed_text_detailed
from backend.runtime.memory import memory_status, reindex_memories
from backend.runtime.memory import search as memory_search
from backend.services.access import actor_from_request, assert_can_access_owned, ownership_key

router = APIRouter(tags=["memory"], dependencies=[Depends(require_api_token)])


class MemoryCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=8000)
    task_id: str | None = None
    tags: list[str] = Field(default_factory=list)


class MemoryUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    summary: str | None = Field(default=None, min_length=1, max_length=8000)
    tags: list[str] | None = None


class MemoryReindexRequest(BaseModel):
    memory_ids: list[str] | None = None
    strict: bool = True


def _embed_payload(title: str, summary: str) -> list[float]:
    from backend.core.config import get_settings

    allow_fallback = not get_settings().embedding_strict_write
    return embed_text_detailed(
        f"{title}\n{summary}", allow_fallback=allow_fallback
    ).embedding


def _row_dict(r: TaskMemory, *, score: float | None = None) -> dict:
    try:
        tags = json.loads(r.tags_json or "[]")
    except json.JSONDecodeError:
        tags = []
    return {
        "id": r.id,
        "task_id": r.task_id,
        "title": r.title,
        "summary": r.summary[:2000],
        "tags": tags if isinstance(tags, list) else [],
        "created_by": r.created_by,
        "created_at": r.created_at.isoformat() if r.created_at else "",
        "score": score,
    }


@router.get("/api/memory/status")
async def get_memory_status(
    request: Request, session: AsyncSession = Depends(get_db)
):
    actor = actor_from_request(request)
    return await memory_status(
        session, created_by=ownership_key(actor), admin=actor.is_admin
    )


@router.get("/api/memory")
async def list_memory(
    request: Request,
    q: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
):
    actor = actor_from_request(request)
    owner = ownership_key(actor)
    if q.strip():
        return await memory_search(
            q.strip(),
            limit=min(limit, 50),
            created_by=owner,
            admin=actor.is_admin,
            min_score=0.05,
            require_score=False,
        )
    stmt = select(TaskMemory).order_by(TaskMemory.created_at.desc()).limit(limit)
    if not actor.is_admin:
        if owner:
            stmt = stmt.where(TaskMemory.created_by == owner)
        else:
            stmt = stmt.where(TaskMemory.id == "__none__")
    rows = (await session.execute(stmt)).scalars().all()
    return [_row_dict(r) for r in rows]


@router.post("/api/memory", status_code=201)
async def create_memory(
    payload: MemoryCreate, request: Request, session: AsyncSession = Depends(get_db)
):
    actor = actor_from_request(request)
    owner = ownership_key(actor)
    mem_id = str(uuid.uuid4())
    task_id = (payload.task_id or "").strip()
    if not task_id:
        from backend.models.task import Task
        from backend.repositories.task_repo import TaskRepository

        task_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        await TaskRepository(session).create(
            Task(
                id=task_id,
                name=f"[memory] {payload.title}"[:120],
                description="手工知识库条目占位任务",
                agent="Orchestrator",
                status="completed",
                result="",
                error_message="",
                attempt=0,
                max_attempts=1,
                image_urls_json="[]",
                checkpoint_json="{}",
                created_by=owner,
                created_at=now,
                updated_at=now,
                finished_at=now,
            )
        )
    title = payload.title.strip()[:200]
    summary = payload.summary.strip()
    try:
        emb = _embed_payload(title, summary)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"embedding 失败: {exc}") from exc
    row = TaskMemory(
        id=mem_id,
        task_id=task_id,
        title=title,
        summary=summary,
        tags_json=json.dumps(payload.tags or [], ensure_ascii=False),
        embedding_json=json.dumps(emb),
        created_by=owner,
        created_at=datetime.now(timezone.utc),
    )
    session.add(row)
    await session.commit()
    return {"id": mem_id, "task_id": task_id, "ok": True}


@router.patch("/api/memory/{memory_id}")
async def update_memory(
    memory_id: str,
    payload: MemoryUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    row = await session.get(TaskMemory, memory_id)
    if row is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    assert_can_access_owned(created_by=row.created_by, actor=actor_from_request(request))
    if payload.title is not None:
        row.title = payload.title.strip()[:200]
    if payload.summary is not None:
        row.summary = payload.summary.strip()
    if payload.tags is not None:
        row.tags_json = json.dumps(payload.tags, ensure_ascii=False)
    try:
        emb = _embed_payload(row.title, row.summary)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"embedding 失败: {exc}") from exc
    row.embedding_json = json.dumps(emb)
    await session.commit()
    return _row_dict(row)


@router.post(
    "/api/memory/reindex",
    dependencies=[Depends(require_roles("admin", "operator"))],
)
async def reindex_memory(
    payload: MemoryReindexRequest,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    actor = actor_from_request(request)
    result = await reindex_memories(
        session,
        created_by=ownership_key(actor),
        admin=actor.is_admin,
        memory_ids=payload.memory_ids,
        strict=payload.strict,
    )
    if result["failed"] and result["updated"] == 0:
        raise HTTPException(status_code=502, detail=result)
    return result


@router.delete("/api/memory/{memory_id}", status_code=204)
async def delete_memory(
    memory_id: str, request: Request, session: AsyncSession = Depends(get_db)
):
    row = await session.get(TaskMemory, memory_id)
    if row is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    assert_can_access_owned(created_by=row.created_by, actor=actor_from_request(request))
    await session.delete(row)
    await session.commit()
    return None
