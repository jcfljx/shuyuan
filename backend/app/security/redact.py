"""敏感信息脱敏工具。

用于日志、HAR 导入、请求头导出前的统一处理。
原则：宁可多脱敏，也不能把 API Key / Cookie / Authorization 写入日志或导出文件。
"""

from __future__ import annotations

import re

_SENSITIVE_KEYS = (
    "api_key",
    "apikey",
    "api-key",
    "authorization",
    "cookie",
    "set-cookie",
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "password",
    "passwd",
    "session",
    "x-api-key",
)

_KEY_PATTERN = re.compile(
    r"(?i)\b(" + "|".join(re.escape(k) for k in _SENSITIVE_KEYS) + r")\b"
    r"(\s*[:=]\s*['\"]?)([^\s'\"&,;]{4,})"
)
_BEARER_PATTERN = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]{8,}")
_SK_PATTERN = re.compile(r"\b(sk-[A-Za-z0-9_\-]{10,})")
_LONG_SECRET_PATTERN = re.compile(r"\b([A-Za-z0-9_\-]{32,})\b")


def mask_secret(value: str, keep: int = 4) -> str:
    """掩码显示密钥，保留首尾少量字符。"""
    value = (value or "").strip()
    if not value:
        return ""
    if len(value) <= keep * 2:
        return "*" * len(value)
    return f"{value[:keep]}{'*' * (len(value) - keep * 2)}{value[-keep:]}"


def redact_text(text: str) -> str:
    """对任意文本做脱敏，适用于日志行。"""
    if not text:
        return text
    text = _KEY_PATTERN.sub(lambda m: f"{m.group(1)}{m.group(2)}{mask_secret(m.group(3))}", text)
    text = _BEARER_PATTERN.sub(lambda m: m.group(1) + "***", text)
    text = _SK_PATTERN.sub("sk-***", text)
    return text


def redact_headers(headers: dict[str, str]) -> dict[str, str]:
    """返回可安全展示/导出的请求头。"""
    out: dict[str, str] = {}
    for k, v in (headers or {}).items():
        if k.lower() in _SENSITIVE_KEYS:
            out[k] = "***"
        else:
            out[k] = redact_text(str(v))
    return out


def safe_export_headers(headers: dict[str, str]) -> dict[str, str]:
    """导出书源时只保留无认证信息的普通请求头。

    Legado 的 header 字段可能被用户配置为带 Cookie，我们不从抓取结果中
    携带任何敏感头，避免把用户凭据写进书源。
    """
    banned = {"cookie", "authorization", "set-cookie", "proxy-authorization", "x-api-key"}
    out: dict[str, str] = {}
    for k, v in (headers or {}).items():
        if k.lower() in banned:
            continue
        if k.lower() in {"content-length", "host", "connection"}:
            continue
        out[k] = str(v)
    return out


def redact_har(har: dict) -> dict:
    """HAR 导入前清洗：去掉 Cookie/Authorization 等字段。

    只做脱敏，不修改原有结构，返回新对象。
    """
    import copy

    har = copy.deepcopy(har)
    entries = har.get("log", {}).get("entries", []) if isinstance(har, dict) else []
    for entry in entries:
        request = entry.get("request", {})
        headers = request.get("headers", [])
        for h in headers:
            if str(h.get("name", "")).lower() in _SENSITIVE_KEYS:
                h["value"] = "***"
        if "cookies" in request:
            request["cookies"] = []
        response = entry.get("response", {})
        for h in response.get("headers", []):
            if str(h.get("name", "")).lower() in _SENSITIVE_KEYS:
                h["value"] = "***"
    return har
