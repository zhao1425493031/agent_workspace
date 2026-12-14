from pathlib import Path

import pytest

from backend.core.config import get_settings
from backend.runtime.tools.shell import _sandbox_cwd, run_shell


@pytest.mark.asyncio
async def test_shell_cwd_is_sandbox():
    get_settings.cache_clear()
    cwd = _sandbox_cwd()
    assert cwd.exists()
    ok, out = await run_shell("t", {"command": "python -c \"import os; print(os.getcwd())\""})
    assert ok is True
    assert Path(out.splitlines()[-1].strip()).resolve() == cwd
