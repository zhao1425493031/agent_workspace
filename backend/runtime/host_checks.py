"""Fixed SSH probe commands — never arbitrary shell from the model."""

from __future__ import annotations

ALLOWED_HOST_CHECKS: dict[str, str] = {
    "uptime": "uptime",
    "disk": "df -h",
    "memory": "free -m 2>/dev/null || vm_stat 2>/dev/null || echo memory_unavailable",
    "load": "cat /proc/loadavg 2>/dev/null || uptime",
    "docker": "docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}' 2>/dev/null | head -n 30",
    "processes": "ps aux --sort=-%cpu 2>/dev/null | head -n 15 || ps -Ao pid,pcpu,pmem,comm | head -n 15",
}


def resolve_checks(allowlist: list[str] | None) -> dict[str, str]:
    if not allowlist:
        keys = ["uptime", "disk", "memory", "load"]
    else:
        keys = [k for k in allowlist if k in ALLOWED_HOST_CHECKS]
    return {k: ALLOWED_HOST_CHECKS[k] for k in keys}
