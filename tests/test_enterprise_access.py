from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.api.deps_auth import require_roles
from backend.services.access import Actor, assert_can_access_owned, ownership_key


def test_ownership_key_session_and_token():
    session_actor = Actor(role="operator", user_id="u1", actor="alice", auth_type="session")
    token_actor = Actor(role="admin", user_id=None, actor="abcd1234***", auth_type="api_token")
    assert ownership_key(session_actor) == "u1"
    assert ownership_key(token_actor) == "token:abcd1234***"


def test_assert_can_access_owned_admin_and_owner():
    admin = Actor(role="admin", user_id="a", actor="admin", auth_type="session")
    owner = Actor(role="operator", user_id="u1", actor="alice", auth_type="session")
    other = Actor(role="operator", user_id="u2", actor="bob", auth_type="session")
    assert_can_access_owned(created_by="u1", actor=admin)
    assert_can_access_owned(created_by="u1", actor=owner)
    with pytest.raises(HTTPException) as exc:
        assert_can_access_owned(created_by="u1", actor=other)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc2:
        assert_can_access_owned(created_by=None, actor=owner)
    assert exc2.value.status_code == 403


@pytest.mark.asyncio
async def test_require_roles_enforces():
    dep = require_roles("admin")
    with pytest.raises(HTTPException) as exc:
        await dep(auth={"role": "operator"})
    assert exc.value.status_code == 403
    ok = await dep(auth={"role": "admin"})
    assert ok["role"] == "admin"
