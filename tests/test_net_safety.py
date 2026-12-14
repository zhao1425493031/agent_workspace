import pytest

from backend.runtime.net_safety import assert_public_http_url


def test_blocks_localhost():
    with pytest.raises(ValueError, match="本地|内网|保留"):
        assert_public_http_url("http://127.0.0.1/secret")


def test_blocks_private():
    with pytest.raises(ValueError, match="内网|保留|本地"):
        assert_public_http_url("http://192.168.1.1/")


def test_blocks_metadata():
    with pytest.raises(ValueError, match="本地|元数据|内网|保留"):
        assert_public_http_url("http://169.254.169.254/latest/meta-data")


def test_rejects_non_http():
    with pytest.raises(ValueError, match="http"):
        assert_public_http_url("ftp://example.com/a")


def test_allows_public_literal_if_not_private():
    # 8.8.8.8 is public DNS — should not raise
    assert_public_http_url("https://8.8.8.8/")
