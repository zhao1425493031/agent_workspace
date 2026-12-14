from backend.runtime.delivery import (
    forced_delivery_prompt,
    infer_delivery_kind,
    is_incomplete_turn,
    is_qa_style_task,
)


def test_infer_delivery_kind_page():
    assert infer_delivery_kind("做一个公司官网主页") == "page"


def test_infer_delivery_kind_doc():
    assert infer_delivery_kind("调研 FastAPI 最佳实践并写报告") == "doc"


def test_infer_delivery_kind_code():
    assert infer_delivery_kind("写一个 python 脚本处理 CSV") == "code"


def test_incomplete_strong_handoff():
    assert is_incomplete_turn("现在交给 Developer Agent 继续", task_hint="调研报告")


def test_incomplete_not_triggered_by_casual_future():
    text = (
        "以下是完整调研结论：\n\n"
        + ("要点一。\n" * 40)
        + "\n综上，建议采用方案 A。"
    )
    assert not is_incomplete_turn(text, task_hint="调研 FastAPI")


def test_incomplete_false_when_structured_artifact():
    assert not is_incomplete_turn(
        "我将继续优化",
        artifact_names=["pages/index.html"],
        task_hint="做网页",
    )


def test_forced_prompt_by_kind():
    assert "pages/index.html" in forced_delivery_prompt("x", "page")
    assert "reports/final.md" in forced_delivery_prompt("x", "doc")
    assert "src/main.py" in forced_delivery_prompt("x", "code")


def test_qa_style_weather_task():
    assert is_qa_style_task("明天东京的天气怎么样")
    assert not is_qa_style_task("做一个 IT 公司官网主页")


def test_qa_weather_answer_is_complete():
    answer = (
        "根据检索，东京明天（12月15日）多云转晴，最高约 12℃，最低约 5℃，"
        "降水概率较低。出行建议携带薄外套。"
    )
    assert not is_incomplete_turn(answer, task_hint="明天东京的天气怎么样")
