from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import Header, HTTPException, Query, Request

from backend.core.config import get_settings
from backend.db.session import get_session_factory
from backend.services import auth_service

_rate: dict[str, deque[float]] = defaultdict(deque)


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def _rate_limit(key: str) -> None:
    settings = get_settings()
    limit = max(10, int(settings.rate_limit_per_minute))
    now = time.time()
    q = _rate[key]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(status_code=429, detail="请求过于频繁")
    q.append(now)


async def require_api_token(
    request: Request,
    authorization: str | None = Header(default=None),
    access_token: str | None = Query(default=None),
) -> dict:
    """Accept service API_TOKEN or user session Bearer token."""
    settings = get_settings()
    roles = settings.api_token_roles

    provided = _extract_bearer(authorization)
    path = request.url.path
    allow_query = path.endswith("/stream") or (
        "/artifacts/" in path and path.endswith("/download")
    )
    if not provided and access_token and allow_query:
        provided = access_token.strip()

    if not provided:
        raise HTTPException(status_code=401, detail="未授权：请登录或提供 API Token")

    # 1) Service / machine tokens
    if roles and provided in roles:
        _rate_limit(provided)
        role = roles[provided]
        request.state.api_role = role
        request.state.api_actor = provided[:8] + "***"
        request.state.auth_type = "api_token"
        if role == "viewer" and request.method not in {"GET", "HEAD", "OPTIONS"}:
            raise HTTPException(status_code=403, detail="viewer 角色只读")
        return {"role": role, "token_prefix": provided[:8], "auth_type": "api_token"}

    # 2) User session tokens
    factory = get_session_factory()
    async with factory() as session:
        user = await auth_service.get_user_by_session(session, provided)
        if user is None:
            raise HTTPException(status_code=401, detail="未授权：需要有效的登录或 API Token")
        _rate_limit("user:" + user.id)
        request.state.api_role = user.role
        request.state.api_actor = user.username
        request.state.auth_type = "session"
        request.state.user_id = user.id
        if user.role == "viewer" and request.method not in {"GET", "HEAD", "OPTIONS"}:
            raise HTTPException(status_code=403, detail="viewer 角色只读")
        return {
            "role": user.role,
            "username": user.username,
            "auth_type": "session",
        }


def require_roles(*allowed: str):
    async def _dep(auth: dict = None):  # type: ignore[assignment]
        return auth

    return _dep
