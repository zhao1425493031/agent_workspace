import logging
from datetime import datetime
from pathlib import Path

from backend.core.logging_setup import DateAndSizeRotatingFileHandler


def test_size_rollover_creates_numbered_file(tmp_path: Path):
    handler = DateAndSizeRotatingFileHandler(
        tmp_path,
        prefix="test",
        max_bytes=200,
        backup_count=5,
        retention_days=7,
    )
    logger = logging.getLogger("test.rotate.size")
    logger.handlers.clear()
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(handler)

    for i in range(40):
        logger.info("line-%s-%s", i, "x" * 40)

    handler.close()
    today = datetime.now().strftime("%Y-%m-%d")
    active = tmp_path / f"test-{today}.log"
    rotated = tmp_path / f"test-{today}.1.log"
    assert active.exists() or rotated.exists()
    assert any(tmp_path.glob(f"test-{today}*.log"))
    # After enough writes there should be at least one size split
    assert rotated.exists()


def test_date_path_naming(tmp_path: Path):
    handler = DateAndSizeRotatingFileHandler(tmp_path, prefix="agent", max_bytes=10_000_000)
    today = datetime.now().strftime("%Y-%m-%d")
    assert Path(handler.baseFilename).name == f"agent-{today}.log"
    handler.close()
