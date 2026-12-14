from __future__ import annotations

from typing import Any

import httpx

from backend.core.config import get_settings


class LLMError(RuntimeError):
    pass


def _temperature_rejected(status_code: int, detail: str) -> bool:
    if status_code < 400:
        return False
    lower = detail.lower()
    return "temperature" in lower and (
        "doesn't support" in lower
        or "does not support" in lower
        or "remove temperature" in lower
        or "unsupported" in lower
    )


def normalize_content(content: Any) -> str:
    """Normalize OpenAI / Bedrock-proxy content into plain text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("type") in {None, "text"} and item.get("text"):
                    parts.append(str(item["text"]))
                elif item.get("content"):
                    parts.append(normalize_content(item["content"]))
        return "\n".join(p for p in parts if p).strip()
    if isinstance(content, dict):
        if content.get("text"):
            return str(content["text"]).strip()
        return normalize_content(content.get("content"))
    return str(content).strip()


def extract_assistant_text(message: dict[str, Any]) -> str:
    """Pull visible text from an assistant message across provider quirks."""
    text = normalize_content(message.get("content"))
    if text:
        return text
    for key in ("reasoning_content", "reasoning", "output_text", "refusal"):
        alt = normalize_content(message.get(key))
        if alt:
            return alt
    return ""


async def chat_completion(
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    temperature: float | None = 0.2,
    max_tokens: int | None = 2048,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the assistant message object (may include tool_calls).

    Omits `temperature` when None. If the provider rejects temperature (e.g. some
    Bedrock models), retries once without that field.
    """
    settings = get_settings()
    root = base_url.rstrip("/")
    url = f"{root}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
    }
    if temperature is not None:
        payload["temperature"] = temperature
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice or "auto"

    async def _post(body: dict[str, Any]) -> httpx.Response:
        async with httpx.AsyncClient(timeout=settings.llm_timeout_sec) as client:
            return await client.post(url, headers=headers, json=body)

    try:
        response = await _post(payload)
    except httpx.TimeoutException as exc:
        raise LLMError("调用模型超时") from exc
    except httpx.HTTPError as exc:
        raise LLMError(f"调用模型网络错误：{exc}") from exc

    if response.status_code >= 400:
        detail = response.text[:800]
        if "temperature" in payload and _temperature_rejected(response.status_code, detail):
            retry_payload = dict(payload)
            retry_payload.pop("temperature", None)
            try:
                response = await _post(retry_payload)
            except httpx.TimeoutException as exc:
                raise LLMError("调用模型超时") from exc
            except httpx.HTTPError as exc:
                raise LLMError(f"调用模型网络错误：{exc}") from exc
            if response.status_code >= 400:
                raise LLMError(f"模型接口返回 {response.status_code}: {response.text[:800]}")
        else:
            raise LLMError(f"模型接口返回 {response.status_code}: {detail}")

    data = response.json()
    try:
        choice = data["choices"][0]
        message = choice["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"模型响应格式异常：{data}") from exc

    if not isinstance(message, dict):
        raise LLMError(f"模型 message 格式异常：{message}")

    # Attach finish_reason for diagnostics without breaking callers
    if isinstance(choice, dict) and choice.get("finish_reason"):
        message.setdefault("_finish_reason", choice.get("finish_reason"))
    return message
