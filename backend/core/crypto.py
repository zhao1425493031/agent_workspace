from __future__ import annotations

import base64
import hashlib
import secrets

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from backend.core.config import get_settings


def _fernet_from_secret(secret: str) -> Fernet:
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def _multi() -> MultiFernet:
    settings = get_settings()
    fernets = [_fernet_from_secret(settings.secret_key)]
    prev = (settings.secret_key_previous or "").strip()
    if prev:
        fernets.append(_fernet_from_secret(prev))
    return MultiFernet(fernets)


def encrypt_secret(plain: str) -> str:
    if not plain:
        return ""
    return _multi().encrypt(plain.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str) -> str:
    if not token:
        return ""
    try:
        return _multi().decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("无法解密密钥，请检查 SECRET_KEY / SECRET_KEY_PREVIOUS") from exc


def mask_secret(plain_or_empty: str) -> str:
    if not plain_or_empty:
        return ""
    if len(plain_or_empty) <= 8:
        return "*" * len(plain_or_empty)
    return f"{plain_or_empty[:3]}***{plain_or_empty[-4:]}"


def new_secret_key() -> str:
    return secrets.token_urlsafe(32)
