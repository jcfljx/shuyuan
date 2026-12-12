"""浏览器连续失败熔断 & 排除页头导航栏被误判为搜索结果的回归测试。"""

from __future__ import annotations

import pytest

from app.analyzer.discovery import SampleDiscovery
from app.analyzer.listparse import extract_book_list
from app.analyzer.page import Page
from app.analyzer.search import discover_search
from app.core.config import Settings
from app.crawler.browser import BrowserPage, BrowserUnavailable
from app.crawler.http_client import FetchPolicy, FetchResult, HttpFetcher
from tests.test_discovery import MemoryFetcher, ROOT


@pytest.mark.asyncio
async def test_browser_circuit_breaks_after_consecutive_timeouts(monkeypatch):
    import app.crawler.browser as browser

    calls = 0

    async def always_timeout(url, **kwargs):
        nonlocal calls
        calls += 1
        kwargs["request_counter"]["n"] = 3
        raise BrowserUnavailable("浏览器已打开页面，但超时前未出现可验证的正文；请使用辅助 HTML 或 HAR")

    monkeypatch.setattr(browser, "render_page", always_timeout)
    fetcher = HttpFetcher(Settings(), FetchPolicy(allow_browser=True, max_requests=60))
    monkeypatch.setattr(fetcher, "_check_policy", lambda url: None)

    r1 = await fetcher.render_with_browser(f"{ROOT}/book/1/1.html")
    assert not r1.ok
    assert not fetcher.browser_circuit_open
    assert calls == 1
    assert fetcher.request_count == 3

    r2 = await fetcher.render_with_browser(f"{ROOT}/book/1/2.html")
    assert not r2.ok
    assert fetcher.browser_circuit_open
    assert "熔断" in r2.error
    assert calls == 2
    assert fetcher.request_count == 6

    # 熔断开启后，后续调用必须立即返回：不再调用 render_page，不增加 browser_count 与 request_count
    r3 = await fetcher.render_with_browser(f"{ROOT}/book/1/3.html")
    r4 = await fetcher.render_with_browser(f"{ROOT}/book/1/4.html")
    assert not r3.ok and not r4.ok
    assert "熔断" in r3.error and "熔断" in r4.error
    assert calls == 2
    assert fetcher.browser_count == 2
    assert fetcher.request_count == 6


@pytest.mark.asyncio
async def test_browser_circuit_resets_after_success(monkeypatch):
    import app.crawler.browser as browser

    outcomes = [
        BrowserUnavailable("浏览器已打开页面，但超时前未出现可验证的正文"),
        BrowserPage("<html><body><h1>第一章</h1><p>" + "正文内容。" * 60 + "</p></body></html>", f"{ROOT}/book/1/2.html", 2),
        BrowserUnavailable("浏览器已打开页面，但超时前未出现可验证的正文"),
    ]
    calls = 0

    async def scripted(url, **kwargs):
        nonlocal calls
        item = outcomes[calls]
        calls += 1
        kwargs["request_counter"]["n"] = 1
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(browser, "render_page", scripted)
    fetcher = HttpFetcher(Settings(), FetchPolicy(allow_browser=True, max_requests=60))
    monkeypatch.setattr(fetcher, "_check_policy", lambda url: None)

    assert not (await fetcher.render_with_browser(f"{ROOT}/book/1/1.html")).ok
    assert fetcher.browser_consecutive_failures == 1
    assert not fetcher.browser_circuit_open

    ok_res = await fetcher.render_with_browser(f"{ROOT}/book/1/2.html")
    assert ok_res.ok and ok_res.used_browser
    assert fetcher.browser_consecutive_failures == 0
    assert not fetcher.browser_circuit_open

    assert not (await fetcher.render_with_browser(f"{ROOT}/book/1/3.html")).ok
    assert fetcher.browser_consecutive_failures == 1
    assert not fetcher.browser_circuit_open


@pytest.mark.asyncio
async def test_browser_circuit_opens_immediately_when_browser_missing(monkeypatch):
    import app.crawler.browser as browser

    calls = 0

    async def missing_browser(url, **kwargs):
        nonlocal calls
        calls += 1
        raise BrowserUnavailable("未找到 Microsoft Edge 或 Chrome，无法加载动态页面")

    monkeypatch.setattr(browser, "render_page", missing_browser)
    fetcher = HttpFetcher(Settings(), FetchPolicy(allow_browser=True, max_requests=60))
    monkeypatch.setattr(fetcher, "_check_policy", lambda url: None)

    r1 = await fetcher.render_with_browser(f"{ROOT}/book/1/1.html")
    assert not r1.ok and fetcher.browser_circuit_open
    r2 = await fetcher.render_with_browser(f"{ROOT}/book/1/2.html")
    assert not r2.ok and calls == 1


@pytest.mark.asyncio
async def test_discovery_stops_recovering_chapters_when_browser_circuit_open():
    detail_url = f"{ROOT}/book/6909/"
    detail_html = """<!doctype html>
    <html>
    <head><title>测试小说_笔趣阁</title></head>
    <body>
      <h1>测试小说</h1>
      <div class="info">
        <p>作者：测试作者</p>
        <p class="intro">这是一本用于验证浏览器熔断后不再继续追加动态章节的测试简介内容。</p>
      </div>
      <div class="listmain">
        <dl>
          <dd><a href="/book/6909/1.html">第一章 开端</a></dd>
          <dd><a href="/book/6909/2.html">第二章 变故</a></dd>
          <dd><a href="/book/6909/3.html">第三章 启程</a></dd>
          <dd><a href="/book/6909/4.html">第四章 试炼</a></dd>
          <dd><a href="/book/6909/5.html">第五章 突破</a></dd>
        </dl>
      </div>
    </body>
    </html>"""
    fetcher = MemoryFetcher({detail_url: detail_html})
    fetcher.browser_circuit_open = True  # type: ignore[attr-defined]
    discovery = SampleDiscovery(fetcher, Settings(max_sample_pages=10), ROOT)
    discovery.entry_url = detail_url
    detail_page = Page(detail_html, detail_url)
    discovery.seed(detail_page, FetchResult(url=detail_url, final_url=detail_url, status=200, text=detail_html))
    choice = discovery.select()
    assert choice is not None
    detail, toc, contents = choice
    assert toc is not None and toc.toc.chapter_count == 5 and not contents
    # 清空队列模拟初始章节已全部尝试且均失败
    discovery.queue.clear()
    discovery.recover_chapters(detail, toc, [])
    assert discovery.queue == []
    assert any("熔断" in note for note in discovery.notes)


def test_extract_book_list_ignores_header_nav_on_empty_search_page():
    html = """<!doctype html>
    <html>
    <body>
      <div class="header">
        <div class="logo"><a href="/">笔趣阁</a></div>
        <div class="nav">
          <ul>
            <li><a href="/">首页</a></li>
            <li><a href="/xuanhuan/">玄幻</a></li>
            <li><a href="/xiuzhen/">修真</a></li>
            <li><a href="/dushi/">都市</a></li>
            <li><a href="/chuanyue/">穿越</a></li>
            <li><a href="/wangyou/">网游</a></li>
            <li><a href="/kehuan/">科幻</a></li>
          </ul>
        </div>
      </div>
      <div class="search-empty">没有找到与关键词匹配的小说</div>
      <footer>
        <div class="links">
          <a href="/xuanhuan/">玄幻频道</a>
          <a href="/dushi/">都市频道</a>
          <a href="/wanben/">完本专区</a>
        </div>
      </footer>
    </body>
    </html>"""
    page = Page(html, "https://www.bigee.cc/s?q=%E5%B0%8F%E8%AF%B4")
    result = extract_book_list(page, min_items=1)
    assert result.items == []
    assert "div.header" not in result.item_selector
    assert "div.nav" not in result.item_selector


def test_extract_book_list_ignores_unlabeled_menu_block_in_single_fallback():
    html = """<!doctype html>
    <html>
    <body>
      <div class="wrap">
        <div class="channel-bar">
          <ul>
            <li><a href="/xuanhuan/">玄幻小说</a></li>
            <li><a href="/wuxia/">武侠修真</a></li>
            <li><a href="/dushi/">都市言情</a></li>
            <li><a href="/lishi/">历史军事</a></li>
            <li><a href="/kehuan/">科幻灵异</a></li>
          </ul>
        </div>
      </div>
    </body>
    </html>"""
    page = Page(html, "https://example.test/s?q=test")
    result = extract_book_list(page, min_items=1)
    assert result.items == []


def test_extract_book_list_keeps_real_results_including_card_header():
    html = """<!doctype html>
    <html>
    <body>
      <div class="header">
        <div class="nav">
          <ul>
            <li><a href="/xuanhuan/">玄幻</a></li>
            <li><a href="/dushi/">都市</a></li>
            <li><a href="/kehuan/">科幻</a></li>
          </ul>
        </div>
      </div>
      <main class="results">
        <article class="book-card">
          <header class="card-header"><a href="/book/101/">苍穹星火</a></header>
          <p>作者：林风</p>
          <p class="intro">一段跨越星海的冒险故事，字数充足用于简介识别测试。</p>
        </article>
        <article class="book-card">
          <header class="card-header"><a href="/book/102/">山海行纪</a></header>
          <p>作者：苏墨</p>
          <p class="intro">行走山海之间的奇闻异录，字数充足用于简介识别测试。</p>
        </article>
      </main>
    </body>
    </html>"""
    page = Page(html, "https://example.test/s?q=%E6%98%9F")
    result = extract_book_list(page, min_items=1)
    assert len(result.items) == 2
    assert [item.name for item in result.items] == ["苍穹星火", "山海行纪"]
    assert "div.header" not in result.item_selector


@pytest.mark.asyncio
async def test_discover_search_rejects_header_nav_when_search_returns_empty():
    home_html = """<!doctype html>
    <html><body>
      <div class="header">
        <div class="nav">
          <ul>
            <li><a href="/xuanhuan/">玄幻</a></li>
            <li><a href="/xiuzhen/">修真</a></li>
            <li><a href="/dushi/">都市</a></li>
            <li><a href="/kehuan/">科幻</a></li>
          </ul>
        </div>
        <form action="/s" method="get">
          <input type="text" name="q" placeholder="输入书名" />
          <button type="submit">搜索</button>
        </form>
      </div>
      <div class="hot">
        <div class="item"><a href="/book/1001/">剑来测试书</a><span>作者：张三</span></div>
      </div>
    </body></html>"""
    empty_search_html = """<!doctype html>
    <html><body>
      <div class="header">
        <div class="nav">
          <ul>
            <li><a href="/">首页</a></li>
            <li><a href="/xuanhuan/">玄幻</a></li>
            <li><a href="/xiuzhen/">修真</a></li>
            <li><a href="/dushi/">都市</a></li>
            <li><a href="/chuanyue/">穿越</a></li>
            <li><a href="/wangyou/">网游</a></li>
            <li><a href="/kehuan/">科幻</a></li>
          </ul>
        </div>
      </div>
      <div class="so_list"><p>正在加载搜索结果...</p></div>
    </body></html>"""

    class FakeSearchFetcher:
        async def fetch(self, url, **kwargs):
            return FetchResult(url=url, final_url=url, status=200, text=empty_search_html)

    home_page = Page(home_html, "https://www.bigee.cc/")
    discovery = await discover_search(FakeSearchFetcher(), home_page, test_keywords=["剑来测试书", "小说"])
    assert not discovery.supported
    assert discovery.items == []
