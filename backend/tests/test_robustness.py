"""布局与故障组合回归，独立于真实网站域名。"""
import itertools

import httpx
import pytest

from app.analyzer.page import Page, chapter_titles_match
from app.analyzer.toc import extract_toc, read_toc_chapters, toc_rule_dict
from app.core.config import Settings
from app.crawler.http_client import FetchPolicy, HttpFetcher
from fixtures.robustness import ROOT, LAYOUTS, FAULTS, TITLES, MatrixFetcher, pages_for
from app.analyzer.discovery import SampleDiscovery
from app.crawler.http_client import FetchResult
from scripts.check_robustness import run_case


@pytest.mark.asyncio
@pytest.mark.parametrize('layout,fault,title_mode', itertools.product(LAYOUTS, FAULTS, TITLES))
async def test_mutated_sites_recover_or_reject_missing_content(layout, fault, title_mode):
    result = await run_case(layout, fault, title_mode)
    assert result['passed'], result
    assert result.get('requests', 0) <= 35


def test_lower_scoring_clean_catalog_beats_high_scoring_contaminated_group():
    real = '<div class="stream">' + ''.join(f'<a href="/1/{i}.html">第{i}章 海港</a>' for i in range(1, 9)) + '</div>'
    decoy = '<ul class="chapter-list">' + ''.join(
        f'<li><a href="/99/{i}.html">第{i}章 旧入口</a></li>' for i in range(1, 21)) + '<li><a href="/category">下一页</a></li></ul>'
    page = Page(real + decoy, 'https://robust.example/book/1/')
    toc = extract_toc(page)
    assert toc.ok and toc.chapter_count == 8
    assert all('/1/' in chapter.url for chapter in toc.chapters)


@pytest.mark.parametrize('actual,expected', [('第一章 海港（1/2）', True), ('海港', True), ('另一章 海港', False), ('海上星图', False)])
def test_title_matching_allows_formatting_but_not_unrelated_content(actual, expected):
    assert chapter_titles_match('第一章 海港', actual) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize('status,retries,budget,expected_count', [(503, 5, 2, 2), (429, 5, 10, 1), (403, 5, 10, 1)])
async def test_every_http_retry_counts_against_budget_and_restrictions_stop(monkeypatch, status, retries, budget, expected_count):
    seen = []
    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(status, text='Access denied' if status == 403 else 'temporarily unavailable')
    async with HttpFetcher(Settings(max_retries=retries, min_request_interval=0), FetchPolicy(max_requests=budget)) as fetcher:
        await fetcher._client.aclose()
        fetcher._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(fetcher, '_check_policy', lambda _: None)
        result = await fetcher.fetch('https://robust.example/')
        assert not result.ok and len(seen) == fetcher.request_count == expected_count
        if status == 503:
            assert '最大请求次数' in result.error
        else:
            assert f'HTTP {status}' in result.error


@pytest.mark.asyncio
async def test_network_retries_are_not_duplicated_by_outer_redirect_loop(monkeypatch):
    seen = []
    def handler(request):
        seen.append(str(request.url))
        raise httpx.ReadTimeout('simulated timeout')
    async with HttpFetcher(Settings(max_retries=1, min_request_interval=0), FetchPolicy(max_requests=10)) as fetcher:
        await fetcher._client.aclose()
        fetcher._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(fetcher, '_check_policy', lambda _: None)
        result = await fetcher.fetch('https://robust.example/')
        assert not result.ok and len(seen) == fetcher.request_count == 2


def test_access_diagnostics_distinguish_authentication_from_login_and_subscription():
    assert '安全认证' in HttpFetcher.access_block_message(403, '<title>Just a moment...</title>')
    assert '登录' in HttpFetcher.access_block_message(200, '<p>请登录后阅读</p>')
    assert '付费' in HttpFetcher.access_block_message(200, '<p>购买本章</p>')


@pytest.mark.asyncio
@pytest.mark.parametrize('manual_hint', [False, True])
async def test_readable_chain_beats_automatic_preference_but_preserves_explicit_book_hint(manual_hint):
    pages = pages_for()
    pages = {url: html for url, html in pages.items() if not url.startswith(ROOT + '/1/')}
    fetcher = MatrixFetcher(pages)
    preferred = ROOT + '/book/1/'
    discovery = SampleDiscovery(fetcher, Settings(max_sample_pages=16), ROOT,
        detail_url=preferred if manual_hint else '', search_samples={preferred: '海上星图'})
    page = Page(pages[ROOT + '/'], ROOT + '/')
    selected = await discovery.run([(page, FetchResult(url=page.url, final_url=page.url, status=200))], page.url)
    assert selected is not None
    if manual_hint:
        assert selected[0].page.url == preferred and not selected[2]
    else:
        assert selected[0].page.url == ROOT + '/book/2/' and len(selected[2]) >= 2
