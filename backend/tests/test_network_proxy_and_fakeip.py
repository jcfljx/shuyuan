"""网络代理兼容、TUN Fake-IP 豁免与 SSRF 安全红线测试。"""

from __future__ import annotations

import socket

import httpx
import pytest

from app.core.config import Settings
from app.crawler.http_client import FetchPolicy, HttpFetcher, detect_active_proxy
from app.security.url_guard import check_url


def _fake_addrinfo(ip: str):
    def _fn(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, int(port or 80)))]

    return _fn


def test_fake_ip_domain_allowed_only_when_enabled_and_blocks_literals(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _fake_addrinfo("198.18.0.183"))

    # 默认 allow_fake_ip=False 时拦截并给出清晰 Fake-IP 引导
    blocked = check_url("https://i.shubaoju.cc/")
    assert not blocked.allowed
    assert "Fake-IP" in blocked.reason

    # 开启 allow_fake_ip=True 时对公网域名放行
    allowed = check_url("https://i.shubaoju.cc/", allow_fake_ip=True)
    assert allowed.allowed

    # 安全红线：直接输入字面量 198.18.0.1 即使开启 allow_fake_ip 也必须拦截
    literal = check_url("http://198.18.0.1/", allow_fake_ip=True)
    assert not literal.allowed


@pytest.mark.parametrize(
    "url, resolved_ip",
    [
        ("http://127.0.0.1/", "127.0.0.1"),
        ("http://10.0.0.5/", "10.0.0.5"),
        ("http://192.168.1.1/", "192.168.1.1"),
        ("http://169.254.169.254/latest/meta-data", "169.254.169.254"),
        ("https://evil-rebind.example/", "192.168.0.10"),
        ("https://evil-loopback.example/", "127.0.0.1"),
    ],
)
def test_real_private_ips_always_blocked_even_with_fake_ip_and_proxy_mode(monkeypatch, url, resolved_ip):
    monkeypatch.setattr(socket, "getaddrinfo", _fake_addrinfo(resolved_ip))
    res = check_url(url, allow_fake_ip=True, proxy_mode=True)
    assert not res.allowed


@pytest.mark.parametrize("url", ["http://router.local/", "http://service.internal/", "http://intranet/"])
def test_local_domain_suffixes_always_blocked_even_in_proxy_mode(url):
    res = check_url(url, allow_fake_ip=True, proxy_mode=True)
    assert not res.allowed


def test_dns_transient_failure_retries_and_succeeds(monkeypatch):
    attempts = 0

    def flaky_dns(host, port, *args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise socket.gaierror(11001, "getaddrinfo failed")
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", flaky_dns)
    res = check_url("https://example.com/")
    assert res.allowed
    assert attempts == 2


def test_dns_failure_allowed_for_public_domain_in_proxy_mode(monkeypatch):
    def always_fail(host, port, *args, **kwargs):
        raise socket.gaierror(11001, "getaddrinfo failed")

    monkeypatch.setattr(socket, "getaddrinfo", always_fail)
    direct = check_url("https://overseas.example/", proxy_mode=False)
    assert not direct.allowed and "域名解析失败" in direct.reason

    proxied = check_url("https://overseas.example/", proxy_mode=True)
    assert proxied.allowed


def test_detect_active_proxy_reads_system_proxy_and_disables_in_test_mode(monkeypatch):
    import urllib.request

    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"http": "127.0.0.1:7890", "https": "127.0.0.1:7890"})
    assert detect_active_proxy(use_system_proxy=True, test_mode=False) == "http://127.0.0.1:7890"
    assert detect_active_proxy(use_system_proxy=False, test_mode=False) == ""
    assert detect_active_proxy(use_system_proxy=True, test_mode=True) == ""
    assert detect_active_proxy(proxy_url="socks5://127.0.0.1:1080", test_mode=False) == "socks5://127.0.0.1:1080"


@pytest.mark.asyncio
async def test_connect_error_and_proxy_error_messages_are_clear(monkeypatch):
    fetcher = HttpFetcher(Settings(max_retries=0), FetchPolicy(allow_fake_ip_proxy=True))
    monkeypatch.setattr(fetcher, "_check_policy", lambda u: None)

    async def raise_connect(*args, **kwargs):
        raise httpx.ConnectError("connection reset by peer")

    monkeypatch.setattr(fetcher, "_request_once", raise_connect)
    res1 = await fetcher.fetch("https://overseas.example/", allow_browser_fallback=False)
    assert not res1.ok and "ConnectError" in res1.error and "HAR" in res1.error

    async def raise_proxy(*args, **kwargs):
        raise httpx.ProxyError("proxy refused")

    monkeypatch.setattr(fetcher, "_request_once", raise_proxy)
    res2 = await fetcher.fetch("https://overseas.example/", allow_browser_fallback=False)
    assert not res2.ok and "代理连接失败" in res2.error
