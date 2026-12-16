from __future__ import annotations

from pathlib import Path

import pytest

from backend.runtime.repo_git import restore_path
from backend.runtime.repo_workspace import safe_under_root


@pytest.mark.asyncio
async def test_restore_path_rejects_traversal(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    ok, msg = await restore_path(root, "../outside.txt")
    assert ok is False
    assert "非法" in msg or "越界" in msg or "path" in msg.lower() or ".." in msg or "外" in msg or "非法路径" in msg


def test_safe_under_root_blocks_escape(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    with pytest.raises(ValueError):
        safe_under_root(root, "../secret")
