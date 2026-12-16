from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token, require_roles
from backend.models.repos import LocalRepo
from backend.runtime.audit import write_audit
from backend.runtime.repo_git import changed_files, git_diff_text, git_status_text, restore_path
from backend.runtime.repo_workspace import parse_ignore_json, validate_repo_root
from backend.services.access import actor_from_request, assert_can_access_owned, ownership_key

router = APIRouter(tags=["repos"], dependencies=[Depends(require_api_token)])


class RepoRestore(BaseModel):
    path: str = Field(min_length=1, max_length=500)


class RepoCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    root_path: str = Field(min_length=1, max_length=1000)
    description: str = ""
    ignore: list[str] = Field(default_factory=list)
    enabled: bool = True


class RepoUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    root_path: str | None = None
    description: str | None = None
    ignore: list[str] | None = None
    enabled: bool | None = None


def _repo_dict(row: LocalRepo) -> dict:
    root = row.root_path
    exists = Path(root).expanduser().exists() if root else False
    is_git = exists and (Path(root).expanduser() / ".git").exists()
    return {
        "id": row.id,
        "name": row.name,
        "root_path": row.root_path,
        "description": row.description,
        "ignore": parse_ignore_json(row.ignore_json),
        "enabled": row.enabled,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "exists": exists,
        "is_git": is_git,
    }


@router.get("/api/repos")
async def list_repos(request: Request, session: AsyncSession = Depends(get_db)):
    actor = actor_from_request(request)
    owner = ownership_key(actor)
    stmt = select(LocalRepo).order_by(LocalRepo.created_at.desc())
    if not actor.is_admin:
        if owner:
            stmt = stmt.where(LocalRepo.created_by == owner)
        else:
            stmt = stmt.where(LocalRepo.id == "__none__")
    rows = (await session.execute(stmt)).scalars().all()
    return [_repo_dict(r) for r in rows]


@router.post(
    "/api/repos",
    status_code=201,
    dependencies=[Depends(require_roles("admin", "operator"))],
)
async def create_repo(
    payload: RepoCreate, request: Request, session: AsyncSession = Depends(get_db)
):
    actor = actor_from_request(request)
    try:
        root = validate_repo_root(payload.root_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    exists = (
        await session.execute(select(LocalRepo).where(LocalRepo.name == payload.name.strip()))
    ).scalar_one_or_none()
    if exists:
        raise HTTPException(status_code=409, detail="名称已存在")
    row = LocalRepo(
        id=str(uuid.uuid4()),
        name=payload.name.strip(),
        root_path=str(root),
        description=payload.description.strip(),
        ignore_json=json.dumps(payload.ignore or [], ensure_ascii=False),
        enabled=payload.enabled,
        created_by=ownership_key(actor),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    session.add(row)
    await session.commit()
    await write_audit(
        action="repo.create",
        actor=actor.actor,
        role=actor.role,
        resource=row.id,
        detail=f"{row.name}:{row.root_path}",
    )
    return _repo_dict(row)


@router.patch("/api/repos/{repo_id}", dependencies=[Depends(require_roles("admin", "operator"))])
async def update_repo(
    repo_id: str,
    payload: RepoUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    row = await session.get(LocalRepo, repo_id)
    if row is None:
        raise HTTPException(status_code=404, detail="仓库不存在")
    assert_can_access_owned(created_by=row.created_by, actor=actor_from_request(request))
    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.root_path is not None:
        try:
            row.root_path = str(validate_repo_root(payload.root_path))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.description is not None:
        row.description = payload.description.strip()
    if payload.ignore is not None:
        row.ignore_json = json.dumps(payload.ignore, ensure_ascii=False)
    if payload.enabled is not None:
        row.enabled = payload.enabled
    row.updated_at = datetime.now(timezone.utc)
    await session.commit()
    return _repo_dict(row)


@router.delete(
    "/api/repos/{repo_id}",
    status_code=204,
    dependencies=[Depends(require_roles("admin", "operator"))],
)
async def delete_repo(
    repo_id: str, request: Request, session: AsyncSession = Depends(get_db)
):
    row = await session.get(LocalRepo, repo_id)
    if row is None:
        raise HTTPException(status_code=404, detail="仓库不存在")
    assert_can_access_owned(created_by=row.created_by, actor=actor_from_request(request))
    await session.delete(row)
    await session.commit()
    return None


@router.get("/api/repos/{repo_id}/status")
async def repo_status(repo_id: str, request: Request, session: AsyncSession = Depends(get_db)):
    row = await session.get(LocalRepo, repo_id)
    if row is None:
        raise HTTPException(status_code=404, detail="仓库不存在")
    assert_can_access_owned(created_by=row.created_by, actor=actor_from_request(request))
    root = Path(row.root_path)
    text = await git_status_text(root)
    files = await changed_files(root)
    return {"repo": _repo_dict(row), "status_text": text, "changed_files": files}


@router.get("/api/repos/{repo_id}/diff")
async def repo_diff(
    repo_id: str,
    request: Request,
    path: str = "",
    session: AsyncSession = Depends(get_db),
):
    row = await session.get(LocalRepo, repo_id)
    if row is None:
        raise HTTPException(status_code=404, detail="仓库不存在")
    assert_can_access_owned(created_by=row.created_by, actor=actor_from_request(request))
    text = await git_diff_text(Path(row.root_path), path=path.strip())
    return {"diff": text}


@router.post("/api/repos/{repo_id}/restore")
async def repo_restore(
    repo_id: str,
    payload: RepoRestore,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    row = await session.get(LocalRepo, repo_id)
    if row is None:
        raise HTTPException(status_code=404, detail="仓库不存在")
    actor = actor_from_request(request)
    assert_can_access_owned(created_by=row.created_by, actor=actor)
    ok, message = await restore_path(Path(row.root_path), payload.path)
    await write_audit(
        action="repo.restore",
        actor=actor.user_id or actor.actor or actor.role,
        role=actor.role,
        resource=f"repo:{repo_id}",
        detail=f"path={payload.path} ok={ok} {message}",
    )
    if not ok:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "path": payload.path, "message": message}


@router.get("/api/tasks/{task_id}/repo-changes")
async def task_repo_changes(
    task_id: str, request: Request, session: AsyncSession = Depends(get_db)
):
    from backend.models.task import Task

    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    assert_can_access_owned(created_by=task.created_by, actor=actor_from_request(request))
    if not task.repo_id:
        return {"repo_id": None, "changed_files": [], "status_text": "任务未绑定仓库"}
    row = await session.get(LocalRepo, task.repo_id)
    if row is None:
        return {"repo_id": task.repo_id, "changed_files": [], "status_text": "仓库已删除"}
    root = Path(row.root_path)
    return {
        "repo_id": row.id,
        "repo_name": row.name,
        "root_path": row.root_path,
        "changed_files": await changed_files(root),
        "status_text": await git_status_text(root),
    }
