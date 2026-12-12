"""AI Provider 与结构化输出校验测试（使用 MockTransport，不访问外网）。"""

from __future__ import annotations

import json

import httpx
import pytest

from app.ai.analyzer import AIAnalyzer
from app.ai.providers import (
    AIConfig,
    AIError,
    OpenAICompatibleProvider,
    build_provider,
    extract_json,
    sanitize_for_prompt,
)
from app.analyzer.page import Page

PAGE_HTML = """
<html><head><title>星海拾遗 - 星海书阁</title></head><body>
<div class="book-detail">
  <h1 class="book-name">星海拾遗</h1>
  <p class="book-author">作者：林墨</p>
  <div class="book-intro">少年沈砚在归墟海岸捡到一枚会呼吸的星屑。</div>
  <img class="cover" src="/images/cover1.jpg">
  <a class="toc-link" href="/book/1/toc">查看完整目录</a>
</div>
</body></html>
"""


def make_config() -> AIConfig:
    return AIConfig(
        provider="openai_compatible",
        base_url="https://ai.example.com/v1",
        api_key="test-key",
        model="test-model",
    )


def test_provider_build_none():
    config = AIConfig(provider="none")
    assert build_provider(config) is None


def test_extract_json_from_fenced_output():
    assert extract_json('```json\n{"ok": true}\n```') == {"ok": True}
    with pytest.raises(AIError):
        extract_json("no json here")


def test_prompt_sanitize_removes_scripts_and_truncates():
    html = "<html><script>alert(1)</script><body>" + ("正文" * 5000) + "</body></html>"
    text = sanitize_for_prompt(html, 200)
    assert "alert" not in text
    assert len(text) <= 200


@pytest.mark.asyncio
async def test_ai_candidate_validated_on_real_page():
    response_payload = {
        "page_type": "book_detail",
        "confidence": 0.9,
        "fields": [
            {
                "field": "name",
                "rule": "h1.book-name@text",
                "kind": "css",
                "score": 0.9,
                "reasons": ["h1 标题"],
            },
            {
                "field": "author",
                "rule": ".book-author@text##作者\\s*[:：]\\s*",
                "kind": "css",
                "score": 0.8,
                "reasons": ["作者标签"],
            },
            {
                "field": "evil",
                "rule": "javascript:alert(1)",
                "kind": "css",
                "score": 1.0,
                "reasons": [],
            },
        ],
        "notes": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        body = json.loads(request.content)
        assert "系统提示" not in body["messages"][0]["content"]
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(response_payload)}}]},
        )

    provider = OpenAICompatibleProvider(
        make_config(), transport=httpx.MockTransport(handler)
    )
    analyzer = AIAnalyzer(make_config(), provider=provider)
    page = Page(PAGE_HTML, "https://example.com/book/1/")
    analysis = await analyzer.analyze_page(page, "book_detail")
    assert analysis is not None
    accepted = analyzer.validate_candidates(
        page, analysis, expected={"name": "星海拾遗", "author": "林墨"}
    )
    fields = {item.field: item for item in accepted}
    assert "name" in fields
    assert fields["name"].rule == "h1.book-name@text"
    assert "evil" not in fields


@pytest.mark.asyncio
async def test_ai_invalid_json_returns_none():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "这不是 JSON"}}]}
        )

    provider = OpenAICompatibleProvider(
        make_config(), transport=httpx.MockTransport(handler)
    )
    analyzer = AIAnalyzer(make_config(), provider=provider)
    page = Page(PAGE_HTML, "https://example.com/book/1/")
    assert await analyzer.analyze_page(page) is None


@pytest.mark.asyncio
async def test_ai_http_failure_returns_none():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    provider = OpenAICompatibleProvider(
        make_config(), transport=httpx.MockTransport(handler)
    )
    analyzer = AIAnalyzer(make_config(), provider=provider)
    page = Page(PAGE_HTML, "https://example.com/book/1/")
    assert await analyzer.analyze_page(page) is None
