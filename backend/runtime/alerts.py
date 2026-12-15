from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx

from backend.core.config import get_settings
from backend.runtime.audit import write_audit
from backend.runtime.resources import collect_resources

logger = logging.getLogger(__name__)
_last_fire: dict[str, float] = {}


async def maybe_fire_resource_alerts() -> dict:
    settings = get_settings()
    resources = collect_resources()
    cpu = float(resources.get("cpu_percent") or 0)
    mem = float(resources.get("memory_percent") or 0)
    fired: list[str] = []
    webhook = (settings.alert_webhook_url or "").strip()
    now = datetime.now(timezone.utc).timestamp()

    async def _fire(kind: str, value: float, threshold: float) -> None:
        last = _last_fire.get(kind, 0)
        if now - last < 300:
            return
        _last_fire[kind] = now
        fired.append(kind)
        detail = f"{kind}={value:.1f} threshold={threshold:.1f}"
        await write_audit(
            action="alert.resource",
            actor="system",
            role="system",
            resource=kind,
            detail=detail,
        )
        if not webhook:
            return
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(
                    webhook,
                    json={
                        "kind": kind,
                        "value": value,
                        "threshold": threshold,
                        "at": datetime.now(timezone.utc).isoformat(),
                    },
                )
        except Exception:  # noqa: BLE001
            logger.exception("alert webhook failed")

    if cpu >= settings.alert_cpu_percent:
        await _fire("cpu", cpu, settings.alert_cpu_percent)
    if mem >= settings.alert_memory_percent:
        await _fire("memory", mem, settings.alert_memory_percent)
    return {"resources": resources, "fired": fired}


async def maybe_fire_host_alerts(probe_batch: dict | None = None) -> dict:
    """Fire webhook when any host probe reports error/warn."""
    settings = get_settings()
    webhook = (settings.alert_webhook_url or "").strip()
    fired: list[str] = []
    items = list(
        (probe_batch or {}).get("items")
        or (probe_batch or {}).get("results")
        or (probe_batch or {}).get("hosts")
        or []
    )
    bad = [x for x in items if str(x.get("level") or "") in {"error", "warn", "critical"}]
    if not bad:
        return {"fired": fired, "bad": 0}
    now = datetime.now(timezone.utc).timestamp()
    kind = "host_probe"
    last = _last_fire.get(kind, 0)
    if now - last < 300:
        return {"fired": fired, "bad": len(bad), "suppressed": True}
    _last_fire[kind] = now
    fired.append(kind)
    detail = f"hosts_bad={len(bad)} sample={bad[0].get('name')}:{bad[0].get('level')}"
    await write_audit(
        action="alert.host",
        actor="system",
        role="system",
        resource="hosts",
        detail=detail,
    )
    if webhook:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(
                    webhook,
                    json={
                        "kind": kind,
                        "bad_count": len(bad),
                        "hosts": bad[:20],
                        "at": datetime.now(timezone.utc).isoformat(),
                    },
                )
        except Exception:  # noqa: BLE001
            logger.exception("host alert webhook failed")
    return {"fired": fired, "bad": len(bad)}
