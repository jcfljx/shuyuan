"""P2-1（HAR 双样本 XHR/JSON 挖掘与防硬编码）与 P2-2（搜索 302 直跳/短词复测）专项测试。"""

from __future__ import annotations

import json
from urllib.parse import quote_plus

import pytest

from app.analyzer.har_xhr import mine_har_xhr_apis
from app.analyzer.page import Page
from app.analyzer.search import discover_search
from app.analyzer.site import analyze_site
from app.core.config import Settings
from app.crawler.har_fetcher import HarFetcher
from app.crawler.http_client import FetchPolicy
from app.models.schemas import HarPage
from app.rule_engine.builder import build_book_source
from fixtures.golden_corpus.fetcher import GoldenFetcher
from fixtures.golden_corpus.har_sites import build_har_xhr_json_site
from fixtures.golden_corpus.models import MockRoute


def test_har_xhr_rejects_single_sample_endpoints_without_hardcoding():
    root = "https://single-har.test"
    single_pages = [
        HarPage(
            url=f"{root}/api/book/detail?bookId=301",
            final_url=f"{root}/api/book/detail?bookId=301",
            method="GET",
            status=200,
            mime_type="application/json",
            is_json=True,
            html=json.dumps({"data": {"id": 301, "name": "星海拾遗", "author": "林墨", "intro": "一段测试简介。"}}),
        ),
        HarPage(
            url=f"{root}/api/book/chapters?bookId=301",
            final_url=f"{root}/api/book/chapters?bookId=301",
            method="GET",
            status=200,
            mime_type="application/json",
            is_json=True,
            html=json.dumps({"data": {"chapters": [{"cid": 1001, "title": "第一章 开端"}, {"cid": 1002, "title": "第二章 航程"}]}}),
        ),
        HarPage(
            url=f"{root}/api/chapter?cid=1001",
            final_url=f"{root}/api/chapter?cid=1001",
            method="GET",
            status=200,
            mime_type="application/json",
            is_json=True,
            html=json.dumps({"data": {"title": "第一章 开端", "content": "测试正文内容。" * 40}}),
        ),
    ]
    mined = mine_har_xhr_apis(single_pages, root)
    assert not mined.ok
    assert any("仅有 1 个请求样本" in note for note in mined.notes)


def test_har_xhr_rejects_hardcoded_book_id_in_content_endpoint():
    site = build_har_xhr_json_site()
    # 故意把正文接口改成带固定 bookId=301（模拟无法独立按 cid 请求、又缺书级字段的硬编码陷阱）
    tampered: list[HarPage] = []
    for hp in site.har_pages:
        if "/api/v1/chapter/content?cid=" in hp.url:
            new_url = hp.url.replace("?cid=", "?bookId=301&cid=")
            tampered.append(hp.model_copy(update={"url": new_url, "final_url": new_url}))
        else:
            tampered.append(hp)
    mined = mine_har_xhr_apis(tampered, "https://spa-api.golden.test")
    assert not mined.ok
    assert any("硬编码" in note for note in mined.notes)


@pytest.mark.asyncio
async def test_har_xhr_generates_pure_jsonpath_source_without_webview_or_hardcoded_ids():
    site = build_har_xhr_json_site()
    settings = Settings(min_request_interval=0, enable_browser=False)
    policy = FetchPolicy(test_mode=True, allowed_test_hosts=[], max_requests=40, allow_browser=False)
    async with HarFetcher(settings, policy, site.har_pages, allow_network=False) as fetcher:
        bundle = await analyze_site(site.entry_url, fetcher, settings, enable_explore=False)
    source = build_book_source(bundle, settings).book_source
    dumped = json.dumps(source, ensure_ascii=False)
    assert "webView" not in dumped
    assert "@js:" not in dumped
    assert "301" not in dumped and "302" not in dumped and "1001" not in dumped
    assert source["searchUrl"].endswith("q={{key}}")
    assert source["ruleBookInfo"]["name"] == "$.data.name"
    assert source["ruleToc"]["chapterList"] == "$.data.chapters[*]"
    assert source["ruleContent"]["content"] == "$.data.content"


@pytest.mark.asyncio
async def test_search_302_redirect_retries_short_keyword_and_succeeds():
    root = "https://search302-ok.test"
    home_html = """<!doctype html><html><body>
      <form action="/search" method="get"><input name="q" placeholder="搜索书名"><button>搜索</button></form>
      <a href="/book/1/">星海拾遗</a>
    </body></html>"""
    detail_html = """<!doctype html><html><head><title>星海拾遗</title></head><body>
      <h1>星海拾遗</h1><p>作者：林墨</p>
      <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐的旅程。</div>
      <div class="listmain"><dl>
        <dd><a href="/book/1/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/1/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/1/3.html">第三章 静水观测厅</a></dd>
      </dl></div></body></html>"""
    list_html = """<!doctype html><html><body><div class="results">
      <div class="item"><h3><a href="/book/1/">星海拾遗</a></h3><p>作者：林墨</p><p class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事。</p></div>
      <div class="item"><h3><a href="/book/2/">星海游记</a></h3><p>作者：苏晚晴</p><p class="intro">记录风起群岛与古灯塔之间的漫长航行笔记。</p></div>
    </div></body></html>"""
    routes = {
        f"GET {root}/search?q={quote_plus('星海拾遗')}": MockRoute(status=302, location="/book/1/"),
        f"GET {root}/search?q={quote_plus('星海')}": MockRoute(body=list_html),
        f"{root}/book/1/": MockRoute(body=detail_html),
        f"GET {root}/search?*": MockRoute(body="<html><body>无结果</body></html>"),
    }
    fetcher = GoldenFetcher(routes)
    discovery = await discover_search(fetcher, Page(home_html, f"{root}/"), test_keywords=["星海拾遗", "小说"])
    assert discovery.supported
    assert len(discovery.items) == 2
    assert discovery.keyword_used == "星海"
    assert any("短词" in ev for ev in discovery.analysis.evidence)


@pytest.mark.asyncio
async def test_search_302_redirect_without_list_marks_unsupported_instead_of_faking():
    root = "https://search302-fail.test"
    home_html = """<!doctype html><html><body>
      <form action="/search" method="get"><input name="q" placeholder="搜索书名"><button>搜索</button></form>
    </body></html>"""
    detail_html = """<!doctype html><html><head><title>星海拾遗</title></head><body>
      <h1>星海拾遗</h1><p>作者：林墨</p>
      <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐的旅程。</div>
    </body></html>"""
    routes = {
        f"GET {root}/search?q={quote_plus('星海拾遗')}": MockRoute(status=302, location="/book/1/"),
        f"{root}/book/1/": MockRoute(body=detail_html),
        f"GET {root}/search?*": MockRoute(body="<html><body><div class='empty'>未找到匹配小说</div></body></html>"),
    }
    fetcher = GoldenFetcher(routes)
    discovery = await discover_search(fetcher, Page(home_html, f"{root}/"), test_keywords=["星海拾遗", "小说"])
    assert not discovery.supported
    assert discovery.items == []
    assert "不支持" in discovery.analysis.error
