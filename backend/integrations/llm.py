from __future__ import annotations

from typing import Any

import httpx

from backend.core.config import get_settings


class LLMError(RuntimeError):
    pass


async def chat_completion(
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    temperature: float = 0.2,
    max_tokens: int = 2048,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the assistant message object (may include tool_calls)."""
    settings = get_settings()
    root = base_url.rstrip("/")
    url = f"{root}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice or "auto"

    try:
        async with httpx.AsyncClient(timeout=settings.llm_timeout_sec) as client:
            response = await client.post(url, headers=headers, json=payload)
    except httpx.TimeoutException as exc:
        raise LLMError("调用模型超时") from exc
    except httpx.HTTPError as exc:
        raise LLMError(f"调用模型网络错误：{exc}") from exc

    if response.status_code >= 400:
        detail = response.text[:800]
        raise LLMError(f"模型接口返回 {response.status_code}: {detail}")

    data = response.json()
    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"模型响应格式异常：{data}") from exc
    return message
