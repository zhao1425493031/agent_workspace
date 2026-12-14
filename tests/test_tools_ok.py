import pytest

from backend.runtime.tools.registry import BUILTIN_TOOL_NAMES, _looks_like_failure, execute_tool


@pytest.mark.asyncio
async def test_unknown_tool_ok_false():
    ok, text = await execute_tool("task", "no_such_tool", {})
    assert ok is False
    assert "未知工具" in text


@pytest.mark.asyncio
async def test_echo_ok_true():
    ok, text = await execute_tool("task", "echo", {"text": "hi"})
    assert ok is True
    assert text == "hi"


def test_builtin_names_include_run_shell():
    assert "run_shell" in BUILTIN_TOOL_NAMES
    assert "write_file" in BUILTIN_TOOL_NAMES


def test_failure_prefix():
    assert _looks_like_failure("禁止访问内网/保留地址：127.0.0.1")
    assert not _looks_like_failure("已写入沙箱文件：a.md")
