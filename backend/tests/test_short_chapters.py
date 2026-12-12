"""原创回归：单字章节、双标题页面、标题规则与目录一致性。"""
import pytest

from app.analyzer.content import extract_content
from app.analyzer.page import Page
from app.analyzer.toc import extract_toc, read_toc_chapters, toc_rule_dict, _looks_like_chapter
from app.core.config import Settings
from app.rule_engine.builder import build_book_source
from app.rule_engine.legado_parse import RuleExecutor
from app.validator.rules_validator import RuleValidator
from app.analyzer.site import _collect_explore_kinds
from tests.test_verification_repair import make_bundle


ROOT = 'https://fiction.example'
TEXT = '晨光照亮了安静的港口，少年展开地图，与伙伴一起乘船前往远方的山谷。' * 30


def test_single_character_chapter_names_are_kept_when_urls_confirm_chapters():
    names = ['一', '二（海港）', '三（出发）', '四', '五', '六', '七', '八', '九', '十', '十一', '终']
    html = '<ul class="chapters">' + ''.join(
        f'<li><a href="/213/213121/{100 + n}.html">{name}</a></li>' for n, name in enumerate(names)) + '</ul>'
    page = Page(html, ROOT + '/213/213121/')
    result = extract_toc(page)
    chapters, stats = read_toc_chapters(page, toc_rule_dict(result))
    assert result.ok and result.chapter_count == len(names)
    assert [ch.title for ch in chapters] == names
    assert stats['matched_count'] == len(names) and stats['invalid_count'] == 0


@pytest.mark.parametrize('url,title', [('/1/100.html', '一'), ('/#/book/1/100.html', '序'), ('/1/101.html', '1')])
def test_short_titles_with_numeric_chapter_urls(url, title):
    assert _looks_like_chapter(ROOT + url, title)


@pytest.mark.parametrize('url,title', [('/category', '书'), ('/read', '读'), ('/1/100.html', ''), ('/1/100.html', '下一页')])
def test_navigation_and_empty_names_remain_invalid(url, title):
    assert not _looks_like_chapter(ROOT + url, title)


@pytest.mark.parametrize('heading', ['一', '海港', '第一章 海港'])
def test_chapter_heading_near_body_wins_over_book_name_in_header(heading):
    page = Page('<div class="head"><div class="nav_name"><h1>星海拾遗</h1></div></div>'
                '<section class="reader"><h1>' + heading + '</h1><div id="novelcontent">' + TEXT + '</div></section>',
                ROOT + '/213/213121/100.html')
    content = extract_content(page)
    assert content.ok and content.title == heading
    assert RuleExecutor(page.html, page.url).execute(content.title_selector).first == heading


def test_book_heading_alone_does_not_export_as_optional_chapter_title():
    page = Page('<header><h1>星海拾遗</h1></header><div id="novelcontent">' + TEXT + '</div>', ROOT + '/1/100.html')
    content = extract_content(page)
    assert content.ok and not content.title_selector


def test_validator_does_not_mark_book_name_rule_as_correct_chapter_title():
    bundle = make_bundle()
    chapter = bundle.toc.chapters[0]
    bundle.content_page = Page('<header><h1>星海拾遗</h1></header><h1 id="chapter-title">' + chapter.title + '</h1>'
                               '<div id="content">' + TEXT + '</div>', chapter.url)
    bundle.content = extract_content(bundle.content_page)
    source = build_book_source(bundle, Settings()).book_source
    good = next(c for c in RuleValidator(bundle).validate(source).checks if c.name == 'content_title')
    assert good.status == 'passed'
    source['ruleContent']['title'] = 'header h1@text'
    bad = next(c for c in RuleValidator(bundle).validate(source).checks if c.name == 'content_title')
    assert bad.status == 'partial' and '与目录不一致' in bad.message


def test_explore_skips_category_index_and_duplicate_category_labels():
    page = Page('<a href="/sort/">分类</a><a href="/full/1/">完本</a>'
                '<a href="/sort/3_1/">言情小说</a><a href="/book/5/">言情小说</a>', ROOT)
    kinds = _collect_explore_kinds(page)
    assert [(k.name, k.url) for k in kinds] == [('完本', ROOT + '/full/1/'), ('言情小说', ROOT + '/sort/3_1/')]
