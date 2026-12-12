"""敏感信息脱敏与安全边界测试。"""

from __future__ import annotations

import json

from app.security.redact import (
    mask_secret,
    redact_har,
    redact_headers,
    redact_text,
    safe_export_headers,
)


def test_mask_secret():
    assert mask_secret("") == ""
    assert set(mask_secret("abcdefghijklmnop")) <= set("*abcdefghijklmnop")
    assert "abcdefghij" not in mask_secret("abcdefghijklmnop")
    assert mask_secret("short") == "*****"


def test_redact_text_hides_keys():
    text = "api_key=sk-abcdefghijklmnopqrstuvwxyz Authorization: Bearer abcdefghijklmnop"
    redacted = redact_text(text)
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in redacted
    assert "Bearer abcdefghijklmnop" not in redacted
    assert "***" in redacted


def test_redact_headers():
    headers = {"Cookie": "session=1", "Authorization": "Bearer x", "User-Agent": "ua"}
    result = redact_headers(headers)
    assert result["Cookie"] == "***"
    assert result["Authorization"] == "***"
    assert result["User-Agent"] == "ua"


def test_safe_export_headers_strips_auth():
    headers = {
        "Cookie": "a=b",
        "Authorization": "Bearer secret",
        "User-Agent": "ua",
        "Content-Length": "10",
        "Referer": "https://example.com",
    }
    safe = safe_export_headers(headers)
    assert "Cookie" not in safe
    assert "Authorization" not in safe
    assert "Content-Length" not in safe
    assert safe["Referer"] == "https://example.com"


def test_redact_har():
    har = {
        "log": {
            "entries": [
                {
                    "request": {
                        "headers": [
                            {"name": "Cookie", "value": "secret"},
                            {"name": "Accept", "value": "*/*"},
                        ],
                        "cookies": [{"name": "a", "value": "b"}],
                    },
                    "response": {"headers": [{"name": "Set-Cookie", "value": "x"}]},
                }
            ]
        }
    }
    cleaned = redact_har(har)
    entry = cleaned["log"]["entries"][0]
    cookie_header = next(h for h in entry["request"]["headers"] if h["name"] == "Cookie")
    assert cookie_header["value"] == "***"
    assert entry["request"]["cookies"] == []
    assert har["log"]["entries"][0]["request"]["cookies"] != []  # 原对象不被修改


def test_export_never_contains_secret():
    from app.exporter.json_exporter import sanitize_source

    source = {
        "bookSourceUrl": "https://x.example",
        "bookSourceName": "x",
        "header": json.dumps({"Cookie": "secret", "X-Api-Key": "key"}),
        "loginUrl": "https://x.example/login",
        "loginCheckJs": "login()",
    }
    cleaned = sanitize_source(source)
    text = json.dumps(cleaned, ensure_ascii=False)
    assert "secret" not in text
    assert "loginUrl" not in cleaned
    assert "loginCheckJs" not in cleaned
