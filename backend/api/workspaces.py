from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token, require_roles
from backend.models.workspace import Workspace, WorkspaceMember
from backend.runtime.audit import write_audit
from backend.services.access import actor_from_request, ownership_key

router = APIRouter(tags=["workspaces"], dependencies=[Depends(require_api_token)])


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str | None = Field(default=None, max_length=64)
    description: str = ""


class WorkspaceMemberBody(BaseModel):
    user_id: str = Field(min_length=1, max_length=36)
    role: str = Field(default="operator", pattern="^(admin|operator|viewer)$")


def _slugify(name: str) -> str:
    raw = re.sub(r"[^a-zA-Z0-9\-]+", "-", (name or "").strip().lower()).strip("-")
    return (raw or "ws")[:64]


def _ws_dict(row: Workspace, members: list[WorkspaceMember] | None = None) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "slug": row.slug,
        "description": row.description,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "members": [
            {"id": m.id, "user_id": m.user_id, "role": m.role}
            for m in (members or [])
        ],
    }


async def _assert_ws_access(
    session: AsyncSession, workspace_id: str, actor, *, min_role: str = "viewer"
) -> Workspace:
    row = await session.get(Workspace, workspace_id)
    if row is None:
        raise HTTPException(status_code=404, detail="工作空间不存在")
    if actor.is_admin:
        return row
    uid = ownership_key(actor) or actor.user_id
    mem = (
        await session.execute(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == uid,
            )
        )
    ).scalar_one_or_none()
    if mem is None and row.created_by != uid:
        raise HTTPException(status_code=403, detail="无权访问该工作空间")
    rank = {"viewer": 1, "operator": 2, "admin": 3}
    have = rank.get((mem.role if mem else "admin"), 0)
    need = rank.get(min_role, 1)
    if have < need and not actor.is_admin:
        raise HTTPException(status_code=403, detail="工作空间角色不足")
    return row


@router.get("/api/workspaces")
async def list_workspaces(request: Request, session: AsyncSession = Depends(get_db)):
    actor = actor_from_request(request)
    uid = ownership_key(actor)
    if actor.is_admin:
        rows = (
            await session.execute(select(Workspace).order_by(Workspace.created_at.desc()))
        ).scalars().all()
    else:
        member_ids = (
            await session.execute(
                select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == uid)
            )
        ).scalars().all()
        q = select(Workspace).where(
            (Workspace.created_by == uid) | (Workspace.id.in_(list(member_ids) or ["__none__"]))
        )
        rows = (await session.execute(q.order_by(Workspace.created_at.desc()))).scalars().all()
    return [_ws_dict(r) for r in rows]


@router.post("/api/workspaces", status_code=201, dependencies=[Depends(require_roles("admin", "operator"))])
async def create_workspace(
    payload: WorkspaceCreate, request: Request, session: AsyncSession = Depends(get_db)
):
    actor = actor_from_request(request)
    owner = ownership_key(actor)
    slug = (payload.slug or _slugify(payload.name)).strip()
    exists = (
        await session.execute(select(Workspace).where(Workspace.slug == slug))
    ).scalar_one_or_none()
    if exists:
        raise HTTPException(status_code=409, detail="slug 已存在")
    wid = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    row = Workspace(
        id=wid,
        name=payload.name.strip(),
        slug=slug,
        description=payload.description.strip(),
        created_by=owner,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    if actor.user_id:
        session.add(
            WorkspaceMember(
                id=str(uuid.uuid4()),
                workspace_id=wid,
                user_id=actor.user_id,
                role="admin",
                created_at=now,
            )
        )
    await session.commit()
    await write_audit(
        action="workspace.create",
        actor=actor.actor,
        role=actor.role,
        resource=wid,
        detail=row.name,
    )
    return _ws_dict(row)


@router.get("/api/workspaces/{workspace_id}")
async def get_workspace(
    workspace_id: str, request: Request, session: AsyncSession = Depends(get_db)
):
    actor = actor_from_request(request)
    row = await _assert_ws_access(session, workspace_id, actor)
    members = (
        await session.execute(
            select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id)
        )
    ).scalars().all()
    return _ws_dict(row, list(members))


@router.post(
    "/api/workspaces/{workspace_id}/members",
    dependencies=[Depends(require_roles("admin", "operator"))],
)
async def add_member(
    workspace_id: str,
    payload: WorkspaceMemberBody,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    actor = actor_from_request(request)
    await _assert_ws_access(session, workspace_id, actor, min_role="admin")
    existing = (
        await session.execute(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == payload.user_id,
            )
        )
    ).scalar_one_or_none()
    if existing:
        existing.role = payload.role
    else:
        session.add(
            WorkspaceMember(
                id=str(uuid.uuid4()),
                workspace_id=workspace_id,
                user_id=payload.user_id,
                role=payload.role,
                created_at=datetime.now(timezone.utc),
            )
        )
    await session.commit()
    return {"ok": True}


@router.delete(
    "/api/workspaces/{workspace_id}",
    status_code=204,
    dependencies=[Depends(require_roles("admin"))],
)
async def delete_workspace(
    workspace_id: str, request: Request, session: AsyncSession = Depends(get_db)
):
    row = await session.get(Workspace, workspace_id)
    if row is None:
        raise HTTPException(status_code=404, detail="工作空间不存在")
    await session.delete(row)
    await session.commit()
    actor = actor_from_request(request)
    await write_audit(
        action="workspace.delete",
        actor=actor.actor,
        role=actor.role,
        resource=workspace_id,
        detail=row.name,
    )
    return None
