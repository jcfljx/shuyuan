"""原创回归：书单误作正文、章节中转页、规则报告与预览不一致。"""
import time

import httpx
import pytest

from app.analyzer.body_quality import assess_body, navigation_shell
from app.analyzer.content import extract_content
from app.analyzer.discovery import inspect_page
from app.analyzer.page import Page
from app.analyzer.site import analyze_site
from app.analyzer.toc import extract_toc
from app.core.config import Settings
from app.crawler.http_client import FetchResult, HttpFetcher
from app.rule_engine.builder import build_book_source
from app.validator.rules_validator import RuleValidator
from tests.test_discovery import MemoryFetcher, ROOT, samples
from tests.test_verification_repair import make_bundle


def recommendations():
    text = '海风吹过寂静的港口，旅人重新整理行囊，准备出发寻找群山深处的古城。' * 8
    return '<title>云间书库</title><div class="wrap">' + ''.join(
        f'<dl><dt><a href="/book/{n}/">云间故事{n}</a></dt><dd><p>{text}</p></dd></dl>'
        for n in range(1, 7)) + '</div>'


SHELL = '<title>加载中……</title>加载中……<script>location.href="/userverify"+location.hash;document.cookie="x=1";</script>'


def test_long_recommendation_snippets_are_not_a_chapter():
    page = Page(recommendations(), ROOT + '/')
    assert len(page.html) > 1000
    assert not extract_content(page).ok
    assert 'chapter' not in inspect_page(page, FetchResult(url=page.url, status=200)).roles
    result = assess_body(page.html, page=page)
    assert not result.ok and '推荐/列表' in result.reason


def test_real_body_inside_large_recommendation_wrapper_is_still_found():
    text = '暮色渐深，船上的灯光映着波浪。少年低头看了看手中的罗盘，终于决定向北航行。' * 8
    html = '<h1>第一章 海港</h1><div class="wrap"><div id="content">' + ''.join(
        f'<p>{text}</p>' for _ in range(4)) + '</div>' + recommendations() + '</div>'
    content = extract_content(Page(html, ROOT + '/line?part=1'))
    assert content.ok and content.selector == '#content'
    assert '云间故事' not in content.text


def test_validator_rejects_recommendations_in_primary_and_cross_chapter_rules():
    bundle = make_bundle()
    fake = Page(recommendations(), bundle.root_url + '/book/1/chapter/1/')
    bundle.content_page = fake
    bundle.second_content_page = fake
    source = build_book_source(bundle, Settings()).book_source
    source['ruleContent'] = {'content': 'div.wrap@html'}
    report = RuleValidator(bundle).validate(source)
    for name in ('content_text', 'content_cross_page'):
        check = next(c for c in report.checks if c.name == name)
        assert check.status == 'failed' and '推荐/列表' in check.message
    assert not build_book_source(bundle, Settings(), report=report).verified


def test_report_and_preview_execute_identical_final_content_rule():
    bundle = make_bundle()
    source = build_book_source(bundle, Settings()).book_source
    # 分析器保存的文本不应成为最终规则预览的数据来源。
    bundle.content.text = '旧的分析结果'
    bundle.content.cleaned_text = '旧的分析预览'
    report = RuleValidator(bundle).validate(source)
    preview = bundle.to_site_analysis(source).content
    check = next(c for c in report.checks if c.name == 'content_text')
    assert check.status == 'passed' and preview.validated
    assert preview.char_count == check.details['char_count']
    assert preview.preview.startswith(check.details['preview'])
    assert '旧的分析' not in preview.preview


def test_catalog_non_numbered_entries_and_duplicates_have_consistent_counts():
    bundle = make_bundle()
    page = Page('<h1>星海拾遗</h1><div class="listmain"><dl>' + ''.join(
        f'<dd><a href="./{n}.html">{name}</a></dd>' for n, name in
        [(1, '第一章 海港'), (2, '第二章 出发'), (3, '完本感言'), (3, '完本感言')]) + '</dl></div>',
        bundle.root_url + '/book/123/')
    bundle.toc_page, bundle.toc = page, extract_toc(page)
    assert bundle.toc.chapter_count == 3 and bundle.toc.duplicate_urls == 1
    source = build_book_source(bundle, Settings()).book_source
    report = RuleValidator(bundle).validate(source)
    check = next(c for c in report.checks if c.name == 'toc_list')
    assert check.status == 'passed'
    assert check.details['matched_count'] == 4
    assert check.details['count'] == bundle.to_site_analysis(source).toc.chapter_count == 3


def test_chapter_redirect_shell_is_reported_as_blocked_without_executing_scripts():
    url = ROOT + '/user/verify.html#/book/1/1.html'
    assert navigation_shell(SHELL, url)
    assert not navigation_shell(SHELL, ROOT + '/ordinary-app')
    response = httpx.Response(200, text=SHELL)
    result = HttpFetcher(Settings())._build_result(ROOT + '/book/1/1.html', url, response, time.monotonic())
    assert result.blocked and not result.ok and result.needs_browser and '动态中转' in result.error


@pytest.mark.asyncio
async def test_redirected_chapters_cannot_fall_back_to_homepage_recommendations():
    pages = samples()
    pages[ROOT + '/'] = recommendations() + '<a href="/read/7">海上星图</a>'
    for key in list(pages):
        if '/line?' in key:
            pages[key] = SHELL
    bundle = await analyze_site(ROOT + '/', MemoryFetcher(pages), Settings(max_sample_pages=16), enable_explore=False)
    assert bundle.detail_fields.name == '海上星图'
    assert bundle.toc.chapter_count == 3
    assert bundle.content_page is None and not bundle.content.ok
    source = build_book_source(bundle, Settings()).book_source
    report = RuleValidator(bundle).validate(source)
    assert not report.local_parse_verified
    assert not build_book_source(bundle, Settings(), report=report).verified
    assert bundle.to_site_analysis(source).content.char_count == 0


@pytest.mark.asyncio
async def test_existing_source_retest_rejects_homepage_body_rule():
    from app.services.source_service import test_source as run_source_test

    bundle = make_bundle()
    source = build_book_source(bundle, Settings()).book_source
    source['searchUrl'] = ROOT + '/search?key={{key}}'
    source['ruleSearch'] = {'bookList': 'li', 'name': 'a@text', 'bookUrl': 'a@href'}
    source['ruleBookInfo'] = {'name': 'h1@text', 'tocUrl': '#toc@href'}
    source['ruleToc'] = {'chapterList': 'li', 'chapterName': 'a@text', 'chapterUrl': 'a@href'}
    source['ruleContent'] = {'content': 'div.wrap@html'}
    pages = {
        ROOT + '/search?key=test': '<li><a href="/book/1/">星海拾遗</a></li>',
        ROOT + '/book/1/': '<h1>星海拾遗</h1><a id="toc" href="/catalog">目录</a>',
        ROOT + '/catalog': '<ul><li><a href="/line/1">第一章 海港</a></li><li><a href="/line/2">第二章 出发</a></li></ul>',
        ROOT + '/line/1': recommendations(),
    }
    result = await run_source_test(source, Settings(), keyword='test', fetcher=MemoryFetcher(pages))
    check = next(c for c in result.report.checks if c.name == 'source_content')
    assert check.status == 'failed' and '推荐/列表' in check.message
    assert not result.verified
