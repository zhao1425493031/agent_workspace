from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import _extract_bearer, require_api_token
from backend.models.user import User
from backend.services import auth_service

router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=4, max_length=128)
    role: str = Field(default="operator", max_length=32)


@router.post("/api/auth/login")
async def login(payload: LoginRequest, session: AsyncSession = Depends(get_db)):
    user = await auth_service.authenticate(session, payload.username, payload.password)
    if not user:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    sess = await auth_service.create_session(session, user)
    return {
        "token": sess.token,
        "expires_at": sess.expires_at.isoformat(),
        "user": {"id": user.id, "username": user.username, "role": user.role},
    }


@router.post("/api/auth/logout", dependencies=[Depends(require_api_token)])
async def logout(request: Request, session: AsyncSession = Depends(get_db)):
    token = _extract_bearer(request.headers.get("authorization"))
    if token:
        await auth_service.revoke_session(session, token)
    return {"ok": True}


@router.get("/api/auth/me", dependencies=[Depends(require_api_token)])
async def me(request: Request):
    return {
        "username": getattr(request.state, "api_actor", ""),
        "role": getattr(request.state, "api_role", ""),
        "auth_type": getattr(request.state, "auth_type", "token"),
    }


@router.get("/api/users", dependencies=[Depends(require_api_token)])
async def list_users(request: Request, session: AsyncSession = Depends(get_db)):
    if getattr(request.state, "api_role", "") != "admin":
        raise HTTPException(status_code=403, detail="需要 admin 角色")
    rows = (await session.execute(select(User).order_by(User.created_at.asc()))).scalars().all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "role": u.role,
            "enabled": bool(u.enabled),
            "created_at": u.created_at.isoformat() if u.created_at else None,
        }
        for u in rows
    ]


@router.post("/api/users", dependencies=[Depends(require_api_token)], status_code=201)
async def create_user(
    payload: UserCreate, request: Request, session: AsyncSession = Depends(get_db)
):
    if getattr(request.state, "api_role", "") != "admin":
        raise HTTPException(status_code=403, detail="需要 admin 角色")
    role = payload.role.strip() or "operator"
    if role not in {"admin", "operator", "viewer"}:
        raise HTTPException(status_code=422, detail="角色必须是 admin/operator/viewer")
    exists = (
        await session.execute(select(User).where(User.username == payload.username.strip()))
    ).scalar_one_or_none()
    if exists:
        raise HTTPException(status_code=409, detail="用户名已存在")
    user = User(
        id=str(uuid.uuid4()),
        username=payload.username.strip(),
        password_hash=auth_service.hash_password(payload.password),
        role=role,
        enabled=1,
        created_at=datetime.now(timezone.utc),
    )
    session.add(user)
    await session.commit()
    return {"id": user.id, "username": user.username, "role": user.role, "enabled": True}
