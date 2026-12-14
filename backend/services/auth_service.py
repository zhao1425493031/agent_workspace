from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.models.user import User, UserSession

SESSION_DAYS = 14


def hash_password(password: str, *, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000
    ).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt, digest = stored.split("$", 2)
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    check = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000
    ).hex()
    return hmac.compare_digest(check, digest)


async def ensure_admin_user(session: AsyncSession) -> None:
    settings = get_settings()
    existing = (
        await session.execute(select(User).where(User.username == "admin"))
    ).scalar_one_or_none()
    if existing:
        return
    password = (settings.admin_password or "admin123").strip() or "admin123"
    session.add(
        User(
            id=str(uuid.uuid4()),
            username="admin",
            password_hash=hash_password(password),
            role="admin",
            enabled=1,
            created_at=datetime.now(timezone.utc),
        )
    )
    await session.commit()


async def authenticate(session: AsyncSession, username: str, password: str) -> User | None:
    row = (
        await session.execute(select(User).where(User.username == username.strip()))
    ).scalar_one_or_none()
    if not row or not row.enabled:
        return None
    if not verify_password(password, row.password_hash):
        return None
    return row


async def create_session(session: AsyncSession, user: User) -> UserSession:
    token = secrets.token_urlsafe(32)
    row = UserSession(
        token=token,
        user_id=user.id,
        expires_at=datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS),
        created_at=datetime.now(timezone.utc),
    )
    session.add(row)
    await session.commit()
    return row


async def get_user_by_session(session: AsyncSession, token: str) -> User | None:
    if not token:
        return None
    row = await session.get(UserSession, token)
    if not row:
        return None
    now = datetime.now(timezone.utc)
    exp = row.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp < now:
        await session.delete(row)
        await session.commit()
        return None
    user = await session.get(User, row.user_id)
    if not user or not user.enabled:
        return None
    return user


async def revoke_session(session: AsyncSession, token: str) -> None:
    row = await session.get(UserSession, token)
    if row:
        await session.delete(row)
        await session.commit()
