from backend.runtime.agent_route import (
    CODE_REVIEW_AGENT,
    DOC_WRITER_AGENT,
    suggest_agent,
)


def test_suggest_code_review():
    assert suggest_agent("对本仓库做一次 code review", repo_id="x") == CODE_REVIEW_AGENT
    assert suggest_agent("请做代码审阅") == CODE_REVIEW_AGENT


def test_suggest_doc_writer():
    assert suggest_agent("更新本仓库 README") == DOC_WRITER_AGENT
    assert suggest_agent("写一份技术文档") == DOC_WRITER_AGENT


def test_suggest_none_for_generic():
    assert suggest_agent("你好") is None
    assert suggest_agent("解释一下 HTTP") is None
