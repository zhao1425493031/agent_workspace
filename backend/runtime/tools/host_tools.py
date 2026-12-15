from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from backend.core.crypto import decrypt_secret
from backend.db.session import session_scope
from backend.models.connectors import HostTarget
from backend.runtime.host_checks import resolve_checks
from backend.runtime.metrics import incr
from backend.runtime.ssh_runner import host_dict, run_ssh_command


async def _get_host(host_id: str | None, host_name: str | None) -> HostTarget:
    async with session_scope() as session:
        row = None
        if host_id:
            row = await session.get(HostTarget, host_id)
        elif host_name:
            row = (
                await session.execute(select(HostTarget).where(HostTarget.name == host_name))
            ).scalar_one_or_none()
        if row is None:
            raise ValueError("主机不存在")
        if not row.enabled:
            raise ValueError("主机已禁用")
        session.expunge(row)
        return row


async def probe_host(row: HostTarget, checks: list[str] | None = None) -> dict[str, Any]:
    try:
        allow = json.loads(row.check_allowlist_json or "[]")
    except json.JSONDecodeError:
        allow = []
    allowed_keys = set(allow) if allow else set(resolve_checks(None).keys())
    if checks:
        allow = [c for c in checks if c in allowed_keys]
    cmds = resolve_checks(allow if isinstance(allow, list) else None)
    secret = decrypt_secret(row.secret_encrypted) if row.secret_encrypted else ""
    results: dict[str, Any] = {}
    overall_ok = True
    for name, cmd in cmds.items():
        ok, out = await run_ssh_command(
            host=row.host,
            port=row.port,
            username=row.username,
            auth_type=row.auth_type,
            secret=secret,
            command=cmd,
        )
        results[name] = {"ok": ok, "output": out[:2000]}
        if not ok:
            overall_ok = False
    payload = {
        "ok": overall_ok,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checks": results,
    }
    async with session_scope() as session:
        db_row = await session.get(HostTarget, row.id)
        if db_row:
            db_row.last_status_json = json.dumps(payload, ensure_ascii=False)
            db_row.last_checked_at = datetime.now(timezone.utc)
    return payload


async def host_status(task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    del task_id
    try:
        row = await _get_host(args.get("host_id"), args.get("host_name"))
        checks = args.get("checks")
        if isinstance(checks, str):
            checks = [x.strip() for x in checks.split(",") if x.strip()]
        if not isinstance(checks, list):
            checks = None
        payload = await probe_host(row, checks)
        incr("tool.host_status")
        if not payload.get("ok"):
            incr("tool.host_status_fail")
        lines = [f"主机 {row.name} ({row.username}@{row.host}:{row.port})"]
        lines.append(f"总体：{'正常' if payload.get('ok') else '异常'}")
        for name, item in (payload.get("checks") or {}).items():
            mark = "OK" if item.get("ok") else "FAIL"
            lines.append(f"[{mark}] {name}\n{item.get('output')}")
        return True, "\n\n".join(lines)
    except Exception as exc:  # noqa: BLE001
        incr("tool.host_status_fail")
        return False, str(exc)


async def list_hosts_brief() -> list[dict[str, Any]]:
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(HostTarget).where(HostTarget.enabled.is_(True)).order_by(HostTarget.name)
            )
        ).scalars().all()
        return [host_dict(r) for r in rows]
