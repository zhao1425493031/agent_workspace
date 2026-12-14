import pytest

from backend.core.config import get_settings
from backend.runtime.tools.shell import run_shell


@pytest.mark.asyncio
async def test_shell_rejects_disallowed():
    get_settings.cache_clear()
    ok, text = await run_shell("t", {"command": "curl http://example.com"})
    assert ok is False
    assert "白名单" in text
