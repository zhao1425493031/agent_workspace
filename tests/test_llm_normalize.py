import json

import pytest

from backend.integrations.llm import (
    LLMError,
    assistant_turn_is_empty,
    describe_empty_tool_calls_error,
    normalize_assistant_message,
    normalize_tool_calls,
    sanitize_messages_for_api,
)


def test_normalize_tool_calls_standard():
    raw = [
        {
            "id": "call_1",
            "type": "function",
            "function": {"name": "write_file", "arguments": '{"path":"a.html"}'},
        }
    ]
    out = normalize_tool_calls(raw)
    assert len(out) == 1
    assert out[0]["function"]["name"] == "write_file"
    assert out[0]["function"]["arguments"] == '{"path":"a.html"}'


def test_normalize_tool_calls_object_arguments():
    raw = [
        {
            "id": "call_1",
            "type": "function",
            "function": {"name": "web_search", "arguments": {"q": "tokyo"}},
        }
    ]
    out = normalize_tool_calls(raw)
    assert out[0]["function"]["arguments"] == '{"q": "tokyo"}'


def test_normalize_tool_calls_drops_empty_name():
    assert normalize_tool_calls([{"id": "x", "function": {"name": "", "arguments": "{}"}}]) == []


def test_normalize_assistant_legacy_function_call():
    msg = normalize_assistant_message(
        {
            "role": "assistant",
            "content": None,
            "function_call": {"name": "write_file", "arguments": '{"path":"x"}'},
        },
        choice={"finish_reason": "function_call"},
    )
    assert msg["_finish_reason"] == "function_call"
    assert msg["tool_calls"][0]["function"]["name"] == "write_file"


def test_normalize_assistant_tool_calls_on_choice():
    msg = normalize_assistant_message(
        {"role": "assistant", "content": None},
        choice={
            "finish_reason": "tool_calls",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "handoff_to_agent", "arguments": "{}"},
                }
            ],
        },
    )
    assert len(msg["tool_calls"]) == 1
    assert msg["tool_calls"][0]["function"]["name"] == "handoff_to_agent"


def test_empty_tool_calls_error_text():
    msg = {"role": "assistant", "content": None, "_finish_reason": "tool_calls"}
    text = describe_empty_tool_calls_error(msg)
    assert "网关协议错误" in text
    assert "tool_calls" in text
    assert assistant_turn_is_empty(msg)


def test_normalize_rejects_non_dict_message():
    with pytest.raises(LLMError):
        normalize_assistant_message("bad")  # type: ignore[arg-type]


def test_normalize_repairs_truncated_arguments():
    out = normalize_tool_calls(
        [
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "write_file",
                    "arguments": '{"path":"a.html","content":"<html>未闭合',
                },
            }
        ]
    )
    assert out[0]["function"]["arguments"] == "{}"
    assert out[0]["_invalid_arguments"] is True
    json.loads(out[0]["function"]["arguments"])  # must be valid JSON


def test_sanitize_messages_strips_private_flags():
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "write_file", "arguments": "{bad"},
                    "_invalid_arguments": True,
                }
            ],
        }
    ]
    cleaned = sanitize_messages_for_api(messages)
    call = cleaned[0]["tool_calls"][0]
    assert call["function"]["arguments"] == "{}"
    assert "_invalid_arguments" not in call
    json.loads(call["function"]["arguments"])
