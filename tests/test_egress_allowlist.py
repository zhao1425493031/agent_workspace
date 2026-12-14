from __future__ import annotations

import pytest

from backend.core.config import get_settings
from backend.runtime import net_safety


def test_egress_allowlist_blocks_unlisted(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "egress_allowlist", "example.com")
    with pytest.raises(ValueError, match="EGRESS_ALLOWLIST"):
        net_safety.assert_public_http_url("https://evil.example.org/x")


def test_egress_allowlist_empty_skips_domain_gate(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "egress_allowlist", "")
    with pytest.raises(ValueError, match="无法解析|禁止访问"):
        # Still blocked by SSRF for private/local; public DNS may vary.
        net_safety.assert_public_http_url("https://127.0.0.1/")
