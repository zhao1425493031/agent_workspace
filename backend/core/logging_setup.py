"""Application logging: daily files, split every N MB."""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta
from logging.handlers import BaseRotatingHandler
from pathlib import Path
from typing import Any

_CONFIGURED = False


class DateAndSizeRotatingFileHandler(BaseRotatingHandler):
    """Rotate by calendar day; within a day, split when size exceeds maxBytes.

    Active file: ``{dir}/{prefix}-YYYY-MM-DD.log``
    Overflow: ``{prefix}-YYYY-MM-DD.1.log``, ``.2.log``, ...
    """

    def __init__(
        self,
        log_dir: str | Path,
        *,
        prefix: str = "agent",
        max_bytes: int = 10 * 1024 * 1024,
        backup_count: int = 20,
        encoding: str = "utf-8",
        retention_days: int = 14,
    ) -> None:
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.prefix = prefix
        self.max_bytes = max(0, int(max_bytes))
        self.backup_count = max(1, int(backup_count))
        self.retention_days = max(1, int(retention_days))
        self._current_date = self._today()
        filename = self._path_for(self._current_date)
        super().__init__(str(filename), mode="a", encoding=encoding, delay=False)
        self.namer = None
        self.rotator = None

    @staticmethod
    def _today() -> str:
        return datetime.now().strftime("%Y-%m-%d")

    def _path_for(self, date_str: str, index: int = 0) -> Path:
        if index <= 0:
            return self.log_dir / f"{self.prefix}-{date_str}.log"
        return self.log_dir / f"{self.prefix}-{date_str}.{index}.log"

    def _open_for_date(self, date_str: str) -> None:
        if self.stream:
            self.stream.close()
            self.stream = None  # type: ignore[assignment]
        self.baseFilename = str(self._path_for(date_str))
        self._current_date = date_str
        self.stream = self._open()

    def shouldRollover(self, record: logging.LogRecord) -> bool:  # noqa: N802
        today = self._today()
        if today != self._current_date:
            return True
        if self.max_bytes <= 0:
            return False
        if self.stream is None:
            self.stream = self._open()
        try:
            self.stream.seek(0, 2)
            if self.stream.tell() + len(f"{record.getMessage()}\n".encode(self.encoding or "utf-8")) >= self.max_bytes:
                return True
        except OSError:
            return False
        return False

    def doRollover(self) -> None:  # noqa: N802
        today = self._today()
        if today != self._current_date:
            self._open_for_date(today)
            self._purge_old_files()
            return

        if self.stream:
            self.stream.close()
            self.stream = None  # type: ignore[assignment]

        # Shift .N → .(N+1); active → .1
        for i in range(self.backup_count - 1, 0, -1):
            src = self._path_for(self._current_date, i)
            dst = self._path_for(self._current_date, i + 1)
            if src.exists():
                if dst.exists():
                    dst.unlink()
                src.rename(dst)
        active = self._path_for(self._current_date)
        first = self._path_for(self._current_date, 1)
        if active.exists():
            if first.exists():
                first.unlink()
            active.rename(first)

        self.baseFilename = str(active)
        self.stream = self._open()
        self._purge_old_files()

    def _purge_old_files(self) -> None:
        cutoff = datetime.now().date() - timedelta(days=self.retention_days)
        for path in self.log_dir.glob(f"{self.prefix}-*.log"):
            name = path.name
            # agent-YYYY-MM-DD.log or agent-YYYY-MM-DD.N.log
            try:
                stem = name[len(self.prefix) + 1 : -4]  # strip prefix- and .log
                date_part = stem.split(".", 1)[0]
                file_date = datetime.strptime(date_part, "%Y-%m-%d").date()
            except ValueError:
                continue
            if file_date < cutoff:
                try:
                    path.unlink()
                except OSError:
                    pass


def setup_logging(
    *,
    log_dir: str | Path | None = None,
    level: str = "INFO",
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 20,
    retention_days: int = 14,
    prefix: str = "agent",
    force: bool = False,
) -> Path:
    """Configure root + uvicorn loggers. Idempotent unless ``force=True``."""
    global _CONFIGURED
    if _CONFIGURED and not force:
        from backend.core.config import get_settings

        return Path(get_settings().log_dir)

    from backend.core.config import ROOT_DIR, get_settings

    settings = get_settings()
    directory = Path(log_dir or settings.log_dir)
    if not directory.is_absolute():
        directory = ROOT_DIR / directory
    directory.mkdir(parents=True, exist_ok=True)

    log_level = getattr(logging, str(level or settings.log_level).upper(), logging.INFO)
    max_b = int(max_bytes if max_bytes is not None else settings.log_max_bytes)
    backups = int(backup_count if backup_count is not None else settings.log_backup_count)
    retain = int(retention_days if retention_days is not None else settings.log_retention_days)

    fmt = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(log_level)

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(log_level)
    console.setFormatter(fmt)
    root.addHandler(console)

    file_handler = DateAndSizeRotatingFileHandler(
        directory,
        prefix=prefix,
        max_bytes=max_b,
        backup_count=backups,
        retention_days=retain,
    )
    file_handler.setLevel(log_level)
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
        lg.setLevel(log_level)

    # High-volume libraries: keep at WARNING unless root is DEBUG (avoids multi‑MB/hour SQL spam).
    noisy_level = logging.DEBUG if log_level <= logging.DEBUG else logging.WARNING
    for name in (
        "sqlalchemy",
        "sqlalchemy.engine",
        "sqlalchemy.pool",
        "sqlalchemy.orm",
        "httpx",
        "httpcore",
        "asyncio",
        "uvicorn.access",
    ):
        lg = logging.getLogger(name)
        lg.setLevel(noisy_level)

    _CONFIGURED = True
    logging.getLogger(__name__).info(
        "Logging ready → %s (daily rotate, max %s MB, keep %s days)",
        directory,
        max(1, max_b // (1024 * 1024)),
        retain,
    )
    return directory


def uvicorn_log_config() -> dict[str, Any]:
    """Route uvicorn logs to the root handlers configured by ``setup_logging``."""
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "loggers": {
            "uvicorn": {"level": "INFO", "handlers": [], "propagate": True},
            "uvicorn.error": {"level": "INFO", "handlers": [], "propagate": True},
            "uvicorn.access": {"level": "INFO", "handlers": [], "propagate": True},
        },
    }
