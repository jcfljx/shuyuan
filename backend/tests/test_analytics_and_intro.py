"""回归：统计脚本误报访问限制、导航误作书名、首章与简介摘录重合。"""
import pytest

from app.analyzer.body_quality import assess_body
from app.analyzer.listparse import extract_simple_book_links
from app.analyzer.page import Page
from app.analyzer.search import sample_keywords
from app.core.config import Settings
from app.crawler.http_client import HttpFetcher
from app.rule_engine.builder import build_book_source
from app.validator.rules_validator import RuleValidator
from tests.test_discovery import MemoryFetcher, ROOT
from tests.test_verification_repair import make_bundle


INTRO = '清晨的海港，少年展开了祖父留下的地图，决定去寻找群山之间失落的城池。' * 5
BODY = INTRO + '潮水渐渐退去，他与同伴一起修好了旧船，装好远行所需的行囊，迎着日光出发了。' * 20


def test_analytics_and_inactive_script_strings_do_not_block_real_pages():
    html = '<h1>第一章 海港</h1><div id="content">' + BODY + '</div>' + '''
    <script src="https://static.cloudflareinsights.com/beacon.min.js"></script>
    <script>const prompt = "请输入验证码 captcha cf-challenge";</script>
    <template>登录后阅读</template>'''
    assert not HttpFetcher.detect_access_block(200, html)


@pytest.mark.parametrize('status,html', [
    (200, '<title>Just a moment...</title><p>Checking your browser</p>'),
    (200, '<form id="challenge-form"></form>'),
    (200, '<p>请输入验证码</p>'),
    (200, '<p>登录后阅读</p>'),
    (200, 'Access denied'),
    (403, '<h1>Forbidden</h1>'),
    (429, '<p>Too many requests</p>'),
])
def test_real_access_restrictions_remain_blocked(status, html):
    assert HttpFetcher.detect_access_block(status, html)


def test_category_navigation_is_not_a_book_candidate_or_search_keyword():
    page = Page('<div class="nav"><a href="/nvsheng/">女生</a><a href="/xuanhuan/">玄幻</a></div>'
                '<nav><a href="/dushi/">都市</a></nav>'
                '<div class="book"><a href="/book/5/">海港星图</a></div>', ROOT + '/')
    assert extract_simple_book_links(page) == [('海港星图', ROOT + '/book/5/')]
    assert sample_keywords(page) == ['海港星图', '小说']


def test_intro_excerpt_requires_known_chapter_heading_and_additional_body():
    page = Page('<h1>第一章 海港</h1><div id="content">' + BODY + '</div>', ROOT + '/book/5/1.html')
    assert assess_body(BODY, page=page, intro=INTRO, expected_title='第一章 海港').ok
    assert not assess_body(BODY, page=page, intro=INTRO).ok
    assert not assess_body(BODY, page=page, intro=INTRO, expected_title='第二章 出发').ok
    assert not assess_body(INTRO, page=page, intro=INTRO, expected_title='第一章 海港').ok


def excerpt_bundle():
    bundle = make_bundle()
    bundle.detail_fields.intro = INTRO
    title = bundle.toc.chapters[0].title
    bundle.content_page = Page('<h1>' + title + '</h1><div id="content">' + BODY + '</div>', bundle.toc.chapters[0].url)
    return bundle


def test_report_and_preview_accept_real_first_chapter_excerpt_together():
    bundle = excerpt_bundle()
    source = build_book_source(bundle, Settings()).book_source
    source['ruleContent']['content'] = '#content@html'
    report = RuleValidator(bundle).validate(source)
    check = next(c for c in report.checks if c.name == 'content_text')
    preview = bundle.to_site_analysis(source).content
    assert check.status == 'passed' and preview.validated
    assert check.details['char_count'] == preview.char_count == len(BODY)
    # 只有相同章节标题，地址却不属于这本书的目录，不足以放行简介重合。
    bundle.content_page = Page(bundle.content_page.html, ROOT + '/unrelated')
    assert bundle.expected_chapter_title(bundle.content_page) == ''
    check = next(c for c in RuleValidator(bundle).validate(source).checks if c.name == 'content_text')
    assert check.status == 'failed'


@pytest.mark.asyncio
async def test_existing_export_retest_uses_actual_toc_title_for_intro_excerpt():
    from app.services.source_service import test_source as retest

    source = {
        'bookSourceName': '海港书库', 'bookSourceUrl': ROOT,
        'searchUrl': ROOT + '/search?key={{key}}',
        'ruleSearch': {'bookList': 'li', 'name': 'a@text', 'bookUrl': 'a@href'},
        'ruleBookInfo': {'name': 'h1@text', 'intro': '#intro@text'},
        'ruleToc': {'chapterList': 'li', 'chapterName': 'a@text', 'chapterUrl': 'a@href'},
        'ruleContent': {'content': '#content@html'},
    }
    pages = {
        ROOT + '/search?key=test': '<li><a href="/book/5/">海港星图</a></li>',
        ROOT + '/book/5/': '<h1>海港星图</h1><div id="intro">' + INTRO + '</div>'
            '<li><a href="/chapter1">第一章 海港</a></li>',
        ROOT + '/chapter1': '<h1>第一章 海港</h1><div id="content">' + BODY + '</div>',
    }
    result = await retest(source, Settings(), keyword='test', fetcher=MemoryFetcher(pages))
    check = next(c for c in result.report.checks if c.name == 'source_content')
    assert check.status == 'passed' and result.verified
    pages[ROOT + '/chapter1'] = '<h1>第一章 海港</h1><div id="content">' + INTRO + '</div>'
    result = await retest(source, Settings(), keyword='test', fetcher=MemoryFetcher(pages))
    check = next(c for c in result.report.checks if c.name == 'source_content')
    assert check.status == 'failed' and not result.verified
