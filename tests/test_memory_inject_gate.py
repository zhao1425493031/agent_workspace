from backend.core.config import Settings
from backend.runtime.memory import should_inject_memory


def test_should_inject_skips_short_continuations():
    assert not should_inject_memory("继续", mode="task")
    assert not should_inject_memory("好的", mode="task")
    assert not should_inject_memory("重试", mode="task")
    assert not should_inject_memory("ok", mode="task")
    assert not should_inject_memory("你好", mode="chat")


def test_should_inject_allows_substantive_queries():
    assert should_inject_memory("对本仓库做一次 code review", mode="task")
    assert should_inject_memory("继续改 WonderChat 主页成完整可打开的 index.html", mode="task")


def test_inject_min_score_default():
    s = Settings(_env_file=None)
    assert s.memory_inject_min_score >= 0.3
