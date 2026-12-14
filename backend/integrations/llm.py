from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from backend.core.config import get_settings

_TRANSIENT_STATUS = {408, 425, 429, 500, 502, 503, 504}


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


def _friendly_provider_error(status_code: int, detail: str) -> str:
    tip = ""
    lower = detail.lower()
    if "aws_bedrock" in lower or "bedrock" in lower:
        tip = "（上游 AWS Bedrock / 网关异常，通常可稍后重试，或更换模型）"
    elif status_code == 429:
        tip = "（触发限流，请稍后重试）"
    elif status_code in {401, 403}:
        tip = "（鉴权失败，请检查 API Key）"
    elif status_code >= 500:
        tip = "（模型服务端错误，请稍后重试）"

    message = ""
    try:
        data = json.loads(detail)
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            message = str(err.get("message") or "")
        elif isinstance(data, dict):
            message = str(data.get("message") or "")
    except json.JSONDecodeError:
        message = detail.strip()

    message = (message or detail).strip()
    if len(message) > 500:
        message = message[:500] + "…"
    return f"模型接口返回 {status_code}{tip}: {message}"


def normalize_content(content: Any) -> str:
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
    text = normalize_content(message.get("content"))
    if text:
        return text
    for key in ("reasoning_content", "reasoning", "output_text", "refusal"):
        alt = normalize_content(message.get(key))
        if alt:
            return alt
    return ""


def _stringify_tool_arguments(value: Any) -> str:
    """Always return a JSON object/array string — DashScope rejects non-JSON arguments."""
    if value is None:
        return "{}"
    if isinstance(value, (dict, list)):
        try:
            return json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            return "{}"
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return "{}"
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            # Streamed/truncated/plain-text args must not be echoed back to the provider.
            return "{}"
        if isinstance(parsed, (dict, list)):
            return text
        # JSON primitives are not valid tool argument objects for some providers.
        return json.dumps({"value": parsed}, ensure_ascii=False)
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return "{}"


def sanitize_messages_for_api(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ensure outbound chat messages keep tool_calls.function.arguments as JSON strings."""
    cleaned: list[dict[str, Any]] = []
    for raw in messages:
        if not isinstance(raw, dict):
            continue
        msg = {k: v for k, v in raw.items() if not str(k).startswith("_")}
        calls = msg.get("tool_calls")
        if calls:
            normalized = normalize_tool_calls(calls)
            if normalized:
                msg["tool_calls"] = [
                    {k: v for k, v in call.items() if not str(k).startswith("_")}
                    for call in normalized
                ]
            else:
                msg.pop("tool_calls", None)
        cleaned.append(msg)
    return cleaned


def _arguments_were_invalid(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, (dict, list)):
        return False
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return False
        try:
            json.loads(text)
            return False
        except json.JSONDecodeError:
            return True
    return False


def _coerce_tool_call(raw: Any, index: int = 0) -> dict[str, Any] | None:
    """Normalize one tool_call into OpenAI chat.completions shape."""
    if not isinstance(raw, dict):
        return None

    fn = raw.get("function")
    if not isinstance(fn, dict):
        fn = {}
    name = str(fn.get("name") or raw.get("name") or "").strip()
    if not name:
        return None

    arguments = fn.get("arguments")
    if arguments is None:
        arguments = raw.get("arguments")
    call_id = str(raw.get("id") or f"call_{index}")
    out = {
        "id": call_id,
        "type": str(raw.get("type") or "function"),
        "function": {
            "name": name,
            "arguments": _stringify_tool_arguments(arguments),
        },
    }
    if _arguments_were_invalid(arguments):
        out["_invalid_arguments"] = True
    return out


def normalize_tool_calls(raw: Any) -> list[dict[str, Any]]:
    """Accept standard / legacy / gateway-quirky tool_calls payloads."""
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            return []
    if isinstance(raw, dict):
        # Single call object, or { "tool_calls": [...] }
        if "tool_calls" in raw:
            return normalize_tool_calls(raw.get("tool_calls"))
        coerced = _coerce_tool_call(raw, 0)
        return [coerced] if coerced else []
    if not isinstance(raw, list):
        return []

    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        coerced = _coerce_tool_call(item, idx)
        if coerced:
            out.append(coerced)
    return out


def normalize_assistant_message(
    message: dict[str, Any],
    *,
    choice: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Normalize gateway responses into a stable assistant message.

    Custom OpenAI-compatible gateways sometimes:
    - set finish_reason=tool_calls but omit message.tool_calls
    - put tool_calls on the choice
    - use legacy message.function_call
    - return function.arguments as an object instead of a JSON string
    """
    if not isinstance(message, dict):
        raise LLMError(f"模型 message 格式异常：{message}")

    out = dict(message)
    finish = ""
    if choice and isinstance(choice, dict):
        finish = str(choice.get("finish_reason") or "")
    if not finish:
        finish = str(out.get("_finish_reason") or out.get("finish_reason") or "")
    if finish:
        out["_finish_reason"] = finish

    tool_calls = normalize_tool_calls(out.get("tool_calls"))
    if not tool_calls and choice and isinstance(choice, dict):
        tool_calls = normalize_tool_calls(choice.get("tool_calls"))
    if not tool_calls:
        legacy = out.get("function_call")
        if isinstance(legacy, dict) and legacy.get("name"):
            tool_calls = normalize_tool_calls(
                {
                    "id": "call_legacy_0",
                    "type": "function",
                    "function": legacy,
                }
            )
    if tool_calls:
        out["tool_calls"] = tool_calls
    else:
        out.pop("tool_calls", None)

    return out


def assistant_turn_is_empty(message: dict[str, Any]) -> bool:
    return not extract_assistant_text(message) and not (message.get("tool_calls") or [])


def describe_empty_tool_calls_error(message: dict[str, Any]) -> str:
    finish = str(message.get("_finish_reason") or "")
    keys = sorted(str(k) for k in message.keys() if not str(k).startswith("_"))
    return (
        "网关协议错误：finish_reason=tool_calls 但 message.tool_calls 为空。"
        "请确认自建 gateway 在 choices[0].message.tool_calls 中返回 "
        "[{id,type,function:{name,arguments}}]（arguments 为 JSON 字符串）。"
        f" keys={keys} finish_reason={finish or 'unknown'}"
    )


def _resolve_temperature(temperature: float | None) -> float | None:
    """Bedrock-compatible gateways often reject temperature; default is omit."""
    settings = get_settings()
    if not settings.llm_send_temperature:
        return None
    return temperature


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
    max_retries: int | None = None,
) -> dict[str, Any]:
    """OpenAI-compatible chat.completions with Bedrock-gateway quirks handled.

    Working request shape for wa.saasforce / Bedrock proxies:
    - no `temperature`
    - optional tools
    """
    settings = get_settings()
    retries = max_retries if max_retries is not None else max(1, settings.llm_max_retries)
    root = base_url.rstrip("/")
    url = f"{root}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    temp = _resolve_temperature(temperature)
    safe_messages = sanitize_messages_for_api(messages)
    payload: dict[str, Any] = {
        "model": model,
        "messages": safe_messages,
    }
    if temp is not None:
        payload["temperature"] = temp
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice or "auto"

    async def _post(body: dict[str, Any]) -> httpx.Response:
        async with httpx.AsyncClient(timeout=settings.llm_timeout_sec) as client:
            return await client.post(url, headers=headers, json=body)

    last_error: str | None = None
    body = dict(payload)
    attempt = 0
    while attempt < retries:
        attempt += 1
        try:
            response = await _post(body)
        except httpx.TimeoutException as exc:
            last_error = "调用模型超时"
            if attempt >= retries:
                raise LLMError(last_error) from exc
            await asyncio.sleep(min(1.5 * attempt, 6))
            continue
        except httpx.HTTPError as exc:
            last_error = f"调用模型网络错误：{exc}"
            if attempt >= retries:
                raise LLMError(last_error) from exc
            await asyncio.sleep(min(1.5 * attempt, 6))
            continue

        if response.status_code < 400:
            data = response.json()
            try:
                choice = data["choices"][0]
                message = choice["message"]
            except (KeyError, IndexError, TypeError) as exc:
                raise LLMError(f"模型响应格式异常：{data}") from exc
            if not isinstance(choice, dict):
                raise LLMError(f"模型 choice 格式异常：{choice}")
            normalized = normalize_assistant_message(message, choice=choice)
            # Protocol failure: model claimed tool use but gateway dropped the payload.
            if (
                str(normalized.get("_finish_reason") or "") == "tool_calls"
                and not (normalized.get("tool_calls") or [])
            ):
                raise LLMError(describe_empty_tool_calls_error(normalized))
            return normalized

        detail = response.text[:800]

        # Strip temperature if provider complains (legacy path when LLM_SEND_TEMPERATURE=true)
        if "temperature" in body and _temperature_rejected(response.status_code, detail):
            body = dict(body)
            body.pop("temperature", None)
            attempt -= 1  # don't burn retry budget on known fix
            continue

        last_error = _friendly_provider_error(response.status_code, detail)

        # Keep tools on transient errors — never silently drop tool-calling.
        if response.status_code in _TRANSIENT_STATUS and attempt < retries:
            await asyncio.sleep(min(2.0 * attempt, 8))
            continue
        raise LLMError(last_error)

    raise LLMError(last_error or "调用模型失败")


async def chat_completion_stream(
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    temperature: float | None = 0.2,
    max_tokens: int | None = 2048,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    on_delta: Any | None = None,
) -> dict[str, Any]:
    """Stream chat completions when possible; fall back to non-stream on failure.

    ``on_delta`` may be an async callable receiving text chunks.
    Always returns a full assistant message dict (with tool_calls if any).
    """
    settings = get_settings()
    if not settings.llm_stream:
        return await chat_completion(
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
            tool_choice=tool_choice,
        )

    root = base_url.rstrip("/")
    url = f"{root}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    temp = _resolve_temperature(temperature)
    safe_messages = sanitize_messages_for_api(messages)
    payload: dict[str, Any] = {
        "model": model,
        "messages": safe_messages,
        "stream": True,
    }
    if temp is not None:
        payload["temperature"] = temp
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice or "auto"

    content_parts: list[str] = []
    tool_acc: dict[int, dict[str, Any]] = {}
    finish_reason = ""
    saw_done = False
    usage_prompt = 0
    usage_completion = 0

    try:
        async with httpx.AsyncClient(timeout=settings.llm_timeout_sec) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as response:
                if response.status_code >= 400:
                    # fall back
                    return await chat_completion(
                        base_url=base_url,
                        api_key=api_key,
                        model=model,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tools=tools,
                        tool_choice=tool_choice,
                    )
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    if line.startswith("data:"):
                        data_str = line[5:].strip()
                    else:
                        continue
                    if data_str == "[DONE]":
                        saw_done = True
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(chunk.get("usage"), dict):
                        usage_prompt = int(chunk["usage"].get("prompt_tokens") or 0)
                        usage_completion = int(chunk["usage"].get("completion_tokens") or 0)
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    fr = choices[0].get("finish_reason")
                    if fr:
                        finish_reason = fr
                    piece = delta.get("content")
                    if piece:
                        content_parts.append(str(piece))
                        if on_delta:
                            maybe = on_delta(str(piece))
                            if hasattr(maybe, "__await__"):
                                await maybe
                    for tc in delta.get("tool_calls") or []:
                        idx = int(tc.get("index") or 0)
                        slot = tool_acc.setdefault(
                            idx,
                            {
                                "id": "",
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            },
                        )
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["function"]["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += str(fn["arguments"])
    except Exception:
        if content_parts or tool_acc:
            raise LLMError("流式连接中断，已停止本轮，避免重复生成或工具执行。请继续对话或重试。")
        return await chat_completion(
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
            tool_choice=tool_choice,
        )

    if (content_parts or tool_acc) and not finish_reason and not saw_done:
        raise LLMError("流式响应缺少结束标记，已停止，避免把不完整内容当作完成。")

    from backend.runtime.metrics import observe_tokens

    observe_tokens(usage_prompt, usage_completion)

    message: dict[str, Any] = {
        "role": "assistant",
        "content": "".join(content_parts) or None,
    }
    if tool_acc:
        message["tool_calls"] = [tool_acc[i] for i in sorted(tool_acc)]
    if finish_reason:
        message["_finish_reason"] = finish_reason
    message = normalize_assistant_message(message)

    # Stream succeeded with empty / broken tool payload → retry non-stream once.
    if assistant_turn_is_empty(message) or (
        str(message.get("_finish_reason") or "") == "tool_calls"
        and not (message.get("tool_calls") or [])
    ):
        return await chat_completion(
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
            tool_choice=tool_choice,
        )
    return message
