"""SSRF 防护与 URL 合法性校验。

规则：
1. 只允许 http/https；
2. 解析域名（含每一跳重定向）后，禁止回环、内网、链路本地、保留地址、
   云厂商元数据地址；
3. 默认拒绝 localhost / .local / 无点主机名；
4. 仅当显式开启隔离测试模式，且主机在 allowed_test_hosts 白名单中时，
   才允许访问本地样例站。测试模式不会降低生产模式的防护。
"""

from __future__ import annotations

import ipaddress
import re
import socket
import time
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

ALLOWED_SCHEMES = {"http", "https"}
BLOCKED_HOSTNAMES = {
    "localhost",
    "metadata.google.internal",
    "metadata",
    "instance-data",
}
_LOCAL_HOST_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home.arpa")
# 代理软件 TUN Fake-IP 常用段（RFC 2544 基准测试网段，非真实局域网/回环地址）
_FAKE_IP_NETWORK = ipaddress.ip_network("198.18.0.0/15")
# 常见云元数据 IP
BLOCKED_IPS_EXACT = {
    "169.254.169.254",
    "169.254.170.2",
    "100.100.100.200",
    "fd00:ec2::254",
}
MAX_URL_LENGTH = 4096


class UnsafeUrlError(ValueError):
    """URL 不安全或不合法。"""


@dataclass
class UrlCheck:
    url: str
    allowed: bool
    reason: str = ""
    resolved_ips: tuple[str, ...] = ()
    is_local_test: bool = False


def normalize_url(url: str, *, keep_fragment: bool = False) -> str:
    """补全协议、去掉 fragment、限制长度。"""
    url = (url or "").strip()
    if not url:
        raise UnsafeUrlError("网址不能为空")
    if len(url) > MAX_URL_LENGTH:
        raise UnsafeUrlError("网址过长")
    scheme_match = re.match(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):", url)
    if scheme_match and "://" not in url:
        scheme = scheme_match.group(1).lower()
        if scheme not in ALLOWED_SCHEMES:
            raise UnsafeUrlError(f"只允许 http/https 协议，收到 {scheme or '未知'}")
    if "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeUrlError(f"只允许 http/https 协议，收到 {scheme or '未知'}")
    if not parts.hostname:
        raise UnsafeUrlError("网址缺少域名")
    if parts.username or parts.password:
        raise UnsafeUrlError("网址中不允许包含用户名或密码")
    host = parts.hostname.lower()
    if host in BLOCKED_HOSTNAMES:
        raise UnsafeUrlError("禁止访问本机/元数据主机名")
    if " " in host or not re.fullmatch(r"[a-z0-9._\-\[\]:]+", host, re.I):
        raise UnsafeUrlError("域名包含非法字符")
    try:
        _ = parts.port  # 触发非法端口校验
    except ValueError as exc:
        raise UnsafeUrlError("端口不合法") from exc
    netloc = parts.netloc
    # 默认端口去掉，便于比较
    if (scheme == "http" and parts.port == 80) or (scheme == "https" and parts.port == 443):
        netloc = host
    path = parts.path or "/"
    fragment = parts.fragment if keep_fragment and parts.fragment.startswith(('/', '!/')) else ''
    return urlunsplit((scheme, netloc, path, parts.query, fragment))


def _is_ip_literal(host: str) -> bool:
    cleaned = (host or "").strip("[]")
    if not cleaned:
        return False
    try:
        ipaddress.ip_address(cleaned)
        return True
    except ValueError:
        return False


def _is_public_domain_name(host: str) -> bool:
    """判断主机名是否为形式合法的公网域名（非字面量 IP、非无点主机、非局域网后缀）。"""
    host = (host or "").strip().lower().rstrip(".")
    if not host or "." not in host:
        return False
    if _is_ip_literal(host):
        return False
    if host in BLOCKED_HOSTNAMES or any(host.endswith(suf) for suf in _LOCAL_HOST_SUFFIXES):
        return False
    return True


def _is_fake_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return isinstance(ip, ipaddress.IPv4Address) and ip in _FAKE_IP_NETWORK


def _is_blocked_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_fake_ip: bool = False,
) -> bool:
    if str(ip) in BLOCKED_IPS_EXACT:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if allow_fake_ip and isinstance(ip, ipaddress.IPv4Address) and ip in _FAKE_IP_NETWORK:
        return False
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _resolve(host: str, port: int | None, *, retries: int = 1) -> tuple[str, ...]:
    last_exc: Exception | None = None
    for attempt in range(max(0, retries) + 1):
        try:
            infos = socket.getaddrinfo(host, port or 80, proto=socket.IPPROTO_TCP)
            ips: list[str] = []
            for info in infos:
                ip = info[4][0]
                if ip not in ips:
                    ips.append(ip)
            return tuple(ips)
        except socket.gaierror as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.25)
    raise UnsafeUrlError(
        f"域名解析失败: {host}（请检查网址拼写、本机网络或代理 DNS 状态）"
    ) from last_exc


def _host_port(parts) -> str:
    host = (parts.hostname or "").lower()
    port = parts.port
    return f"{host}:{port}" if port else host


def check_url(
    url: str,
    *,
    allow_private: bool = False,
    test_mode: bool = False,
    allowed_test_hosts: list[str] | None = None,
    allow_fake_ip: bool = False,
    proxy_mode: bool = False,
) -> UrlCheck:
    """检查 URL 是否允许访问。

    - allow_private 仅供单元测试内部使用，不暴露给 API；
    - allow_fake_ip 仅对公网域名兼容代理 TUN Fake-IP（198.18.0.0/15），绝不放行直接 IP 或真实内网；
    - proxy_mode 为 True 时，若本地直连 DNS 暂时无法解析公网域名，允许交由系统代理代为解析。
    """
    try:
        normalized = normalize_url(url)
    except UnsafeUrlError as exc:
        return UrlCheck(url=url, allowed=False, reason=str(exc))
    parts = urlsplit(normalized)
    host = (parts.hostname or "").lower()
    host_port = _host_port(parts)
    allowed_hosts = {h.lower() for h in (allowed_test_hosts or [])}

    test_allowed = bool(test_mode and (host_port in allowed_hosts or host in allowed_hosts))
    is_public_domain = _is_public_domain_name(host)

    # 明确阻止本地局域网后缀（.local / .internal / .lan）与无点内网主机名
    if not (test_allowed or allow_private) and not _is_ip_literal(host) and not is_public_domain:
        return UrlCheck(
            url=normalized,
            allowed=False,
            reason="禁止访问本机或局域网域名（SSRF 防护）",
        )

    # 字面量 IP 永不享受 Fake-IP 豁免，防止直接输入 http://198.18.0.1/
    effective_allow_fake_ip = bool(allow_fake_ip and is_public_domain)

    try:
        ips = _resolve(host, parts.port, retries=0 if _is_ip_literal(host) else 1)
    except UnsafeUrlError as exc:
        if proxy_mode and is_public_domain:
            return UrlCheck(
                url=normalized,
                allowed=True,
                reason="本地 DNS 未解析到地址，已交由系统代理代为解析公网域名",
                resolved_ips=(),
            )
        return UrlCheck(url=normalized, allowed=False, reason=str(exc))

    parsed_ips = [ipaddress.ip_address(ip) for ip in ips]
    is_private = any(_is_blocked_ip(ip, allow_fake_ip=effective_allow_fake_ip) for ip in parsed_ips)
    if is_private and not (test_allowed or allow_private):
        if is_public_domain and parsed_ips and all(_is_fake_ip(ip) for ip in parsed_ips):
            return UrlCheck(
                url=normalized,
                allowed=False,
                reason=(
                    f"目标域名解析为代理软件 Fake-IP 虚拟地址（{ips[0]}）；"
                    "请在设置中开启「兼容代理 TUN / Fake-IP」，或将代理 DNS 切换为真实 IP（Redir-Host）模式"
                ),
                resolved_ips=ips,
            )
        return UrlCheck(
            url=normalized,
            allowed=False,
            reason="目标解析到本机/内网/保留地址，已按 SSRF 防护策略阻止",
            resolved_ips=ips,
        )
    if is_private and test_allowed:
        return UrlCheck(
            url=normalized,
            allowed=True,
            reason="隔离测试模式，允许访问本地测试样例站",
            resolved_ips=ips,
            is_local_test=True,
        )
    return UrlCheck(url=normalized, allowed=True, reason="", resolved_ips=ips)


def assert_safe_url(
    url: str,
    *,
    allow_private: bool = False,
    test_mode: bool = False,
    allowed_test_hosts: list[str] | None = None,
) -> UrlCheck:
    result = check_url(
        url,
        allow_private=allow_private,
        test_mode=test_mode,
        allowed_test_hosts=allowed_test_hosts,
    )
    if not result.allowed:
        raise UnsafeUrlError(result.reason)
    return result


def origin_of(url: str) -> str:
    parts = urlsplit(normalize_url(url))
    return f"{parts.scheme}://{parts.netloc}"


def same_site(a: str, b: str) -> bool:
    """粗略判断两个 URL 是否属于同一站点（忽略 www 前缀与端口）。"""
    try:
        pa, pb = urlsplit(normalize_url(a)), urlsplit(normalize_url(b))
    except UnsafeUrlError:
        return False

    def _base(host: str) -> str:
        host = host.lower()
        return host[4:] if host.startswith("www.") else host

    return _base(pa.hostname or "") == _base(pb.hostname or "")
