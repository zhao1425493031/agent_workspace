from datetime import datetime

from backend.runtime.context import maybe_compress_messages
from backend.runtime.scheduler import cron_matches


def test_compress_long_history():
    msgs = [{"role": "system", "content": "sys"}]
    for i in range(40):
        msgs.append({"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}" * 20})
    out = maybe_compress_messages(msgs)
    assert len(out) < len(msgs)
    assert any("上下文自动摘要" in str(m.get("content")) for m in out)


def test_cron_hourly():
    when = datetime(2026, 5, 1, 10, 0)
    assert cron_matches("0 * * * *", when)
    assert not cron_matches("30 * * * *", when)
