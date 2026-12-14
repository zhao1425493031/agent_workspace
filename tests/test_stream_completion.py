import httpx
import pytest
from backend.integrations import llm
from backend.core.config import Settings


@pytest.mark.asyncio
async def test_stream_without_termination_is_not_success(monkeypatch):
    original = httpx.AsyncClient
    body = 'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
    monkeypatch.setattr(llm, "get_settings", lambda: Settings(_env_file=None, llm_stream=True))
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: original(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text=body)), **kwargs))
    with pytest.raises(llm.LLMError, match="缺少结束标记"):
        await llm.chat_completion_stream(base_url="https://example.test/v1", api_key="", model="test", messages=[])


@pytest.mark.asyncio
async def test_stream_with_finish_marker_succeeds(monkeypatch):
    original = httpx.AsyncClient
    body = 'data: {"choices":[{"delta":{"content":"done"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
    monkeypatch.setattr(llm, "get_settings", lambda: Settings(_env_file=None, llm_stream=True))
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: original(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text=body)), **kwargs))
    answer = await llm.chat_completion_stream(base_url="https://example.test/v1", api_key="", model="test", messages=[])
    assert answer["content"] == "done"
