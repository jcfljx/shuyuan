"""陌生路径、多级入口、分类误判和手动样本的端到端回归，不访问外网。"""
from __future__ import annotations

import pytest

from app.analyzer.discovery import inspect_page
from app.analyzer.page import Page
from app.analyzer.site import AnalysisError, analyze_site
from app.core.config import Settings
from app.crawler.http_client import FetchResult
from app.models.schemas import PageTypeGuess
from app.rule_engine.builder import build_book_source
from app.rule_engine.legado_parse import RuleExecutor
from fixtures.unfamiliar import INTRO, unfamiliar_pages

ROOT = 'https://novel.example'


class MemoryFetcher:
    def __init__(self, pages):
        self.pages, self.calls, self.request_count = pages, [], 0

    async def fetch(self, url, **kwargs):
        self.calls.append(url)
        self.request_count += 1
        html = self.pages.get(url)
        return FetchResult(url=url, final_url=url, status=200 if html is not None else 404,
                           text=html or '', error='' if html is not None else 'not found')


def samples():
    return unfamiliar_pages(ROOT)


async def run(url='/unknown', **kwargs):
    fetcher = MemoryFetcher(samples())
    bundle = await analyze_site(ROOT + url, fetcher, Settings(min_request_interval=0, max_sample_pages=16),
                                enable_explore=False, **kwargs)
    return bundle, fetcher


@pytest.mark.asyncio
async def test_unknown_paths_and_more_than_two_bad_candidates():
    bundle, fetcher = await run()
    assert bundle.detail_fields.name == '海上星图'
    assert bundle.detail_page.url.endswith('/read/7')
    assert bundle.toc.chapter_count == 3
    assert bundle.content.char_count > 100
    assert bundle.second_content_page is not None
    assert bundle.second_detail_fields.name == '山间来信'
    assert ROOT + '/read/fake1' in fetcher.calls and ROOT + '/read/fake2' in fetcher.calls
    assert len(fetcher.calls) < 22


@pytest.mark.asyncio
async def test_wrong_classifier_cannot_block_reverse_exploration(monkeypatch):
    monkeypatch.setattr('app.analyzer.site.guess_page_type', lambda page: PageTypeGuess(
        url=page.url, page_type='homepage', confidence=.95))
    bundle, _ = await run('/line?book=8&part=1')
    assert bundle.detail_fields.name == '山间来信'
    assert bundle.toc_page.url.endswith('section=8')
    assert bundle.page_type.page_type == 'chapter'
    assert bundle.content_page.url.endswith('book=8&part=1')


@pytest.mark.asyncio
async def test_detail_and_toc_share_roles_without_author():
    pages = samples()
    catalog = ROOT + '/switch?section=7'
    evidence = inspect_page(Page(pages[catalog], catalog), FetchResult(url=catalog, status=200))
    assert {'book_detail', 'toc'} <= set(evidence.roles)
    assert 'chapter' not in evidence.roles


@pytest.mark.asyncio
async def test_manual_samples_recover_missing_entry_and_do_not_mix_books():
    fetcher = MemoryFetcher(samples())
    bundle = await analyze_site(ROOT + '/gone', fetcher, Settings(max_sample_pages=18), enable_explore=False,
                                detail_sample_url=ROOT + '/read/7', toc_sample_url=ROOT + '/switch?section=7',
                                content_sample_url=ROOT + '/line?book=8&part=1')
    assert bundle.detail_fields.name == '海上星图'
    assert bundle.content_page.url.endswith('book=7&part=1')
    assert any('避免混用' in note for note in bundle.notes)


@pytest.mark.asyncio
async def test_manual_samples_cannot_change_site_or_access_private_host():
    fetcher = MemoryFetcher(samples())
    with pytest.raises(AnalysisError, match='同一协议'):
        await analyze_site(ROOT + '/', fetcher, Settings(), detail_sample_url='http://127.0.0.1/private')
    assert not fetcher.calls


@pytest.mark.asyncio
async def test_catalog_without_heading_gets_executable_title_rule():
    pages = samples()
    catalog = ROOT + '/switch?section=7'
    pages[catalog] = pages[catalog].replace('<h1>海上星图</h1>', '<title>海上星图_章节目录_陌生书库</title>')
    fetcher = MemoryFetcher(pages)
    bundle = await analyze_site(catalog, fetcher, Settings(max_sample_pages=16), enable_explore=False,
                                detail_sample_url=catalog)
    source = build_book_source(bundle, Settings()).book_source
    assert bundle.detail_fields.name == '海上星图'
    rule = source['ruleBookInfo']['name']
    assert RuleExecutor(pages[catalog], catalog).execute(rule).first == '海上星图'


@pytest.mark.asyncio
async def test_dynamic_shell_failure_explains_next_step():
    fetcher = MemoryFetcher({ROOT + '/': '<title>小说阅读</title><div id="app"></div><script src="/app.js"></script>'})
    with pytest.raises(AnalysisError, match='高级选项.*浏览器渲染'):
        await analyze_site(ROOT + '/', fetcher, Settings(), enable_explore=False)


@pytest.mark.asyncio
async def test_long_intro_is_not_accepted_as_chapter_text():
    url = ROOT + '/read/7'
    html = f'<h1>海上星图</h1><p>作者：林舟</p><div class="intro">简介：{INTRO * 15}</div>'
    evidence = inspect_page(Page(html, url), FetchResult(url=url, status=200))
    assert 'book_detail' in evidence.roles
    assert 'chapter' not in evidence.roles


def test_homepage_latest_chapters_from_multiple_books_are_not_one_catalog():
    from fixtures.server import homepage

    html = homepage(root='')
    evidence = inspect_page(Page(html, ROOT + '/'), FetchResult(url=ROOT + '/', status=200))
    assert 'toc' not in evidence.roles


@pytest.mark.asyncio
async def test_exploration_budget_stops_large_unrelated_link_fanout():
    navigation = ''.join(f'<a href="/opaque/{i}">候选地址{i}</a>' for i in range(100))
    pages = {ROOT + '/': navigation}
    pages.update({ROOT + f'/opaque/{i}': navigation for i in range(100)})
    fetcher = MemoryFetcher(pages)
    with pytest.raises(AnalysisError, match='探索 6 个地址'):
        await analyze_site(ROOT + '/', fetcher, Settings(max_sample_pages=6), enable_explore=False)
    # 搜索接口探测另受全局请求预算控制；页面图只再访问五个地址（入口已占一个）。
    graph_calls = [url for url in fetcher.calls if url.startswith(ROOT + '/opaque/')]
    assert len(graph_calls) == 5 and len(set(graph_calls)) == 5
