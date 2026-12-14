from backend.runtime.tools.registry import BUILTIN_TOOL_NAMES


def test_fake_builtin_not_in_registry():
    assert "my_custom_builtin" not in BUILTIN_TOOL_NAMES


def test_handoff_is_builtin():
    assert "handoff_to_agent" in BUILTIN_TOOL_NAMES
