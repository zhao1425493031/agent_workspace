from __future__ import annotations

import base64
import hashlib
import secrets

from cryptography.fernet import Fernet, InvalidToken

from backend.core.config import get_settings


def _fernet() -> Fernet:
    settings = get_settings()
    digest = hashlib.sha256(settings.secret_key.encode("utf-8")).digest()
    key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_secret(plain: str) -> str:
    if not plain:
        return ""
    return _fernet().encrypt(plain.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("无法解密密钥，请检查 SECRET_KEY 是否变更") from exc


def mask_secret(plain_or_empty: str) -> str:
    if not plain_or_empty:
        return ""
    if len(plain_or_empty) <= 8:
        return "*" * len(plain_or_empty)
    return f"{plain_or_empty[:3]}***{plain_or_empty[-4:]}"


def new_secret_key() -> str:
    return secrets.token_urlsafe(32)
