"""用隔离的系统浏览器加载普通动态页面，不复用用户资料。"""
from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path
import time
from dataclasses import dataclass, field
from html import escape
from typing import Any
from urllib.parse import urljoin

from app.security.url_guard import check_url, origin_of


class BrowserUnavailable(RuntimeError):
    pass


class BrowserAccessBlocked(RuntimeError):
    pass


@dataclass
class BrowserPage:
    html: str
    url: str
    requests: int
    captured_json: list[dict[str, Any]] = field(default_factory=list)


def system_browser() -> str:
    for base in (os.environ.get('PROGRAMFILES(X86)'), os.environ.get('PROGRAMFILES'), os.environ.get('LOCALAPPDATA')):
        if base:
            for relative in ('Microsoft/Edge/Application/msedge.exe', 'Google/Chrome/Application/chrome.exe'):
                path = Path(base) / relative
                if path.is_file():
                    return str(path)
    return ''


def browser_available() -> bool:
    return importlib.util.find_spec('playwright') is not None and bool(system_browser())


def _render(
    url: str,
    timeout: float,
    max_resources: int,
    test_mode: bool,
    allowed_test_hosts: list[str],
    user_agent: str,
    counter: dict,
    *,
    capture_xhr: bool = False,
    allow_fake_ip: bool = False,
    proxy_url: str = '',
) -> BrowserPage:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise BrowserUnavailable('此版本未包含浏览器组件，请安装新版完整安装包') from exc
    executable = system_browser()
    if not executable:
        raise BrowserUnavailable('未找到 Microsoft Edge 或 Chrome，无法加载动态页面')
    from app.analyzer.content import extract_content
    from app.analyzer.page import Page
    from app.crawler.http_client import HttpFetcher
    from app.analyzer.discovery import inspect_page
    from app.crawler.http_client import FetchResult
    from app.core.config import CACHE_DIR

    runtime_temp = CACHE_DIR / 'browser-temp'
    runtime_temp.mkdir(parents=True, exist_ok=True)
    os.environ['TEMP'] = os.environ['TMP'] = str(runtime_temp)

    seen = 0
    forbidden = []
    captured_json: list[dict[str, Any]] = []
    try:
        base_origin = origin_of(url)
    except ValueError:
        base_origin = ''
    with sync_playwright() as pw:
        launch_kwargs: dict[str, Any] = {'executable_path': executable, 'headless': True}
        if proxy_url:
            launch_kwargs['proxy'] = {'server': proxy_url}
        browser = pw.chromium.launch(**launch_kwargs)
        try:
            context = browser.new_context(user_agent=user_agent or None, service_workers='block')
            context.set_default_timeout(timeout * 1000)
            page = context.new_page()

            def route_request(route):
                nonlocal seen
                request = route.request
                if request.method not in {'GET', 'HEAD', 'POST'} or seen >= max_resources:
                    route.abort()
                    return
                safe = check_url(
                    request.url,
                    test_mode=test_mode,
                    allowed_test_hosts=allowed_test_hosts,
                    allow_fake_ip=allow_fake_ip,
                    proxy_mode=bool(proxy_url),
                )
                if not safe.allowed:
                    if request.is_navigation_request():
                        forbidden.append(safe.reason)
                    route.abort()
                    return
                if request.resource_type in {'media', 'font'}:
                    route.abort()
                    return
                seen += 1
                counter['n'] = seen
                try:
                    response = route.fetch(max_redirects=0, timeout=min(timeout * 1000, 20000))
                    target = response.headers.get('location', '')
                    if response.status in {301, 302, 303, 307, 308} and target:
                        target = urljoin(request.url, target)
                        checked = check_url(
                            target,
                            test_mode=test_mode,
                            allowed_test_hosts=allowed_test_hosts,
                            allow_fake_ip=allow_fake_ip,
                            proxy_mode=bool(proxy_url),
                        )
                        if not checked.allowed:
                            forbidden.append(checked.reason)
                            route.abort()
                            return
                        # 将已检查的跳转交还浏览器为一次新导航，确保下一跳仍经过路由检查。
                        route.fulfill(status=200, content_type='text/html',
                            body='<meta http-equiv="refresh" content="0;url=' + escape(target, quote=True) + '">')
                    else:
                        if request.is_navigation_request() and response.status in {401, 402, 403, 429, 451}:
                            forbidden.append(f'页面拒绝访问（HTTP {response.status}）')
                            route.abort()
                        else:
                            # P3-2（默认关闭）：仅在显式开启 capture_xhr 时记录同源公开 JSON 响应（不读 Cookie/Token）
                            if capture_xhr and response.status == 200 and len(captured_json) < 20:
                                try:
                                    req_origin = origin_of(request.url)
                                except ValueError:
                                    req_origin = ''
                                ctype = (response.headers.get('content-type') or '').lower()
                                if req_origin and req_origin == base_origin and (
                                    'json' in ctype or request.resource_type in {'xhr', 'fetch'}
                                ):
                                    raw_body = response.body()
                                    if raw_body and len(raw_body) <= 512_000:
                                        text_body = raw_body.decode('utf-8', 'replace').strip()
                                        if text_body.startswith(('{', '[')):
                                            captured_json.append(
                                                {
                                                    'url': request.url,
                                                    'method': request.method,
                                                    'status': 200,
                                                    'mime_type': ctype or 'application/json',
                                                    'html': text_body,
                                                    'is_json': True,
                                                }
                                            )
                            route.fulfill(response=response)
                except Exception:
                    route.abort()

            context.route('**/*', route_request)
            deadline = time.monotonic() + timeout
            metadata_since = None
            page.goto(url, wait_until='domcontentloaded', timeout=timeout * 1000)
            while time.monotonic() < deadline:
                if forbidden:
                    raise BrowserAccessBlocked(forbidden[0])
                try:
                    html = page.content()
                    if HttpFetcher.detect_access_block(200, html):
                        raise BrowserAccessBlocked('页面要求验证码、登录或付费，停止自动加载')
                    evidence = inspect_page(Page(html, page.url), FetchResult(url=page.url, status=200))
                    if ('chapter' in evidence.roles and evidence.content.char_count >= 100) or (
                        'book_detail' in evidence.roles and evidence.toc.ok
                    ):
                        return BrowserPage(html, page.url, seen, captured_json=captured_json)
                    if 'book_detail' in evidence.roles and evidence.fields.author and (
                        evidence.fields.cover_url or len(evidence.fields.intro) >= 30
                    ):
                        metadata_since = metadata_since or time.monotonic()
                        if time.monotonic() - metadata_since >= 3:
                            return BrowserPage(html, page.url, seen, captured_json=captured_json)
                except BrowserAccessBlocked:
                    raise
                except Exception:
                    # 正常跨页导航会短暂销毁旧 DOM，等待新页面。
                    pass
                page.wait_for_timeout(250)
            raise BrowserUnavailable('浏览器已打开页面，但超时前未出现可验证的正文；请使用辅助 HTML 或 HAR')
        finally:
            browser.close()


async def render_page(
    url: str,
    *,
    timeout: float = 30,
    max_resources: int = 60,
    test_mode: bool = False,
    allowed_test_hosts: list[str] | None = None,
    user_agent: str = '',
    request_counter: dict | None = None,
    capture_xhr: bool = False,
    allow_fake_ip: bool = False,
    proxy_url: str = '',
) -> BrowserPage:
    # Windows 的服务事件循环不一定支持子进程，使用独立线程。
    return await asyncio.to_thread(
        _render,
        url,
        timeout,
        max_resources,
        test_mode,
        allowed_test_hosts or [],
        user_agent,
        request_counter if request_counter is not None else {},
        capture_xhr=capture_xhr,
        allow_fake_ip=allow_fake_ip,
        proxy_url=proxy_url,
    )


def _probe_search_sync(
    url: str,
    keywords: list[str],
    timeout: float,
    max_resources: int,
    test_mode: bool,
    allowed_test_hosts: list[str],
    user_agent: str,
    counter: dict,
    *,
    allow_fake_ip: bool = False,
    proxy_url: str = '',
) -> list[dict[str, Any]]:
    """P3-2（默认关闭）：对无 <form> 站点在无头浏览器中输入关键词并捕获跳转 URL / 公开 JSON。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise BrowserUnavailable('此版本未包含浏览器组件，请安装新版完整安装包') from exc
    executable = system_browser()
    if not executable:
        raise BrowserUnavailable('未找到 Microsoft Edge 或 Chrome，无法执行浏览器搜索交互')

    from app.core.config import CACHE_DIR

    runtime_temp = CACHE_DIR / 'browser-temp'
    runtime_temp.mkdir(parents=True, exist_ok=True)
    os.environ['TEMP'] = os.environ['TMP'] = str(runtime_temp)

    seen = 0
    results: list[dict[str, Any]] = []
    try:
        base_origin = origin_of(url)
    except ValueError:
        return []

    input_selectors = (
        'input[type="search"]',
        'input[placeholder*="搜索"]',
        'input[placeholder*="书名"]',
        'input[placeholder*="关键词"]',
        'input[name*="search" i]',
        'input[name="q" i]',
        'input[name="key" i]',
        'input[name="keyword" i]',
        'input[type="text"]',
    )
    with sync_playwright() as pw:
        launch_kwargs: dict[str, Any] = {'executable_path': executable, 'headless': True}
        if proxy_url:
            launch_kwargs['proxy'] = {'server': proxy_url}
        browser = pw.chromium.launch(**launch_kwargs)
        try:
            for kw in keywords[:2]:
                kw_json: list[dict[str, Any]] = []
                context = browser.new_context(user_agent=user_agent or None, service_workers='block')
                context.set_default_timeout(timeout * 1000)
                page = context.new_page()

                def route_request(route):
                    nonlocal seen
                    req = route.request
                    if req.method not in {'GET', 'HEAD', 'POST'} or seen >= max_resources:
                        route.abort()
                        return
                    safe = check_url(
                        req.url,
                        test_mode=test_mode,
                        allowed_test_hosts=allowed_test_hosts,
                        allow_fake_ip=allow_fake_ip,
                        proxy_mode=bool(proxy_url),
                    )
                    if not safe.allowed or req.resource_type in {'media', 'font', 'image'}:
                        route.abort()
                        return
                    seen += 1
                    counter['n'] = seen
                    try:
                        resp = route.fetch(max_redirects=0, timeout=min(timeout * 1000, 15000))
                        if resp.status == 200 and len(kw_json) < 10:
                            try:
                                r_origin = origin_of(req.url)
                            except ValueError:
                                r_origin = ''
                            ctype = (resp.headers.get('content-type') or '').lower()
                            if r_origin == base_origin and ('json' in ctype or req.resource_type in {'xhr', 'fetch'}):
                                raw_b = resp.body()
                                if raw_b and len(raw_b) <= 512_000:
                                    txt = raw_b.decode('utf-8', 'replace').strip()
                                    if txt.startswith(('{', '[')):
                                        kw_json.append(
                                            {
                                                'url': req.url,
                                                'method': req.method,
                                                'status': 200,
                                                'mime_type': ctype or 'application/json',
                                                'html': txt,
                                                'is_json': True,
                                            }
                                        )
                        route.fulfill(response=resp)
                    except Exception:
                        route.abort()

                context.route('**/*', route_request)
                try:
                    page.goto(url, wait_until='domcontentloaded', timeout=timeout * 1000)
                    target_input = None
                    for sel in input_selectors:
                        loc = page.locator(sel).first
                        if loc.count() > 0 and loc.is_visible():
                            target_input = loc
                            break
                    if target_input is None:
                        context.close()
                        break
                    target_input.fill(kw)
                    target_input.press('Enter')
                    page.wait_for_timeout(1800)
                    results.append(
                        {
                            'keyword': kw,
                            'final_url': page.url,
                            'html': page.content(),
                            'captured_json': kw_json,
                        }
                    )
                finally:
                    context.close()
        finally:
            browser.close()
    return results


async def probe_search_in_browser(
    url: str,
    keywords: list[str],
    *,
    timeout: float = 20,
    max_resources: int = 40,
    test_mode: bool = False,
    allowed_test_hosts: list[str] | None = None,
    user_agent: str = '',
    request_counter: dict | None = None,
    allow_fake_ip: bool = False,
    proxy_url: str = '',
) -> list[dict[str, Any]]:
    return await asyncio.to_thread(
        _probe_search_sync,
        url,
        keywords,
        timeout,
        max_resources,
        test_mode,
        allowed_test_hosts or [],
        user_agent,
        request_counter if request_counter is not None else {},
        allow_fake_ip=allow_fake_ip,
        proxy_url=proxy_url,
    )
