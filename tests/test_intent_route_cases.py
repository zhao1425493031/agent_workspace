"""≥30 golden cases for heuristic chat/task routing (INTENT_ROUTE_LLM=false)."""

from backend.runtime.conversation import route_mode

CASES: list[tuple[str, str]] = [
    ("你好", "chat"),
    ("您好啊", "chat"),
    ("谢谢", "chat"),
    ("早上好", "chat"),
    ("hi", "chat"),
    ("hello", "chat"),
    ("什么是 HTTP", "chat"),
    ("解释一下 JWT", "chat"),
    ("如何制作一个网页？", "chat"),
    ("怎样改仓库里的登录？", "chat"),
    ("怎么做 code review", "chat"),
    ("请问列表和字典有什么区别", "chat"),
    ("告诉我 agent workspace 是什么", "chat"),
    ("一句话说明 host_status", "chat"),
    ("简单说下只读 SQL", "chat"),
    ("制作一个网页", "task"),
    ("生成一个登录页", "task"),
    ("创建一个 README", "task"),
    ("写一个 python 脚本", "task"),
    ("写一份调研报告", "task"),
    ("帮我写接口文档", "task"),
    ("开发一个仪表盘", "task"),
    ("修复登录 bug", "task"),
    ("重构鉴权模块", "task"),
    ("做一个公司官网", "task"),
    ("导出 CSV 结果", "task"),
    ("打包成 zip", "task"),
    ("保存为 md 文件", "task"),
    ("改仓库里的登录逻辑", "task"),
    ("改代码：补上空值检查", "task"),
    ("对本仓库做一次 code review", "task"),
    ("审阅 backend/runtime", "task"),
    ("更新 README", "task"),
    ("写 readme 并提交大纲", "task"),
    ("调研竞品并整理结论", "task"),
    ("implement a health check", "task"),
    ("fix the null pointer", "task"),
    ("review the auth module", "task"),
    ("build a static landing page", "task"),
]


def test_route_mode_golden_cases_count():
    assert len(CASES) >= 30


def test_route_mode_golden_cases():
    for text, expected in CASES:
        assert route_mode(text, "auto") == expected, text
