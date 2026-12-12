"""URL 安全与 SSRF 防护测试。"""

from __future__ import annotations

import pytest

from app.security.url_guard import (
    UnsafeUrlError,
    check_url,
    normalize_url,
    origin_of,
    same_site,
)


def test_normalize_url_adds_scheme_and_strips_fragment():
    assert normalize_url("example.com/book/1#x") == "https://example.com/book/1"
    assert normalize_url("http://example.com:80/a") == "http://example.com/a"
    assert normalize_url("https://example.com:443/a") == "https://example.com/a"


@pytest.mark.parametrize(
    "url, reason_part",
    [
        ("ftp://example.com/a", "http/https"),
        ("javascript:alert(1)", "http/https"),
        ("http://user:pass@example.com/", "用户名"),
        ("http://127.0.0.1:8000/", "内网"),
        ("http://localhost/", "本机"),
        ("http://169.254.169.254/latest/meta-data", "本机"),
        ("http://10.0.0.8/", "内网"),
        ("http://192.168.1.2/", "内网"),
        ("http://[::1]/", "内网"),
    ],
)
def test_blocked_urls(url, reason_part):
    result = check_url(url)
    assert result.allowed is False
    assert reason_part in result.reason


def test_test_mode_only_allows_whitelisted_local_host():
    blocked = check_url("http://127.0.0.1:18080/")
    assert not blocked.allowed
    allowed = check_url(
        "http://127.0.0.1:18080/",
        test_mode=True,
        allowed_test_hosts=["127.0.0.1:18080"],
    )
    assert allowed.allowed
    assert allowed.is_local_test
    other_port = check_url(
        "http://127.0.0.1:9999/",
        test_mode=True,
        allowed_test_hosts=["127.0.0.1:18080"],
    )
    assert not other_port.allowed


def test_public_url_allowed():
    result = check_url("https://example.com/book/1")
    assert result.allowed
    assert not result.is_local_test


def test_origin_and_same_site():
    assert origin_of("http://127.0.0.1:18080/book/1") == "http://127.0.0.1:18080"
    assert same_site("https://www.example.com/a", "https://example.com/b")
    assert not same_site("https://example.com/a", "https://other.com/b")


def test_assert_style_raises():
    with pytest.raises(UnsafeUrlError):
        normalize_url("not a url at all")
