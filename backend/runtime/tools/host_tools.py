from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from backend.core.crypto import decrypt_secret
from backend.db.session import session_scope
from backend.models.connectors import HostTarget
from backend.runtime.host_checks import resolve_checks
from backend.runtime.metrics import incr
from backend.runtime.probe_parse import build_summary, parse_check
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
        parsed = parse_check(name, ok, out)
        results[name] = parsed
        if not ok or parsed.get("level") == "error":
            overall_ok = False
    summary = build_summary(results)
    # overall_ok false if warn-only? keep connectivity+error as fail; warn still ok=True for list
    if summary.get("level") == "error":
        overall_ok = False
    payload = {
        "ok": overall_ok,
        "level": summary.get("level") or ("ok" if overall_ok else "error"),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "checks": results,
        "host": {
            "id": row.id,
            "name": row.name,
            "host": row.host,
            "port": row.port,
            "username": row.username,
        },
    }
    async with session_scope() as session:
        db_row = await session.get(HostTarget, row.id)
        if db_row:
            db_row.last_status_json = json.dumps(payload, ensure_ascii=False)
            db_row.last_checked_at = datetime.now(timezone.utc)
        try:
            import uuid as _uuid

            from backend.models.workspace import HostProbeHistory

            session.add(
                HostProbeHistory(
                    id=str(_uuid.uuid4()),
                    host_id=row.id,
                    level=str(payload.get("level") or "ok"),
                    summary=str(payload.get("summary") or "")[:2000],
                    payload_json=json.dumps(payload, ensure_ascii=False)[:20000],
                    created_at=datetime.now(timezone.utc),
                )
            )
        except Exception:  # noqa: BLE001
            pass
    return payload


async def probe_hosts_batch(
    *,
    host_ids: list[str] | None = None,
    concurrency: int = 4,
    only_enabled: bool = True,
) -> dict[str, Any]:
    async with session_scope() as session:
        q = select(HostTarget)
        if only_enabled:
            q = q.where(HostTarget.enabled.is_(True))
        rows = (await session.execute(q.order_by(HostTarget.name))).scalars().all()
        if host_ids:
            wanted = set(host_ids)
            rows = [r for r in rows if r.id in wanted]
        for r in rows:
            session.expunge(r)

    sem = asyncio.Semaphore(max(1, min(int(concurrency or 4), 10)))
    results: list[dict[str, Any]] = []

    async def _one(row: HostTarget) -> None:
        async with sem:
            try:
                payload = await probe_host(row)
                results.append(
                    {
                        "id": row.id,
                        "name": row.name,
                        "ok": payload.get("ok"),
                        "level": payload.get("level"),
                        "summary": payload.get("summary"),
                        "checked_at": payload.get("checked_at"),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                results.append(
                    {
                        "id": row.id,
                        "name": row.name,
                        "ok": False,
                        "level": "error",
                        "summary": {"level": "error", "headline": str(exc)},
                        "error": str(exc),
                    }
                )

    await asyncio.gather(*[_one(r) for r in rows])
    ok_n = sum(1 for r in results if r.get("level") == "ok")
    warn_n = sum(1 for r in results if r.get("level") == "warn")
    err_n = sum(1 for r in results if r.get("level") == "error")
    return {
        "total": len(results),
        "ok": ok_n,
        "warn": warn_n,
        "error": err_n,
        "items": results,
    }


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
        summary = payload.get("summary") or {}
        lines = [
            f"主机 {row.name} ({row.username}@{row.host}:{row.port})",
            f"总体：{summary.get('headline') or ('正常' if payload.get('ok') else '异常')} [{payload.get('level')}]",
        ]
        for name, item in (payload.get("checks") or {}).items():
            mark = str(item.get("level") or ("OK" if item.get("ok") else "FAIL")).upper()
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


def host_fleet_stats(items: list[dict[str, Any]]) -> dict[str, int]:
    ok = warn = error = unchecked = 0
    for h in items:
        if not h.get("enabled", True):
            continue
        st = h.get("last_status") or {}
        if not h.get("last_checked_at") and not st:
            unchecked += 1
            continue
        level = st.get("level") or (("ok" if st.get("ok") else "error") if st else None)
        if level == "ok":
            ok += 1
        elif level == "warn":
            warn += 1
        elif level == "error":
            error += 1
        else:
            unchecked += 1
    return {"ok": ok, "warn": warn, "error": error, "unchecked": unchecked, "total": ok + warn + error + unchecked}
