from __future__ import annotations

import json
import secrets
import uuid
from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import _extract_bearer, require_api_token, require_roles
from backend.core.config import get_settings
from backend.models.memory import TaskMemory
from backend.models.task import Task
from backend.models.user import User, UserSession
from backend.runtime.audit import write_audit
from backend.services import auth_service
from backend.services.access import actor_from_request

router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=4, max_length=128)
    role: str = Field(default="operator", max_length=32)


class UserUpdate(BaseModel):
    role: str | None = Field(default=None, max_length=32)
    password: str | None = Field(default=None, min_length=4, max_length=128)
    enabled: bool | None = None


def _map_oidc_role(claims: dict) -> str:
    settings = get_settings()
    claim_key = settings.oidc_role_claim or "groups"
    raw = claims.get(claim_key) or claims.get("roles") or []
    if isinstance(raw, str):
        groups = [raw.lower()]
    elif isinstance(raw, list):
        groups = [str(x).lower() for x in raw]
    else:
        groups = []
    admin_g = {x.strip().lower() for x in settings.oidc_admin_groups.split(",") if x.strip()}
    op_g = {x.strip().lower() for x in settings.oidc_operator_groups.split(",") if x.strip()}
    view_g = {x.strip().lower() for x in settings.oidc_viewer_groups.split(",") if x.strip()}
    if groups & admin_g:
        return "admin"
    if groups & op_g:
        return "operator"
    if groups & view_g:
        return "viewer"
    return "operator"


@router.post("/api/auth/login")
async def login(payload: LoginRequest, session: AsyncSession = Depends(get_db)):
    settings = get_settings()
    if not settings.local_login_enabled:
        raise HTTPException(status_code=403, detail="本地密码登录已禁用，请使用企业登录")
    user = await auth_service.authenticate(session, payload.username, payload.password)
    if not user:
        await write_audit(
            action="auth.login_failed",
            actor=payload.username,
            role="",
            resource="login",
            detail="invalid credentials",
        )
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    sess = await auth_service.create_session(session, user)
    await write_audit(
        action="auth.login",
        actor=user.username,
        role=user.role,
        resource=user.id,
        detail="local",
    )
    return {
        "token": sess.token,
        "expires_at": sess.expires_at.isoformat(),
        "user": {"id": user.id, "username": user.username, "role": user.role},
    }


@router.get("/api/auth/oidc/login")
async def oidc_login():
    settings = get_settings()
    if not (settings.oidc_issuer and settings.oidc_client_id):
        raise HTTPException(status_code=503, detail="未配置 OIDC")
    issuer = settings.oidc_issuer.rstrip("/")
    async with httpx.AsyncClient(timeout=20) as client:
        meta = (await client.get(f"{issuer}/.well-known/openid-configuration")).json()
    auth_ep = meta.get("authorization_endpoint")
    if not auth_ep:
        raise HTTPException(status_code=502, detail="OIDC 元数据缺少 authorization_endpoint")
    state = secrets.token_urlsafe(16)
    params = {
        "response_type": "code",
        "client_id": settings.oidc_client_id,
        "redirect_uri": settings.oidc_redirect_uri,
        "scope": settings.oidc_scopes,
        "state": state,
    }
    return RedirectResponse(f"{auth_ep}?{urlencode(params)}")


@router.get("/api/auth/oidc/callback")
async def oidc_callback(
    code: str = "",
    state: str = "",
    session: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    if not code:
        raise HTTPException(status_code=400, detail="缺少 code")
    issuer = settings.oidc_issuer.rstrip("/")
    async with httpx.AsyncClient(timeout=30) as client:
        meta = (await client.get(f"{issuer}/.well-known/openid-configuration")).json()
        token_ep = meta.get("token_endpoint")
        userinfo_ep = meta.get("userinfo_endpoint")
        if not token_ep:
            raise HTTPException(status_code=502, detail="OIDC 元数据缺少 token_endpoint")
        token_resp = await client.post(
            token_ep,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.oidc_redirect_uri,
                "client_id": settings.oidc_client_id,
                "client_secret": settings.oidc_client_secret,
            },
            headers={"Accept": "application/json"},
        )
        if token_resp.status_code >= 400:
            raise HTTPException(status_code=401, detail="OIDC token 交换失败")
        tokens = token_resp.json()
        access = tokens.get("access_token") or ""
        claims: dict = {}
        if userinfo_ep and access:
            ui = await client.get(
                userinfo_ep, headers={"Authorization": f"Bearer {access}"}
            )
            if ui.status_code < 400:
                claims = ui.json()
    email = str(claims.get("email") or claims.get("preferred_username") or claims.get("sub") or "").strip()
    if not email:
        raise HTTPException(status_code=401, detail="OIDC 未返回可用用户标识")
    username = email[:64]
    role = _map_oidc_role(claims)
    user = (
        await session.execute(select(User).where(User.username == username))
    ).scalar_one_or_none()
    if user is None:
        user = User(
            id=str(uuid.uuid4()),
            username=username,
            password_hash=auth_service.hash_password(secrets.token_urlsafe(24)),
            role=role,
            enabled=1,
            created_at=datetime.now(timezone.utc),
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
    else:
        if role and user.role != role and role == "admin":
            user.role = role
            await session.commit()
    sess = await auth_service.create_session(session, user)
    await write_audit(
        action="auth.login",
        actor=user.username,
        role=user.role,
        resource=user.id,
        detail=f"oidc state={state[:8] if state else ''}",
    )
    # Hand token to SPA via hash fragment (not query) to reduce referrer leakage.
    return RedirectResponse(f"/#oidc_token={sess.token}")


@router.post("/api/auth/logout", dependencies=[Depends(require_api_token)])
async def logout(request: Request, session: AsyncSession = Depends(get_db)):
    token = _extract_bearer(request.headers.get("authorization"))
    actor = actor_from_request(request)
    if token:
        await auth_service.revoke_session(session, token)
    await write_audit(
        action="auth.logout",
        actor=actor.actor,
        role=actor.role,
        resource="session",
        detail="",
    )
    return {"ok": True}


@router.get("/api/auth/me", dependencies=[Depends(require_api_token)])
async def me(request: Request):
    return {
        "id": getattr(request.state, "user_id", None),
        "username": getattr(request.state, "api_actor", ""),
        "role": getattr(request.state, "api_role", ""),
        "auth_type": getattr(request.state, "auth_type", "token"),
        "local_login_enabled": get_settings().local_login_enabled,
        "oidc_enabled": bool(get_settings().oidc_issuer and get_settings().oidc_client_id),
    }


@router.get("/api/users", dependencies=[Depends(require_roles("admin"))])
async def list_users(session: AsyncSession = Depends(get_db)):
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


@router.post("/api/users", dependencies=[Depends(require_roles("admin"))], status_code=201)
async def create_user(
    payload: UserCreate, request: Request, session: AsyncSession = Depends(get_db)
):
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
    actor = actor_from_request(request)
    await write_audit(
        action="user.create",
        actor=actor.actor,
        role=actor.role,
        resource=user.id,
        detail=f"{user.username}:{user.role}",
    )
    return {"id": user.id, "username": user.username, "role": user.role, "enabled": True}


@router.patch("/api/users/{user_id}", dependencies=[Depends(require_roles("admin"))])
async def update_user(
    user_id: str, payload: UserUpdate, request: Request, session: AsyncSession = Depends(get_db)
):
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    changed: list[str] = []
    if payload.role is not None:
        role = payload.role.strip() or "operator"
        if role not in {"admin", "operator", "viewer"}:
            raise HTTPException(status_code=422, detail="角色必须是 admin/operator/viewer")
        if user.role != role:
            user.role = role
            changed.append(f"role={role}")
    if payload.password:
        user.password_hash = auth_service.hash_password(payload.password)
        changed.append("password")
    if payload.enabled is not None:
        new_enabled = 1 if payload.enabled else 0
        if user.enabled != new_enabled:
            user.enabled = new_enabled
            changed.append("enabled" if new_enabled else "disabled")
            if not new_enabled:
                from sqlalchemy import delete

                await session.execute(delete(UserSession).where(UserSession.user_id == user_id))
    if not changed:
        return {
            "id": user.id,
            "username": user.username,
            "role": user.role,
            "enabled": bool(user.enabled),
        }
    await session.commit()
    actor = actor_from_request(request)
    await write_audit(
        action="user.update",
        actor=actor.actor,
        role=actor.role,
        resource=user_id,
        detail=f"{user.username}:{','.join(changed)}",
    )
    return {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "enabled": bool(user.enabled),
    }


@router.post("/api/users/{user_id}/disable", dependencies=[Depends(require_roles("admin"))])
async def disable_user(user_id: str, request: Request, session: AsyncSession = Depends(get_db)):
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    from sqlalchemy import delete

    user.enabled = 0
    await session.execute(delete(UserSession).where(UserSession.user_id == user_id))
    await session.commit()
    actor = actor_from_request(request)
    await write_audit(
        action="user.disable",
        actor=actor.actor,
        role=actor.role,
        resource=user_id,
        detail=user.username,
    )
    return {"ok": True}


@router.post("/api/users/{user_id}/enable", dependencies=[Depends(require_roles("admin"))])
async def enable_user(user_id: str, request: Request, session: AsyncSession = Depends(get_db)):
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    user.enabled = 1
    await session.commit()
    actor = actor_from_request(request)
    await write_audit(
        action="user.enable",
        actor=actor.actor,
        role=actor.role,
        resource=user_id,
        detail=user.username,
    )
    return {"ok": True}


@router.delete("/api/users/{user_id}", dependencies=[Depends(require_roles("admin"))])
async def delete_user(user_id: str, request: Request, session: AsyncSession = Depends(get_db)):
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    self_id = getattr(request.state, "user_id", None)
    if self_id and self_id == user_id:
        raise HTTPException(status_code=400, detail="不能删除当前登录用户")
    from sqlalchemy import delete, func

    admin_count = (
        await session.execute(
            select(func.count()).select_from(User).where(User.role == "admin", User.enabled == 1)
        )
    ).scalar_one()
    if user.role == "admin" and user.enabled and int(admin_count or 0) <= 1:
        raise HTTPException(status_code=400, detail="不能删除唯一启用的管理员")
    username = user.username
    await session.execute(delete(UserSession).where(UserSession.user_id == user_id))
    await session.delete(user)
    await session.commit()
    actor = actor_from_request(request)
    await write_audit(
        action="user.delete",
        actor=actor.actor,
        role=actor.role,
        resource=user_id,
        detail=username,
    )
    return {"ok": True}


@router.get("/api/users/me/export", dependencies=[Depends(require_api_token)])
async def export_me(request: Request, session: AsyncSession = Depends(get_db)):
    user_id = getattr(request.state, "user_id", None)
    if not user_id:
        raise HTTPException(status_code=400, detail="仅会话用户可导出个人数据")
    tasks = (
        await session.execute(select(Task).where(Task.created_by == user_id))
    ).scalars().all()
    memories = (
        await session.execute(select(TaskMemory).where(TaskMemory.created_by == user_id))
    ).scalars().all()
    return {
        "user_id": user_id,
        "username": getattr(request.state, "api_actor", ""),
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "tasks": [
            {
                "id": t.id,
                "name": t.name,
                "status": t.status,
                "result": (t.result or "")[:4000],
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in tasks
        ],
        "memories": [
            {
                "id": m.id,
                "title": m.title,
                "summary": (m.summary or "")[:2000],
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in memories
        ],
    }


@router.post("/api/admin/reencrypt-secrets", dependencies=[Depends(require_roles("admin"))])
async def reencrypt_secrets(request: Request, session: AsyncSession = Depends(get_db)):
    from backend.core.crypto import decrypt_secret, encrypt_secret
    from backend.models.agent import ModelConfig
    from backend.models.connectors import DataSource, HostTarget

    counts = {"models": 0, "datasources": 0, "hosts": 0}

    def _re(raw: str) -> str | None:
        if not raw:
            return None
        try:
            return encrypt_secret(decrypt_secret(raw))
        except Exception:  # noqa: BLE001
            return None

    for row in (await session.execute(select(ModelConfig))).scalars().all():
        raw = getattr(row, "api_key_encrypted", None) or ""
        enc = _re(raw)
        if enc is None:
            continue
        row.api_key_encrypted = enc
        counts["models"] += 1
    for row in (await session.execute(select(DataSource))).scalars().all():
        enc = _re(row.dsn_encrypted or "")
        if enc is None:
            continue
        row.dsn_encrypted = enc
        counts["datasources"] += 1
    for row in (await session.execute(select(HostTarget))).scalars().all():
        enc = _re(row.secret_encrypted or "")
        if enc is None:
            continue
        row.secret_encrypted = enc
        counts["hosts"] += 1
    await session.commit()
    actor = actor_from_request(request)
    total = sum(counts.values())
    await write_audit(
        action="crypto.reencrypt",
        actor=actor.actor,
        role=actor.role,
        resource="secrets",
        detail=json.dumps(counts, ensure_ascii=False),
    )
    return {"reencrypted": total, "counts": counts}
