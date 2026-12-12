"""回归：按表单字符集发送搜索，导出与独立复测不双重转义。"""
import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.analyzer.page import Page
from app.analyzer.listparse import extract_book_list
from app.analyzer.search import discover_search, form_templates, _resolve_placeholders
from app.analyzer.site import AnalysisBundle
from app.core.config import Settings
from app.crawler.http_client import FetchPolicy, HttpFetcher, decode_html
from app.services.source_service import test_source as retest
from app.rule_engine.legado_parse import RuleExecutor


ROOT = 'https://fiction.example'
FORM = '<form action="/search" method="post"><input name="s"><input type="hidden" name="type" value="articlename"></form>'
RESULT = '<div class="books">' + ''.join(
    f'<div class="book"><h3><a href="/book/{i}/">海港故事{i}</a></h3><p>作者：林舟</p></div>' for i in range(1, 4)) + '</div>'


@pytest.mark.parametrize('encoding', ['utf-8', 'gbk', 'gb18030', 'big5'])
def test_form_declared_charset_is_used_for_placeholder_and_export(encoding):
    page = Page(FORM, ROOT, encoding=encoding)
    template, method, body, meta = form_templates(page, page.soup.form)
    assert meta['charset'] == encoding
    payload = _resolve_placeholders(body, '海港', charset=encoding)
    assert parse_qs(payload, encoding=encoding)['s'] == ['海港']
    assert '%25' not in payload


def test_accept_charset_overrides_document_encoding_for_get_and_hidden_values():
    page = Page(FORM.replace('method="post"', 'method="get" accept-charset="UTF-8"'), ROOT, encoding='gbk')
    template, method, _, meta = form_templates(page, page.soup.form)
    assert method == 'GET' and meta['charset'] == 'utf-8'
    assert '%E6%B5%B7' in _resolve_placeholders(template, '海港', charset=meta['charset'])


def test_declared_encoding_and_utf8_are_decoded_before_charset_guessing(monkeypatch):
    import charset_normalizer
    calls = []
    monkeypatch.setattr(charset_normalizer, 'from_bytes', lambda *args: calls.append(args))
    text = '<meta charset="gbk"><h1>海港故事船</h1>'
    assert decode_html(text.encode('gbk')) == (text, 'gbk')
    # 声明错误时严格 UTF-8 仍可解码，不能由通用猜测器将中文误认成希腊文。
    assert decode_html(text.encode('utf-8')) == (text, 'utf-8')
    assert not calls


def test_large_repeated_search_result_list_keeps_all_books():
    html = '<ul class="books">' + ''.join(
        f'<li><a href="/book/{i}/">海港故事{i}</a><span>作者：远行的林舟 分类：幻想小说</span></li>' for i in range(1, 251)) + '</ul>'
    parsed = extract_book_list(Page(html, ROOT))
    assert len(parsed.items) == 250
    assert len(RuleExecutor(html, ROOT).select_elements(parsed.item_selector)) == 250


@pytest.mark.asyncio
async def test_discovery_export_and_fresh_retest_send_the_same_encoded_post_body(monkeypatch):
    seen = []

    def handler(req):
        if req.url.path == '/search':
            seen.append(req.content)
            assert req.headers['content-type'].startswith('application/x-www-form-urlencoded')
            assert parse_qs(req.content.decode('ascii'), encoding='gbk')['s'] == ['海港']
            assert b'%25' not in req.content
            return httpx.Response(200, text=RESULT)
        if req.url.path == '/book/1/':
            return httpx.Response(200, text='<h1>海港故事1</h1><p>作者：林舟</p><ul class="chapters">'
                '<li><a href="/1/101.html">一</a></li><li><a href="/1/102.html">二</a></li></ul>')
        if req.url.path == '/1/101.html':
            return httpx.Response(200, text='<h1>一</h1><div id="content">' + '海风吹过港口，少年与伙伴再次整理行囊，迎着晨光扬帆出发。' * 20 + '</div>')
        return httpx.Response(404)

    settings = Settings(max_retries=0, min_request_interval=0)
    policy = FetchPolicy(max_requests=10)
    page = Page(FORM, ROOT + '/', encoding='gbk')
    async with HttpFetcher(settings, policy) as fetcher:
        await fetcher._client.aclose()
        fetcher._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(fetcher, '_check_policy', lambda _: None)
        search = await discover_search(fetcher, page, test_keywords=['海港'])
        assert search.supported and search.charset == 'gbk'
        source = {
            'bookSourceName': '海港书库', 'bookSourceUrl': ROOT,
            'searchUrl': AnalysisBundle(search=search).search_url(),
            'ruleSearch': {'bookList': 'div.book', 'name': 'h3 a@text', 'bookUrl': 'h3 a@href'},
            'ruleBookInfo': {'name': 'h1@text'},
            'ruleToc': {'chapterList': 'ul.chapters > li', 'chapterName': 'a@text', 'chapterUrl': 'a@href'},
            'ruleContent': {'content': '#content@html'},
        }
        options = json.loads(source['searchUrl'].split(',', 1)[1])
        assert options['method'] == 'POST' and options['charset'] == 'gbk'
        # 独立检测不使用生成阶段缓存。
        async with HttpFetcher(settings, policy) as fresh:
            await fresh._client.aclose()
            fresh._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            monkeypatch.setattr(fresh, '_check_policy', lambda _: None)
            result = await retest(source, settings, keyword='海港', fetcher=fresh)
            assert result.verified
    assert len(seen) == 2 and seen[0] == seen[1]
