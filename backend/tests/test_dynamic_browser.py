import re

import pytest

from app.analyzer.discovery import _key
from app.analyzer.page import Page
from app.analyzer.site import analyze_site
from app.core.config import Settings
from app.crawler.browser import BrowserPage, browser_available
from app.crawler.http_client import FetchPolicy, FetchResult, HttpFetcher
from app.crawler.url_options import WEBVIEW_SUFFIX, split_url_options
from app.rule_engine.builder import build_book_source
from app.validator.rules_validator import RuleValidator
from fixtures.dynamic_reader import start_dynamic_servers
from tests.test_discovery import MemoryFetcher, ROOT, samples


def test_webview_url_options_and_hash_identities():
    url, options = split_url_options('https://reader.example/#/book/1/2.html' + WEBVIEW_SUFFIX)
    assert url.endswith('#/book/1/2.html') and options['webView']
    assert _key(url) != _key(url.replace('/2.html', '/3.html'))
    assert Page('', url).absolute('#/book/1/3.html').endswith('#/book/1/3.html')
    assert _key(url + WEBVIEW_SUFFIX) == _key(url)


@pytest.mark.parametrize('options', ['{"webView":"true"}', '{"webView":true,"webJs":"alert(1)"}',
                                    '{"webViewDelayTime":-1}', '{"webViewDelayTime":true}'])
def test_unsupported_webview_options_are_rejected(options):
    with pytest.raises(ValueError):
        split_url_options(ROOT + '/chapter, ' + options)


@pytest.mark.asyncio
async def test_cross_site_browser_chapters_keep_two_distinct_sample_identities():
    class RenderedFetcher(MemoryFetcher):
        async def fetch(self, url, **kwargs):
            result = await super().fetch(url, **kwargs)
            if '/line?' in url:
                result.final_url = 'https://reader.example/#' + url.removeprefix(ROOT)
                result.used_browser = True
            return result

    bundle = await analyze_site(ROOT + '/unknown', RenderedFetcher(samples()), Settings(max_sample_pages=16), enable_explore=False)
    assert bundle.content_uses_browser
    assert bundle.content_page.url != bundle.second_content_page.url
    source = build_book_source(bundle, Settings()).book_source
    assert '"webView":true' in source['ruleToc']['chapterUrl']
    report = RuleValidator(bundle).validate(source)
    assert report.local_parse_verified
    assert next(c.status for c in report.checks if c.name == 'content_cross_page') == 'passed'
    # 删除导出的加载选项后，不能拿已渲染的样本冒充普通 HTTP 规则已通过。
    source['ruleToc']['chapterUrl'] = bundle.toc.chapter_url_rule
    assert not RuleValidator(bundle).validate(source).local_parse_verified


@pytest.mark.asyncio
async def test_foreign_browser_page_with_wrong_chapter_title_is_rejected():
    class WrongFetcher(MemoryFetcher):
        async def fetch(self, url, **kwargs):
            result = await super().fetch(url, **kwargs)
            if '/line?' in url:
                result.text = re.sub(r'<h1>.*?</h1>', '<h1>第九十九章 不相干的书</h1>', result.text)
                result.final_url = 'https://reader.example/#' + url.removeprefix(ROOT)
                result.used_browser = True
            return result
    bundle = await analyze_site(ROOT + '/unknown', WrongFetcher(samples()), Settings(max_sample_pages=16), enable_explore=False)
    assert not bundle.content.ok and any('不一致' in n for n in bundle.notes)


@pytest.mark.asyncio
async def test_browser_failure_counts_requests_and_captcha_never_falls_back(monkeypatch):
    import app.crawler.browser as browser
    async def failed(url, **kwargs):
        kwargs['request_counter']['n'] = 4
        raise RuntimeError('render failed')
    monkeypatch.setattr(browser, 'render_page', failed)
    fetcher = HttpFetcher(Settings(), FetchPolicy(allow_browser=True, max_requests=10))
    monkeypatch.setattr(fetcher, '_check_policy', lambda url: None)
    assert not (await fetcher.render_with_browser(ROOT)).ok
    assert fetcher.request_count == 4
    async def blocked(url, **kwargs):
        return FetchResult(url=url, final_url=url, status=403, blocked=True, error='请输入验证码', text='captcha')
    monkeypatch.setattr(fetcher, '_fetch_with_redirects', blocked)
    response = await fetcher.fetch(ROOT)
    assert response.blocked and fetcher.browser_count == 1


@pytest.mark.asyncio
@pytest.mark.skipif(not browser_available(), reason='requires packaged Playwright and Edge/Chrome')
async def test_real_browser_dynamic_cross_site_chain_and_export_roundtrip():
    source_server, reader = start_dynamic_servers()
    root = f'http://127.0.0.1:{source_server.server_address[1]}'
    hosts = [f'127.0.0.1:{server.server_address[1]}' for server in (source_server, reader)]
    try:
        async with HttpFetcher(Settings(min_request_interval=0, browser_timeout=15),
                               FetchPolicy(test_mode=True, allowed_test_hosts=hosts, allow_browser=True, max_requests=50)) as fetcher:
            bundle = await analyze_site(root, fetcher, Settings(max_sample_pages=8), enable_explore=False)
            assert bundle.content_uses_browser and bundle.content.char_count > 100
            assert bundle.second_content_page.url != bundle.content_page.url
            source = build_book_source(bundle, Settings()).book_source
            report = RuleValidator(bundle).validate(source)
            assert report.local_parse_verified
            assert bundle.to_site_analysis(source).content.validated
            response = await fetcher.fetch(root + '/chapter/1' + WEBVIEW_SUFFIX)
            assert response.used_browser and response.from_cache
            assert fetcher.request_count <= 50
    finally:
        for server in (source_server, reader):
            server.shutdown()
            server.server_close()


@pytest.mark.asyncio
@pytest.mark.skipif(not browser_available(), reason='requires packaged Playwright and Edge/Chrome')
async def test_browser_navigation_cannot_reach_an_unapproved_private_server():
    source_server, reader = start_dynamic_servers()
    root = f'http://127.0.0.1:{source_server.server_address[1]}'
    try:
        policy = FetchPolicy(test_mode=True, allowed_test_hosts=[f'127.0.0.1:{source_server.server_address[1]}'], allow_browser=True)
        async with HttpFetcher(Settings(min_request_interval=0, browser_timeout=10), policy) as fetcher:
            response = await fetcher.fetch(root + '/chapter/1')
            assert not response.ok and '内网' in response.error
            assert reader.read_requests == 0
    finally:
        for server in (source_server, reader):
            server.shutdown()
            server.server_close()
