from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx


async def mcp_list_tools(config: dict[str, Any]) -> tuple[bool, list[dict[str, Any]] | str]:
    transport = str(config.get("transport") or "http").lower()
    if transport == "stdio":
        return await _stdio_rpc(config, "tools/list", {})
    return await _http_rpc(config, "tools/list", {})


async def mcp_call_tool(
    config: dict[str, Any],
    *,
    remote_name: str,
    arguments: dict[str, Any],
) -> tuple[bool, str]:
    transport = str(config.get("transport") or "http").lower()
    params = {"name": remote_name, "arguments": arguments}
    if transport == "stdio":
        ok, result = await _stdio_rpc(config, "tools/call", params)
    else:
        ok, result = await _http_rpc(config, "tools/call", params)
    if not ok:
        return False, str(result)
    if isinstance(result, (dict, list)):
        return True, json.dumps(result, ensure_ascii=False)[:12000]
    return True, str(result)[:12000]


async def mcp_list_resources(config: dict[str, Any]) -> tuple[bool, Any]:
    transport = str(config.get("transport") or "http").lower()
    if transport == "stdio":
        return await _stdio_rpc(config, "resources/list", {})
    return await _http_rpc(config, "resources/list", {})


async def mcp_read_resource(config: dict[str, Any], uri: str) -> tuple[bool, str]:
    params = {"uri": uri}
    transport = str(config.get("transport") or "http").lower()
    if transport == "stdio":
        ok, result = await _stdio_rpc(config, "resources/read", params)
    else:
        ok, result = await _http_rpc(config, "resources/read", params)
    if not ok:
        return False, str(result)
    if isinstance(result, (dict, list)):
        return True, json.dumps(result, ensure_ascii=False)[:12000]
    return True, str(result)[:12000]


async def _http_rpc(
    config: dict[str, Any], method: str, params: dict[str, Any]
) -> tuple[bool, Any]:
    endpoint = str(config.get("url") or "").strip()
    if not endpoint:
        return False, "MCP 工具缺少 config.url"
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    headers = {"Content-Type": "application/json"}
    token = config.get("token")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(endpoint, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:  # noqa: BLE001
        return False, f"MCP HTTP 错误：{exc}"
    if isinstance(data, dict) and data.get("error"):
        return False, f"MCP 错误：{data['error']}"
    return True, data.get("result", data) if isinstance(data, dict) else data


async def _stdio_rpc(
    config: dict[str, Any], method: str, params: dict[str, Any]
) -> tuple[bool, Any]:
    command = str(config.get("command") or "").strip()
    if not command:
        return False, "MCP stdio 缺少 config.command"
    raw_args = config.get("args") or []
    if isinstance(raw_args, str):
        try:
            raw_args = json.loads(raw_args)
        except json.JSONDecodeError:
            raw_args = [raw_args]
    if not isinstance(raw_args, list):
        return False, "MCP stdio config.args 必须是数组"
    argv = [command, *[str(a) for a in raw_args]]
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    line = json.dumps(request, ensure_ascii=False) + "\n"

    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"MCP stdio 启动失败：{exc}"

    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(line.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=60.0)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        return False, "MCP stdio 超时"
    except Exception as exc:  # noqa: BLE001
        return False, f"MCP stdio 通信失败：{exc}"

    text = (stdout_b or b"").decode("utf-8", errors="replace").strip()
    err = (stderr_b or b"").decode("utf-8", errors="replace").strip()
    if not text:
        return False, f"MCP stdio 无输出" + (f"；stderr={err[:500]}" if err else "")
    # Take last non-empty JSON line
    data = None
    for candidate in reversed(text.splitlines()):
        candidate = candidate.strip()
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
            break
        except json.JSONDecodeError:
            continue
    if data is None:
        return False, f"MCP stdio 响应非 JSON：{text[:500]}"
    if isinstance(data, dict) and data.get("error"):
        return False, f"MCP 错误：{data['error']}"
    return True, data.get("result", data) if isinstance(data, dict) else data
