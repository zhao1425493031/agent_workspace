from backend.runtime.acceptance import (
    format_issues,
    is_html_entry_page,
    is_html_fragment,
    issue,
    validate_content,
)


def test_issue_shape():
    row = issue("missing_file", "缺文件", "调用 write_file", ["a.md"])
    assert row["code"] == "missing_file"
    assert row["fix_hint"].startswith("调用")
    assert row["files"] == ["a.md"]


def test_format_issues_includes_hint():
    text = format_issues([issue("missing_file", "未生成 .md", "write_file 写入 *.md")])
    assert "[missing_file]" in text
    assert "write_file" in text
    assert "未通过交付验收" not in text


def test_validate_empty_file():
    err = validate_content("x.py", "   ")
    assert err is not None
    assert err["code"] == "empty_file"


def test_html_partials_skip_full_document_check():
    assert is_html_fragment("partials/hero.html")
    assert is_html_fragment("components/about.html")
    assert is_html_fragment("_header.html")
    assert not is_html_fragment("index.html")
    assert is_html_entry_page("index.html")
    assert is_html_entry_page("home.html")
    assert is_html_entry_page("pages/index.html")
    assert not is_html_entry_page("partials/hero.html")
    assert validate_content("partials/hero.html", "<section class='hero'>Hi</section>") is None
    assert validate_content("partials/about.html", "<div>about</div>") is None
    assert validate_content("page.html", "<section>no shell</section>") is not None
    assert validate_content("index.html", "<html><body>ok</body></html>") is None
