from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request


@dataclass(frozen=True)
class Actor:
    role: str
    user_id: str | None
    actor: str
    auth_type: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def actor_from_request(request: Request | object) -> Actor:
    state = getattr(request, "state", None)
    if state is None:
        # Non-ASGI callers (unit tests) — treat as privileged system actor.
        return Actor(role="admin", user_id=None, actor="system", auth_type="system")
    return Actor(
        role=str(getattr(state, "api_role", "") or ""),
        user_id=getattr(state, "user_id", None),
        actor=str(getattr(state, "api_actor", "") or ""),
        auth_type=str(getattr(state, "auth_type", "") or ""),
    )


def ownership_key(actor: Actor) -> str | None:
    """Stable owner id stored on tasks/memories.

    Session users: user.id. API tokens: token:<prefix>.
    """
    if actor.user_id:
        return actor.user_id
    if actor.auth_type == "api_token" and actor.actor:
        return f"token:{actor.actor}"
    if actor.auth_type == "system":
        return "system"
    return None


def assert_can_access_owned(
    *,
    created_by: str | None,
    actor: Actor,
    detail: str = "无权访问该资源",
) -> None:
    if actor.is_admin:
        return
    # Legacy rows without owner are admin-only.
    if not created_by:
        raise HTTPException(status_code=403, detail="历史无主数据仅 admin 可见")
    key = ownership_key(actor)
    if not key or created_by != key:
        raise HTTPException(status_code=404, detail=detail)
