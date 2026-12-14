from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token
from backend.models.memory import TaskMemory
from backend.runtime.embeddings import embed_text
from backend.runtime.memory import search as memory_search
from backend.services.access import actor_from_request, assert_can_access_owned, ownership_key

router = APIRouter(tags=["memory"], dependencies=[Depends(require_api_token)])


class MemoryCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=8000)
    task_id: str | None = None
    tags: list[str] = Field(default_factory=list)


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
        )
    stmt = select(TaskMemory).order_by(TaskMemory.created_at.desc()).limit(limit)
    if not actor.is_admin:
        if owner:
            stmt = stmt.where(TaskMemory.created_by == owner)
        else:
            stmt = stmt.where(TaskMemory.id == "__none__")
    rows = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": r.id,
            "task_id": r.task_id,
            "title": r.title,
            "summary": r.summary[:2000],
            "tags": json.loads(r.tags_json or "[]"),
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else "",
            "score": None,
        }
        for r in rows
    ]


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
    emb = embed_text(f"{payload.title}\n{payload.summary}")
    row = TaskMemory(
        id=mem_id,
        task_id=task_id,
        title=payload.title.strip()[:200],
        summary=payload.summary.strip(),
        tags_json=json.dumps(payload.tags or [], ensure_ascii=False),
        embedding_json=json.dumps(emb),
        created_by=owner,
        created_at=datetime.now(timezone.utc),
    )
    session.add(row)
    await session.commit()
    return {"id": mem_id, "task_id": task_id, "ok": True}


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
