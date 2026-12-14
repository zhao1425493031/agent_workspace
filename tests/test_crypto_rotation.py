from __future__ import annotations

from backend.core import crypto
from backend.core.config import get_settings


def test_encrypt_decrypt_with_previous_key(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "secret_key", "current-secret-key-aaaaaaaa")
    monkeypatch.setattr(settings, "secret_key_previous", "")
    token = crypto.encrypt_secret("hello-secret")
    assert crypto.decrypt_secret(token) == "hello-secret"

    monkeypatch.setattr(settings, "secret_key", "rotated-secret-key-bbbbbbbb")
    monkeypatch.setattr(settings, "secret_key_previous", "current-secret-key-aaaaaaaa")
    assert crypto.decrypt_secret(token) == "hello-secret"
    newer = crypto.encrypt_secret("hello-secret")
    assert crypto.decrypt_secret(newer) == "hello-secret"
