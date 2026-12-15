from pathlib import Path

import pytest

from backend.core.config import get_settings
from backend.runtime.repo_workspace import (
    git_command_blocked,
    is_ignored_name,
    safe_under_root,
    validate_repo_root,
)


def test_validate_repo_root_ok(tmp_path: Path):
    root = validate_repo_root(str(tmp_path))
    assert root == tmp_path.resolve()


def test_validate_repo_root_missing():
    with pytest.raises(ValueError, match="路径不存在"):
        validate_repo_root("/no/such/agent_workspace_repo_xyz")


def test_safe_under_root_blocks_escape(tmp_path: Path):
    root = tmp_path.resolve()
    (root / "a").mkdir()
    assert safe_under_root(root, "a/b.txt").parent == root / "a"
    with pytest.raises(ValueError, match="越出"):
        safe_under_root(root, "../outside.txt")
    with pytest.raises(ValueError, match="绝对"):
        safe_under_root(root, "C:/Windows/System32")


def test_is_ignored_name():
    assert is_ignored_name("node_modules")
    assert is_ignored_name(".env")
    assert not is_ignored_name("src")
    assert is_ignored_name("secret.tmp", ["secret.tmp"])
    assert is_ignored_name("cache_foo", ["cache_*"])


def test_git_command_blocked_push_default():
    get_settings.cache_clear()
    msg = git_command_blocked(["git", "push", "origin", "main"])
    assert msg and "push" in msg


def test_git_command_allows_status():
    get_settings.cache_clear()
    assert git_command_blocked(["git", "status"]) is None
    assert git_command_blocked(["git", "--no-pager", "diff"]) is None
