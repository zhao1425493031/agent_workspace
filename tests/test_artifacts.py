import pytest

from backend.runtime.artifacts import normalize_artifact_name


def test_normalize_relative_path():
    assert normalize_artifact_name("pages/index.html") == "pages/index.html"
    assert normalize_artifact_name(r"reports\\final.md") == "reports/final.md"


def test_reject_parent():
    with pytest.raises(ValueError):
        normalize_artifact_name("../secret.txt")


def test_reject_absolute():
    with pytest.raises(ValueError):
        normalize_artifact_name("/etc/passwd")
