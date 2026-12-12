import json
import time
from urllib.parse import quote_plus

import httpx
import pytest

from app.analyzer.listparse import looks_like_book_url
from app.analyzer.page import Page
from app.analyzer.search import discover_search, script_search_forms
from app.analyzer.site import analyze_site
from app.analyzer.toc import extract_toc, toc_rule_dict, read_toc_chapters
from app.core.config import Settings
from app.crawler.browser import browser_available
from app.crawler.http_client import FetchPolicy, HttpFetcher
from app.crawler.url_options import WEBVIEW_SUFFIX
from app.rule_engine.builder import build_book_source
from app.rule_engine.legado_parse import RuleExecutor
from app.security.url_guard import normalize_url
from app.services.source_service import test_source as retest_source
from app.validator.rules_validator import RuleValidator
from fixtures.dynamic_reader import start_dynamic_servers
from tests.test_discovery import MemoryFetcher, ROOT


@pytest.mark.asyncio
async def test_literal_script_form_is_discovered_without_executing_scripts():
    fetcher = MemoryFetcher({ROOT + '/js/header.js': '''throw new Error('must not execute');
      const f='<form action="/s"><input type="search" name="q"></form>';''',
      ROOT + '/s?q=' + quote_plus('海港来信'): '<ul>' + ''.join(f'<li><a href="/book/{n}/">海港来信{n}</a><span>作者：林舟</span><p>简介：少年带着一封旧信出发，越过群山和海港，寻找曾经失散的同伴。</p></li>' for n in (1,2,3)) + '</ul>'})
    page = Page('<script src="https://other.example/not-read.js"></script><script src="/js/header.js"></script>', ROOT + '/')
    found = await script_search_forms(fetcher, page)
    assert found and found[0][0]['action'] == '/s'
    assert fetcher.calls == [ROOT + '/js/header.js']
    search = await discover_search(fetcher, page, test_keywords=['海港来信'])
    assert search.supported and search.template == ROOT + '/s?q={{key}}'


def test_static_javascript_login_words_do_not_block_public_asset():
    fetcher = HttpFetcher(Settings())
    response = httpx.Response(200, text='function comment(){alert("请输入验证码，登录后阅读");}',
                              headers={'Content-Type':'application/javascript'})
    result = fetcher._build_result(ROOT + '/js/site.js', ROOT + '/js/site.js', response, time.monotonic())
    assert result.ok
    denied = httpx.Response(403, text='access denied', headers={'Content-Type':'application/javascript'})
    assert not fetcher._build_result(ROOT + '/js/site.js', ROOT + '/js/site.js', denied, time.monotonic()).ok


def test_routing_fragments_survive_normalization_and_http_cache_identity():
    first, second = ROOT + '/#/book/27/', ROOT + '/#/book/28/'
    assert normalize_url(first, keep_fragment=True) == first
    assert normalize_url(ROOT + '/#top', keep_fragment=True) == ROOT + '/'
    assert looks_like_book_url(first, '海港来信')
    assert not looks_like_book_url(ROOT + '/#/book/27/1.html', '第一章 海港')
    fetcher = HttpFetcher(Settings())
    assert fetcher._cache_key('GET', first) != fetcher._cache_key('GET', second)
    assert fetcher._cache_key('GET', ROOT + '/api/item') != fetcher._cache_key('GET', ROOT + '/api/item/')


def test_json_id_regex_rule_produces_complete_webview_book_address():
    rule = '$.id##^(\\d+)$##https://reader.example/#/book/$1/' + WEBVIEW_SUFFIX
    result = RuleExecutor('{"id":27}', ROOT).execute(rule)
    assert result.first == 'https://reader.example/#/book/27/' + WEBVIEW_SUFFIX


def test_reversed_hash_catalog_exports_chronological_chapters():
    page = Page('<ul class="toc">' + ''.join(f'<li><a href="/#/book/27/{n}.html">第{n}章 海港</a></li>'
                for n in (4,3,2,1)) + '</ul>', ROOT + '/#/book/27/')
    toc = extract_toc(page)
    assert toc.reversed_order
    rules = toc_rule_dict(toc)
    assert rules['chapterList'].startswith('-')
    chapters, _ = read_toc_chapters(page, rules)
    assert chapters[0].title == '第1章 海港'


def test_digit_style_chinese_chapter_numbers_keep_catalog_order():
    page = Page('<ul>' + ''.join(f'<li><a href="/book/27/{n}.html">第{name}章 海港</a></li>'
        for n, name in [(100,'一零零'), (99,'九九'), (98,'九八')]) + '</ul>', ROOT + '/book/27/')
    toc = extract_toc(page)
    assert toc.reversed_order
    chapters, _ = read_toc_chapters(page, toc_rule_dict(toc))
    assert chapters[0].url.endswith('/98.html')


@pytest.mark.asyncio
@pytest.mark.skipif(not browser_available(), reason='requires packaged browser driver and system Edge/Chrome')
async def test_real_dynamic_search_export_and_existing_source_retest():
    source_server, reader = start_dynamic_servers(with_search=True)
    root = f'http://127.0.0.1:{source_server.server_address[1]}'
    hosts = [f'127.0.0.1:{s.server_address[1]}' for s in (source_server, reader)]
    settings = Settings(min_request_interval=0, max_sample_pages=12, browser_timeout=15,
                        test_mode=True, allowed_test_hosts=hosts)
    try:
        async with HttpFetcher(settings, FetchPolicy(test_mode=True, allowed_test_hosts=hosts,
                               allow_browser=True, max_requests=60)) as fetcher:
            bundle = await analyze_site(root, fetcher, settings, enable_explore=False)
            assert bundle.search.supported and bundle.search.json_books
            assert bundle.detail_fields.name == '海港来信'
            assert bundle.second_detail_fields.name == '海港旧事'
            source = build_book_source(bundle, settings).book_source
            report = RuleValidator(bundle).validate(source)
            assert next(c for c in report.checks if c.name == 'search_result').status == 'passed'
            assert next(c for c in report.checks if c.name == 'detail_cross_page').status == 'passed'
            assert report.local_parse_verified
            # 使用导出的搜索/详情/目录/正文请求重新检测，不依赖分析器的字段。
            tested = await retest_source(source, settings, keyword='海港来信', test_mode=True)
            assert tested.verified, [c.message for c in tested.report.checks if c.status != 'passed']
            assert fetcher.request_count <= 60
    finally:
        for server in (source_server, reader):
            server.shutdown()
            server.server_close()
