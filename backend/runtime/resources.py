from __future__ import annotations

from pathlib import Path

from backend.core.config import DATA_DIR


def collect_resources() -> dict:
    """Process + host resource snapshot. Falls back gracefully without psutil."""
    out: dict = {
        "process_cpu_percent": None,
        "process_rss_mb": None,
        "system_cpu_percent": None,
        "system_mem_percent": None,
        "system_mem_used_mb": None,
        "system_mem_total_mb": None,
        "disk_percent": None,
        "disk_used_gb": None,
        "disk_total_gb": None,
        "available": False,
    }
    try:
        import psutil  # type: ignore
    except ImportError:
        out["error"] = "psutil not installed"
        return out

    proc = psutil.Process()
    # First call may return 0.0; call twice lightly for a usable reading.
    proc.cpu_percent(interval=None)
    out["process_cpu_percent"] = round(proc.cpu_percent(interval=0.05), 1)
    rss = proc.memory_info().rss
    out["process_rss_mb"] = round(rss / (1024 * 1024), 1)
    out["system_cpu_percent"] = round(psutil.cpu_percent(interval=0.05), 1)
    vm = psutil.virtual_memory()
    out["system_mem_percent"] = round(vm.percent, 1)
    out["system_mem_used_mb"] = round(vm.used / (1024 * 1024), 1)
    out["system_mem_total_mb"] = round(vm.total / (1024 * 1024), 1)
    try:
        root = Path(DATA_DIR)
        root.mkdir(parents=True, exist_ok=True)
        disk = psutil.disk_usage(str(root))
        out["disk_percent"] = round(disk.percent, 1)
        out["disk_used_gb"] = round(disk.used / (1024**3), 2)
        out["disk_total_gb"] = round(disk.total / (1024**3), 2)
    except Exception:  # noqa: BLE001
        pass
    out["available"] = True
    return out
