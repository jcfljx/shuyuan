"""P3 专项测试：Tailwind 原子类过滤、DOM 结构指纹聚类、以及默认关闭的浏览器嗅探与无 form 交互搜索。"""

from __future__ import annotations

import json

import pytest

from app.analyzer.listparse import extract_book_list, structural_fingerprint
from app.analyzer.page import Page
from app.analyzer.search import discover_search
from app.analyzer.site import analyze_site
from app.core.config import Settings
from app.crawler.browser import BrowserPage
from app.crawler.http_client import FetchPolicy, FetchResult, HttpFetcher
from app.rule_engine.builder import build_book_source
from app.rule_engine.css_selectors import is_stable_class, is_utility_class
from fixtures.golden_corpus.har_sites import build_har_xhr_json_site


def test_utility_class_detection_filters_tailwind_without_hurting_semantic_classes():
    for util in (
        "flex",
        "gap-4",
        "p-4",
        "px-3",
        "mt-2",
        "w-20",
        "h-28",
        "bg-white",
        "bg-amber-50",
        "text-gray-900",
        "text-sm",
        "font-semibold",
        "rounded-lg",
        "md:grid-cols-2",
        "hover:shadow-md",
        "w-[120px]",
        "bg-black/5",
        "line-clamp-2",
    ):
        assert is_utility_class(util), f"应识别为原子类: {util}"
        assert not is_stable_class(util), f"不应视为稳定业务类: {util}"

    for semantic in ("grid", "book-list", "book-item", "result-item", "card-header", "listmain", "next-btn", "s2"):
        assert not is_utility_class(semantic), f"不应误判语义类: {semantic}"
        assert is_stable_class(semantic), f"应保留稳定业务类: {semantic}"


def test_structural_fingerprint_clusters_tailwind_cards_with_different_utility_classes():
    html = """<!doctype html><html><body>
      <main id="results" class="max-w-4xl mx-auto p-4">
        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div class="flex gap-3 p-4 rounded-lg border bg-white hover:shadow-md">
            <a class="shrink-0" href="/book/1/"><img class="w-20 h-28 object-cover" src="/img/1.jpg" /></a>
            <div class="flex-1 min-w-0">
              <div class="text-base font-semibold text-gray-900"><a href="/book/1/">星海拾遗</a></div>
              <div class="text-xs text-gray-500 mt-1">林墨 · 奇幻 · 连载</div>
              <p class="text-sm text-gray-600 line-clamp-2 mt-2">归墟古航道与黄铜罗盘交织出的海上探索故事。</p>
            </div>
          </div>
          <div class="flex gap-3 p-4 rounded-lg border bg-amber-50 border-blue-200 hover:shadow-lg">
            <a class="shrink-0" href="/book/2/"><img class="w-20 h-28 object-cover" src="/img/2.jpg" /></a>
            <div class="flex-1 min-w-0">
              <div class="text-base font-semibold text-gray-900"><a href="/book/2/">白鹭旧闻</a></div>
              <div class="text-xs text-gray-500 mt-1">苏晚晴 · 历史 · 完结</div>
              <p class="text-sm text-gray-600 line-clamp-2 mt-2">由一卷旧山水舆图牵出的古驿站寻访笔记。</p>
            </div>
          </div>
          <div class="flex gap-3 p-4 rounded-lg border bg-sky-50 ring-1 hover:shadow-xl">
            <a class="shrink-0" href="/book/3/"><img class="w-20 h-28 object-cover" src="/img/3.jpg" /></a>
            <div class="flex-1 min-w-0">
              <div class="text-base font-semibold text-gray-900"><a href="/book/3/">青岚渡口</a></div>
              <div class="text-xs text-gray-500 mt-1">周明远 · 悬疑 · 连载</div>
              <p class="text-sm text-gray-600 line-clamp-2 mt-2">山城旧渡口在秋雨中浮现出百年前的石碑记录。</p>
            </div>
          </div>
        </div>
      </main>
    </body></html>"""
    page = Page(html, "https://tw.test/search?q=test")
    cards = page.soup.select("#results > div > div")
    assert len({structural_fingerprint(c) for c in cards}) == 1

    res = extract_book_list(page, min_items=1)
    assert len(res.items) == 3
    assert [i.name for i in res.items] == ["星海拾遗", "白鹭旧闻", "青岚渡口"]
    assert [i.author for i in res.items] == ["林墨", "苏晚晴", "周明远"]
    # 导出的 bookList 绝不含易变 Tailwind 原子类
    for bad in ("bg-white", "bg-amber-50", "hover:", "md:", "flex", "gap-"):
        assert bad not in res.item_selector


def test_p3_browser_sniffing_and_search_interaction_are_disabled_by_default():
    settings = Settings()
    assert settings.enable_browser_sniffing is False
    assert settings.enable_browser_search_interaction is False
    policy = FetchPolicy(allow_browser=True)
    assert policy.allow_browser_sniffing is False
    assert policy.allow_browser_search_interaction is False


@pytest.mark.asyncio
async def test_no_form_browser_interactive_search_disabled_by_default_and_works_when_enabled(monkeypatch):
    import app.crawler.browser as browser

    root = "https://noform-spa.test"
    home_html = """<!doctype html><html><body>
      <div class="search-box"><input id="kw" type="search" placeholder="搜索书名"><button>搜</button></div>
      <main><a href="/book/1/">星海拾遗</a></main>
    </body></html>"""
    res1_html = """<!doctype html><html><body><div class="search-list">
      <div class="book-row"><h3><a href="/book/1/">星海拾遗</a></h3><p>作者：林墨</p><p class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事。</p></div>
      <div class="book-row"><h3><a href="/book/2/">星海游记</a></h3><p>作者：苏晚晴</p><p class="intro">记录风起群岛与古灯塔之间的漫长航行笔记。</p></div>
    </div></body></html>"""
    res2_html = """<!doctype html><html><body><div class="search-list">
      <div class="book-row"><h3><a href="/book/3/">白鹭旧闻</a></h3><p>作者：苏晚晴</p><p class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记。</p></div>
    </div></body></html>"""

    called = 0

    async def fake_probe(url, keywords, **kwargs):
        nonlocal called
        called += 1
        return [
            {"keyword": keywords[0], "final_url": f"{root}/find?kw={keywords[0]}", "html": res1_html, "captured_json": []},
            {"keyword": keywords[1], "final_url": f"{root}/find?kw={keywords[1]}", "html": res2_html, "captured_json": []},
        ]

    monkeypatch.setattr(browser, "probe_search_in_browser", fake_probe)

    async def fake_fetch(self, url, **kwargs):
        return FetchResult(url=url, final_url=url, status=404, error="HTTP 404")

    # 1. 默认关闭时绝不触发浏览器交互
    fetcher_off = HttpFetcher(Settings(), FetchPolicy(allow_browser=True))
    monkeypatch.setattr(fetcher_off, "_check_policy", lambda u: None)
    monkeypatch.setattr(fetcher_off, "fetch", fake_fetch.__get__(fetcher_off, HttpFetcher))
    d_off = await discover_search(fetcher_off, Page(home_html, f"{root}/"), test_keywords=["星海", "白鹭"])
    assert not d_off.supported and called == 0

    # 2. 显式开启时触发双样本交互并推断 {{key}} GET 模板
    fetcher_on = HttpFetcher(
        Settings(enable_browser_search_interaction=True),
        FetchPolicy(allow_browser=True, allow_browser_search_interaction=True),
    )
    monkeypatch.setattr(fetcher_on, "_check_policy", lambda u: None)
    monkeypatch.setattr(fetcher_on, "fetch", fake_fetch.__get__(fetcher_on, HttpFetcher))
    d_on = await discover_search(fetcher_on, Page(home_html, f"{root}/"), test_keywords=["星海", "白鹭"])
    assert called == 1
    assert d_on.supported
    assert d_on.template == f"{root}/find?kw={{{{key}}}}"
    assert len(d_on.items) == 2


@pytest.mark.asyncio
async def test_realtime_browser_sniffing_feeds_dual_sample_json_mining_only_when_enabled(monkeypatch):
    import app.crawler.browser as browser

    har_site = build_har_xhr_json_site()
    root = "https://spa-api.golden.test"
    captured_payloads = [
        {
            "url": hp.url,
            "method": hp.method,
            "status": hp.status,
            "mime_type": hp.mime_type,
            "html": hp.html,
            "is_json": True,
        }
        for hp in har_site.har_pages
        if hp.is_json
    ]

    async def fake_render(url, **kwargs):
        cap = captured_payloads if kwargs.get("capture_xhr") else []
        return BrowserPage("<html><body><div id='app'>loading</div></body></html>", url, 2, captured_json=cap)

    monkeypatch.setattr(browser, "render_page", fake_render)

    # 关闭嗅探时 sniffed_har_pages 保持为空
    f_off = HttpFetcher(Settings(), FetchPolicy(allow_browser=True, allow_browser_sniffing=False))
    monkeypatch.setattr(f_off, "_check_policy", lambda u: None)
    res_off = await f_off.render_with_browser(f"{root}/")
    assert res_off.ok and f_off.sniffed_har_pages == []

    # 显式开启嗅探时，捕获的双样本 JSON 可在 analyze_site 中产出免 WebView 纯 JSONPath 书源
    settings_on = Settings(enable_browser=True, enable_browser_sniffing=True, min_request_interval=0)
    f_on = HttpFetcher(
        settings_on,
        FetchPolicy(allow_browser=True, allow_browser_sniffing=True, max_requests=40),
    )
    monkeypatch.setattr(f_on, "_check_policy", lambda u: None)
    shell_html = "<!doctype html><html><head><title>晴空阅读</title></head><body><div id='app'>loading</div></body></html>"

    async def fake_fetch_redirects(url, **kwargs):
        return FetchResult(url=url, final_url=url, status=200, text=shell_html)

    monkeypatch.setattr(f_on, "_fetch_with_redirects", fake_fetch_redirects)
    bundle = await analyze_site(f"{root}/", f_on, settings_on, enable_explore=False)
    source = build_book_source(bundle, settings_on).book_source
    dumped = json.dumps(source, ensure_ascii=False)
    assert "webView" not in dumped
    assert source["ruleBookInfo"]["name"] == "$.data.name"
    assert source["ruleContent"]["content"] == "$.data.content"
