from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import Header, HTTPException, Query, Request

from backend.core.config import get_settings

_rate: dict[str, deque[float]] = defaultdict(deque)


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def _rate_limit(token: str) -> None:
    settings = get_settings()
    limit = max(10, int(settings.rate_limit_per_minute))
    now = time.time()
    q = _rate[token]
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
    """Require token; attach role on request.state; enforce rate limit."""
    settings = get_settings()
    roles = settings.api_token_roles
    if not roles:
        raise HTTPException(status_code=503, detail="服务器未配置 API_TOKEN")

    provided = _extract_bearer(authorization)
    path = request.url.path
    allow_query = path.endswith("/stream") or (
        "/artifacts/" in path and path.endswith("/download")
    )
    if not provided and access_token and allow_query:
        provided = access_token.strip()

    if not provided or provided not in roles:
        raise HTTPException(status_code=401, detail="未授权：需要有效的 API Token")

    _rate_limit(provided)
    role = roles[provided]
    request.state.api_role = role
    request.state.api_actor = provided[:8] + "***"

    # viewer cannot mutate
    if role == "viewer" and request.method not in {"GET", "HEAD", "OPTIONS"}:
        raise HTTPException(status_code=403, detail="viewer 角色只读")

    return {"role": role, "token_prefix": provided[:8]}


def require_roles(*allowed: str):
    async def _dep(auth: dict = None):  # type: ignore[assignment]
        # filled via Depends(require_api_token) at router level; check request in endpoint if needed
        return auth

    return _dep
