"""Parse raw host check outputs into UI-friendly structured metrics."""

from __future__ import annotations

import re
from typing import Any


def parse_check(name: str, ok: bool, output: str) -> dict[str, Any]:
    base: dict[str, Any] = {"ok": ok, "output": (output or "")[:2000]}
    if not ok:
        base["level"] = "error"
        return base
    parsers = {
        "uptime": _parse_uptime,
        "load": _parse_load,
        "disk": _parse_disk,
        "memory": _parse_memory,
        "docker": _parse_docker,
        "processes": _parse_processes,
    }
    fn = parsers.get(name)
    if fn:
        base.update(fn(output or ""))
    if "level" not in base:
        base["level"] = "ok"
    return base


def build_summary(checks: dict[str, Any]) -> dict[str, Any]:
    """Aggregate per-check metrics into a host summary for list views."""
    levels = [str(c.get("level") or ("ok" if c.get("ok") else "error")) for c in checks.values()]
    if any(l == "error" for l in levels):
        level = "error"
    elif any(l == "warn" for l in levels):
        level = "warn"
    else:
        level = "ok"

    load = checks.get("load") or checks.get("uptime") or {}
    disk = checks.get("disk") or {}
    mem = checks.get("memory") or {}
    up = checks.get("uptime") or {}

    disk_max = disk.get("max_used_pct")
    mem_pct = mem.get("used_pct")
    load1 = load.get("load1")
    if load1 is None:
        load1 = up.get("load1")

    headline_parts: list[str] = []
    if load1 is not None:
        headline_parts.append(f"负载 {load1}")
    if disk_max is not None:
        headline_parts.append(f"磁盘 {disk_max}%")
    if mem_pct is not None:
        headline_parts.append(f"内存 {mem_pct}%")
    if up.get("uptime_human"):
        headline_parts.append(up["uptime_human"])

    return {
        "level": level,
        "load1": load1,
        "disk_max_pct": disk_max,
        "memory_pct": mem_pct,
        "uptime_human": up.get("uptime_human"),
        "headline": " · ".join(headline_parts) if headline_parts else ("异常" if level == "error" else "正常"),
    }


def _parse_uptime(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    m = re.search(
        r"up\s+(?:(\d+)\s+days?,\s*)?(?:(\d+):(\d+)|(\d+)\s+min)",
        text,
        re.I,
    )
    if m:
        days = int(m.group(1) or 0)
        if m.group(2) is not None:
            hours, mins = int(m.group(2)), int(m.group(3))
        else:
            hours, mins = 0, int(m.group(4) or 0)
        out["uptime_days"] = days
        out["uptime_human"] = f"{days}天{hours}时" if days else f"{hours}时{mins}分"
    lm = re.search(r"load average[s]?:\s*([\d.]+)", text, re.I)
    if lm:
        out["load1"] = float(lm.group(1))
        if out["load1"] >= 8:
            out["level"] = "warn"
        if out["load1"] >= 16:
            out["level"] = "error"
    return out


def _parse_load(text: str) -> dict[str, Any]:
    # /proc/loadavg: 0.01 0.02 0.05 1/200 1234
    m = re.match(r"^\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)", text.strip())
    if m:
        load1, load5, load15 = float(m.group(1)), float(m.group(2)), float(m.group(3))
        level = "ok"
        if load1 >= 8:
            level = "warn"
        if load1 >= 16:
            level = "error"
        return {"load1": load1, "load5": load5, "load15": load15, "level": level}
    return _parse_uptime(text)


def _parse_disk(text: str) -> dict[str, Any]:
    mounts: list[dict[str, Any]] = []
    for line in text.splitlines():
        if not line or line.lower().startswith("filesystem") or "ファイル" in line:
            continue
        parts = line.split()
        if len(parts) < 6:
            continue
        use = parts[-2]
        mount = parts[-1]
        m = re.match(r"(\d+)%", use)
        if not m:
            continue
        # skip pseudo filesystems
        if mount.startswith("/dev") or mount.startswith("/run") or mount.startswith("/sys"):
            if mount not in {"/"}:
                continue
        pct = int(m.group(1))
        mounts.append(
            {
                "filesystem": parts[0],
                "size": parts[1],
                "used": parts[2],
                "avail": parts[3],
                "used_pct": pct,
                "mount": mount,
            }
        )
    # Prefer real roots; if empty keep all parsed
    real = [x for x in mounts if x["mount"] in {"/", "/home", "/var", "/data"} or not x["mount"].startswith("/")]
    use_list = real or mounts
    max_pct = max((x["used_pct"] for x in use_list), default=None)
    level = "ok"
    if max_pct is not None:
        if max_pct >= 85:
            level = "warn"
        if max_pct >= 95:
            level = "error"
    return {"mounts": mounts[:12], "max_used_pct": max_pct, "level": level}


def _parse_memory(text: str) -> dict[str, Any]:
    # free -m
    for line in text.splitlines():
        if line.lower().startswith("mem:") or line.startswith("Mem:"):
            parts = line.split()
            # Mem: total used free shared buff/cache available
            if len(parts) >= 3:
                try:
                    total = float(parts[1])
                    used = float(parts[2])
                    if total > 0:
                        pct = round(used / total * 100, 1)
                        level = "ok"
                        if pct >= 85:
                            level = "warn"
                        if pct >= 95:
                            level = "error"
                        return {
                            "total_mb": total,
                            "used_mb": used,
                            "used_pct": pct,
                            "level": level,
                        }
                except ValueError:
                    pass
    # vm_stat (mac) — rough
    page_size = 4096
    free_pages = None
    active = None
    for line in text.splitlines():
        if "page size of" in line:
            m = re.search(r"(\d+)", line)
            if m:
                page_size = int(m.group(1))
        if line.startswith("Pages free"):
            m = re.search(r"(\d+)", line)
            if m:
                free_pages = int(m.group(1))
        if line.startswith("Pages active"):
            m = re.search(r"(\d+)", line)
            if m:
                active = int(m.group(1))
    if free_pages is not None and active is not None:
        used = active * page_size / (1024 * 1024)
        free = free_pages * page_size / (1024 * 1024)
        total = used + free
        pct = round(used / total * 100, 1) if total else None
        return {"total_mb": round(total, 1), "used_mb": round(used, 1), "used_pct": pct, "level": "ok"}
    return {"level": "ok"}


def _parse_docker(text: str) -> dict[str, Any]:
    lines = [l for l in text.splitlines() if l.strip()]
    # header + rows
    count = max(0, len(lines) - 1) if lines else 0
    return {"container_rows": count, "level": "ok"}


def _parse_processes(text: str) -> dict[str, Any]:
    lines = [l for l in text.splitlines() if l.strip()]
    return {"process_rows": max(0, len(lines) - 1), "level": "ok"}
