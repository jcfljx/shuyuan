"""基于本地原创测试站的端到端分析测试（真实 HTTP 请求）。"""

from __future__ import annotations

import json

import pytest
from bs4 import BeautifulSoup

from app.analyzer.content import extract_content
from app.analyzer.page import Page, clean_text
from app.analyzer.page_type import guess_page_type
from app.analyzer.site import analyze_site
from app.core.config import get_settings
from app.crawler.http_client import FetchPolicy, HttpFetcher
from app.rule_engine.builder import build_book_source, validate_book_source_shape
from app.validator.rules_validator import RuleValidator

HOSTS = ["127.0.0.1:18080"]


async def run_analysis(url: str, **kwargs):
    settings = get_settings()
    policy = FetchPolicy(
        test_mode=True, allowed_test_hosts=HOSTS, max_requests=40
    )
    async with HttpFetcher(settings, policy) as fetcher:
        return await analyze_site(url, fetcher, settings, **kwargs)


@pytest.mark.asyncio
async def test_full_pipeline_classic_site(base_url):
    bundle = await run_analysis(base_url + "/")
    assert bundle.site_name == "星海书阁"
    assert bundle.search.supported
    assert bundle.search.analysis.method == "GET"
    assert bundle.search.analysis.result_count >= 2
    assert bundle.detail_fields.name == "星海拾遗"
    assert bundle.detail_fields.author == "林墨"
    assert bundle.toc.chapter_count == 3
    assert bundle.content.ok
    assert bundle.content.char_count > 150
    assert "#content" in bundle.content.selector
    assert bundle.content.paginated
    assert bundle.second_detail_page is not None
    assert bundle.second_content is not None
    assert bundle.explore_rules

    draft = build_book_source(bundle, get_settings())
    source = draft.book_source
    assert validate_book_source_shape(source) == []
    assert source["searchUrl"].startswith(base_url + "/search")
    assert "{{key}}" in source["searchUrl"]
    assert source["ruleSearch"]["bookList"]
    assert source["ruleBookInfo"]["name"] == "h1.book-name@text"
    assert source["ruleToc"]["chapterList"] == "ul.chapter-list > li"
    assert source["ruleContent"]["content"].startswith("#content@html")
    assert "请记住本站" in source["ruleContent"]["content"]
    assert source["bookSourceType"] == 0

    report = RuleValidator(bundle).validate(source)
    assert report.overall == "passed", [c.message for c in report.checks if c.status != "passed"]
    assert report.local_parse_verified
    assert report.app_import_tested is False
    assert any(c.name == "search_result" and c.status == "passed" for c in report.checks)
    assert any(c.name == "pagination" and c.status == "passed" for c in report.checks)

    draft = build_book_source(bundle, get_settings(), report=report)
    assert draft.verified is True


@pytest.mark.asyncio
async def test_mobile_detail_and_toc_same_page(base_url):
    bundle = await run_analysis(base_url + "/m/book/1/")
    assert bundle.detail_fields.name == "星海拾遗"
    # 详情与目录同页：tocUrl 应为空，由阅读 APP 回退使用详情页 URL
    assert bundle.toc_url == ""
    assert bundle.toc_page is bundle.detail_page
    assert bundle.toc.chapter_count == 3
    assert bundle.toc.chapter_list_rule.startswith("ul.chapter-list")
    assert bundle.content.ok


@pytest.mark.asyncio
async def test_post_search_form(base_url):
    bundle = await run_analysis(base_url + "/post/")
    assert bundle.search.supported
    assert bundle.search.analysis.method == "POST"
    assert bundle.search.analysis.keyword_field == "keyword"
    assert bundle.search.analysis.hidden_fields.get("type") == "all"
    source = build_book_source(bundle, get_settings()).book_source
    assert '"method": "POST"' in source["searchUrl"] or '"method":"POST"' in source["searchUrl"]
    assert "{{key}}" in source["searchUrl"]


@pytest.mark.asyncio
async def test_json_api_search_discovery(base_url):
    """JSON 搜索接口发现：直接对接口入口页执行发现流程。"""
    from app.analyzer.search import discover_search

    settings = get_settings()
    policy = FetchPolicy(test_mode=True, allowed_test_hosts=HOSTS, max_requests=8)
    async with HttpFetcher(settings, policy) as fetcher:
        result = await fetcher.fetch(base_url + "/json/")
        page = Page(result.text, result.final_url)
        discovery = await discover_search(fetcher, page, test_keywords=["小说"])
    assert discovery.supported
    assert discovery.json_books is not None
    assert discovery.json_books.path == "$.data.list[*]"
    assert discovery.book_url_rule
    rules = discovery.list_result  # HTML 模式为 None
    assert rules is None
    from app.analyzer.search import build_json_search_rules

    rule_dict = build_json_search_rules(discovery)
    assert rule_dict["bookList"] == "$.data.list[*]"
    assert rule_dict["name"] == "$.title"
    from app.rule_engine.legado_parse import RuleExecutor
    item = discovery.json_books.items[0]
    resolved = RuleExecutor(json.dumps(item), base_url).execute(rule_dict['bookUrl']).first
    assert resolved == f"{base_url}/book/{item['id']}/"


@pytest.mark.asyncio
async def test_gbk_encoding_detection(base_url):
    settings = get_settings()
    policy = FetchPolicy(test_mode=True, allowed_test_hosts=HOSTS, max_requests=4)
    async with HttpFetcher(settings, policy) as fetcher:
        result = await fetcher.fetch(base_url + "/gbk/book/1/")
    assert result.ok
    assert result.encoding.lower() in ("gbk", "gb18030")
    assert "星海拾遗" in result.text
    page = Page(result.text, result.final_url or result.url)
    assert guess_page_type(page).page_type == "book_detail"


@pytest.mark.asyncio
async def test_content_pagination_distinguishes_next_chapter(base_url):
    settings = get_settings()
    policy = FetchPolicy(test_mode=True, allowed_test_hosts=HOSTS, max_requests=4)
    async with HttpFetcher(settings, policy) as fetcher:
        first = await fetcher.fetch(base_url + "/book/1/chapter/1/")
    page = Page(first.text, first.final_url)
    content = extract_content(page)
    assert content.ok
    assert content.paginated
    assert content.next_page_url.endswith("/chapter/1/2/")
    assert content.next_chapter_url.endswith("/chapter/2/")
    assert "下一章" not in content.cleaned_text
    assert "请记住本站" not in content.cleaned_text


def test_page_type_classification(base_url, fixture_server):
    import urllib.request

    with urllib.request.urlopen(base_url + "/") as response:
        page = Page(response.read().decode("utf-8"), base_url + "/")
    assert guess_page_type(page).page_type == "homepage"


def test_dynamic_base64_chapter_content():
    """模拟常见 document.writeln(base64) 动态正文，验证受限 JS 解码规则。"""
    import base64

    from app.analyzer.content import extract_content
    from app.analyzer.detail import build_content_rules
    from app.rule_engine.legado_parse import RuleExecutor

    paragraphs = [
        "<p>夜色低沉，海浪拍打着岸边的礁石，少年握紧了手中的罗盘。</p>",
        "<p>远处传来一声钟响，像是从海底升起的叹息。</p>",
        "<p>他知道，从今夜起，归墟海将不再平静。</p>",
    ]
    scripts = "".join(
        "<script>document.writeln(decoder('"
        + base64.b64encode(part.encode("utf-8")).decode()
        + "'))</script>"
        for part in paragraphs
    )
    html = f"""<html><head><title>第一章 测试</title></head><body>
    <h1 id="chaptername">第一章 测试</h1>
    <div id="txt">{scripts}</div></body></html>"""
    page = Page(html, "https://example.com/book/1/1.html")
    content = extract_content(page)
    assert content.ok
    assert content.is_js
    assert content.char_count > 50
    assert "海浪" in content.text
    rules = build_content_rules(page, content)
    result = RuleExecutor(html, page.url).execute(rules["content"])
    assert result.ok
    assert "海浪" in result.first


def test_site_name_from_seo_title():
    from app.analyzer.site import site_name_of

    html = """<html><head><title>小说分类_选书网_书友最值得收藏的网络小说阅读网</title></head><body></body></html>"""
    page = Page(html, "https://m.example.com/class.html")
    assert site_name_of(page) == "选书网"
