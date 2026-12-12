"""分层网页访问：普通 HTTP → 浏览器渲染 → 用户辅助 HTML。

本模块只实现第一层与统一入口；浏览器层见 browser.py。
所有请求都经过 SSRF 校验与频率限制，失败会给出明确原因而不是静默重试。
"""

from __future__ import annotations

import asyncio
import re
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.security.url_guard import UnsafeUrlError, check_url
from app.crawler.url_options import split_url_options, url_key

logger = get_logger(__name__)

_CHARSET_HEADER_RE = re.compile(r"charset\s*=\s*['\"]?([\w\-]+)", re.I)
_META_CHARSET_RE = re.compile(
    rb"""<meta[^>]+charset\s*=\s*['"]?\s*([a-zA-Z0-9_\-]+)""", re.I
)

# 明确的访问限制 / 付费墙特征。命中后立即停止自动访问，不做任何绕过。
_ACCESS_BLOCK_MARKERS = (
    "请输入验证码",
    "访问验证",
    "人机验证",
    "安全验证",
    "cf-challenge",
    "captcha",
    "just a moment",
    "checking your browser",
    "verify you are human",
    "enable javascript and cookies",
    "attention required",
    "access denied",
    "403 forbidden",
    "请登录后",
    "登录后阅读",
    "购买本章",
    "付费阅读",
    "章节订阅",
    "余额不足",
)


class FetchError(RuntimeError):
    """抓取失败（带可读原因）。"""

    def __init__(self, message: str, *, status: int = 0, blocked: bool = False):
        super().__init__(message)
        self.status = status
        self.blocked = blocked


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status: int = 0
    headers: dict[str, str] = field(default_factory=dict)
    content: bytes = b""
    text: str = ""
    encoding: str = "utf-8"
    elapsed_ms: int = 0
    error: str = ""
    blocked: bool = False
    used_browser: bool = False
    from_cache: bool = False
    truncated: bool = False
    needs_browser: bool = False
    reloaded: bool = False

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 400 and not self.error


@dataclass
class FetchPolicy:
    test_mode: bool = False
    allowed_test_hosts: list[str] = field(default_factory=list)
    max_requests: int = 60
    allow_browser: bool = False
    allow_browser_sniffing: bool = False
    allow_browser_search_interaction: bool = False
    use_system_proxy: bool = False
    proxy_url: str = ""
    allow_fake_ip_proxy: bool = False


def detect_active_proxy(
    *,
    proxy_url: str = "",
    use_system_proxy: bool = True,
    test_mode: bool = False,
) -> str:
    """解析当前应使用的代理地址；隔离测试模式下自动禁用代理避免影响本机样例站。"""
    if test_mode:
        return ""
    explicit = (proxy_url or "").strip()
    if explicit:
        if "://" not in explicit:
            explicit = "http://" + explicit
        scheme = urlsplit(explicit).scheme.lower()
        return explicit if scheme in ("http", "https", "socks5", "socks5h") else ""
    if not use_system_proxy:
        return ""
    try:
        proxies = urllib.request.getproxies()
    except Exception:  # noqa: BLE001
        return ""
    for key in ("https", "http", "all"):
        raw = str(proxies.get(key) or "").strip()
        if not raw:
            continue
        if "://" not in raw:
            raw = "http://" + raw
        scheme = urlsplit(raw).scheme.lower()
        if scheme in ("http", "https", "socks5", "socks5h"):
            return raw
    return ""


def policy_from_settings(
    settings: Settings,
    *,
    test_mode: bool = False,
    max_requests: int | None = None,
    allow_browser: bool | None = None,
) -> FetchPolicy:
    """从 Settings 构造统一 FetchPolicy，确保生成、复测、调试全部一致应用代理与 Fake-IP 策略。"""
    return FetchPolicy(
        test_mode=test_mode,
        allowed_test_hosts=settings.allowed_test_hosts,
        max_requests=max_requests if max_requests is not None else settings.max_requests_per_task,
        allow_browser=settings.enable_browser if allow_browser is None else allow_browser,
        allow_browser_sniffing=settings.enable_browser_sniffing,
        allow_browser_search_interaction=settings.enable_browser_search_interaction,
        use_system_proxy=False if test_mode else settings.use_system_proxy,
        proxy_url="" if test_mode else settings.proxy_url,
        allow_fake_ip_proxy=settings.allow_fake_ip_proxy,
    )


def _strip_fragment(url: str) -> str:
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, p.query, ""))


def decode_html(content: bytes, content_type: str = "") -> tuple[str, str]:
    """按 响应头 → meta → 常见中文编码 的顺序解码。

    返回 (文本, 实际编码)。编码异常时使用 replacement，保证分析可继续。
    """
    candidates: list[str] = []
    header_charset = ""
    meta_match = _CHARSET_HEADER_RE.search(content_type or "")
    if meta_match:
        header_charset = meta_match.group(1)
    if header_charset:
        candidates.append(header_charset)
    meta = _META_CHARSET_RE.search(content[:4096])
    if meta:
        try:
            candidates.append(meta.group(1).decode("ascii"))
        except UnicodeDecodeError:
            pass
    def try_decode(encodings: list[str]) -> tuple[str, str] | None:
        seen: set[str] = set()
        for enc in encodings:
            key = enc.lower().strip()
            if not key or key in seen:
                continue
            seen.add(key)
            try:
                text = content.decode(key)
            except (UnicodeDecodeError, LookupError):
                continue
            if text.count('\ufffd') <= max(3, len(text) // 500):
                return text, key
        return None

    # 声明编码和 UTF-8 可直接严格验证，不必先做昂贵的全量字符集猜测。
    decoded = try_decode(candidates + ['utf-8'])
    if decoded is not None:
        return decoded
    candidates = []
    # charset_normalizer 仅为无有效声明的旧编码页面兜底，限制取样大小。
    try:
        from charset_normalizer import from_bytes  # type: ignore

        best = from_bytes(content[:20_000]).best()
        if best and best.encoding:
            candidates.append(best.encoding)
    except Exception:  # noqa: BLE001
        pass
    candidates.extend(["utf-8", "gb18030", "gbk", "big5"])

    decoded = try_decode(candidates)
    if decoded is not None:
        return decoded
    return content.decode("utf-8", errors="replace"), "utf-8"


class RateLimiter:
    """同域名最小请求间隔 + 并发限制。"""

    def __init__(self, interval: float, max_concurrency: int):
        self.interval = interval
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._max_concurrency = max_concurrency
        self._guard = asyncio.Lock()

    async def _get(self, host: str) -> tuple[asyncio.Lock, asyncio.Semaphore]:
        async with self._guard:
            lock = self._locks.setdefault(host, asyncio.Lock())
            sem = self._semaphores.setdefault(host, asyncio.Semaphore(self._max_concurrency))
            return lock, sem

    async def acquire(self, host: str) -> None:
        lock, sem = await self._get(host)
        await sem.acquire()
        await lock.acquire()
        now = time.monotonic()
        last = self._last.get(host, 0.0)
        wait = self.interval - (now - last)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last[host] = time.monotonic()
        lock.release()

    def release(self, host: str) -> None:
        sem = self._semaphores.get(host)
        if sem:
            sem.release()


class HttpFetcher:
    """带缓存、限速、重试与重定向安全校验的抓取器。"""

    def __init__(self, settings: Settings, policy: FetchPolicy | None = None):
        self.settings = settings
        self.policy = policy or policy_from_settings(
            settings,
            test_mode=settings.test_mode,
            allow_browser=settings.enable_browser,
        )
        self.active_proxy = detect_active_proxy(
            proxy_url=self.policy.proxy_url,
            use_system_proxy=self.policy.use_system_proxy,
            test_mode=self.policy.test_mode,
        )
        self.limiter = RateLimiter(
            settings.min_request_interval, settings.max_concurrency_per_host
        )
        self._cache: dict[str, FetchResult] = {}
        self.request_count = 0
        self._client: httpx.AsyncClient | None = None
        self._closed = False
        self.browser_count = 0
        self.browser_consecutive_failures = 0
        self.browser_circuit_open = False
        self.browser_circuit_reason = ""
        self.browser_circuit_threshold = 2
        self.sniffed_har_pages: list[Any] = []
        self._sniffed_seen: set[tuple[str, str]] = set()

    async def __aenter__(self) -> "HttpFetcher":
        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(self.settings.request_timeout),
            "follow_redirects": False,
            "trust_env": False,
            "headers": {
                "User-Agent": self.settings.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
            },
        }
        if self.active_proxy:
            client_kwargs["proxy"] = self.active_proxy
        self._client = httpx.AsyncClient(**client_kwargs)
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.close()

    async def close(self) -> None:
        if self._client and not self._closed:
            await self._client.aclose()
            self._closed = True

    # ------------------------------------------------------------------
    @property
    def cached_pages(self) -> dict[str, FetchResult]:
        return dict(self._cache)

    def _cache_key(self, method: str, url: str, body: str = "") -> str:
        return f"{method.upper()} {url_key(url, strip_trailing=False)} {body}"

    def _check_policy(self, url: str) -> None:
        result = check_url(
            url,
            test_mode=self.policy.test_mode,
            allowed_test_hosts=self.policy.allowed_test_hosts,
            allow_fake_ip=self.policy.allow_fake_ip_proxy,
            proxy_mode=bool(self.active_proxy),
        )
        if not result.allowed:
            raise UnsafeUrlError(result.reason)

    async def fetch(
        self,
        url: str,
        *,
        method: str = "GET",
        data: dict[str, str] | str | None = None,
        headers: dict[str, str] | None = None,
        referer: str = "",
        use_cache: bool = True,
        allow_browser_fallback: bool = True,
    ) -> FetchResult:
        """发起请求。失败时返回带 error 的 FetchResult，而不是抛异常。"""
        if self._closed:
            raise FetchError("抓取器已关闭")
        try:
            url, url_options = split_url_options(url)
        except ValueError as exc:
            return FetchResult(url=url, error=f'URL 选项不合法：{exc}')
        try:
            self._check_policy(url)
        except UnsafeUrlError as exc:
            return FetchResult(url=url, final_url=url, error=str(exc), status=0)

        method = method.upper()
        body_key = ""
        if isinstance(data, str):
            body_key = data
        elif data:
            body_key = "&".join(f"{k}={v}" for k, v in sorted(data.items()))
        key = self._cache_key(method, url, body_key)
        if use_cache and key in self._cache:
            cached = self._cache[key]
            if not url_options.get('webView') or cached.used_browser:
                return FetchResult(**{**cached.__dict__, "from_cache": True})
        if url_options.get('webView'):
            if not self.policy.allow_browser:
                return FetchResult(url=url, error='此章节要求 WebView 渲染，请开启浏览器加载')
            rendered = await self.render_with_browser(url)
            if rendered.ok and use_cache:
                self._cache[key] = rendered
            return rendered

        result = await self._fetch_with_redirects(
            url, method=method, data=data, headers=headers, referer=referer
        )
        reload_url = self.normal_reload_url(result) if method == 'GET' else ''
        if reload_url and self.request_count < self.policy.max_requests:
            # 只遵循页面明示的同地址刷新，不执行脚本，也不修改服务器之外的 Cookie。
            result = await self._fetch_with_redirects(reload_url, method='GET', data=None,
                headers=headers, referer=referer)
            result.url = url
            result.reloaded = True
        # HTTP 层拿到的是空壳/明显 JS 页面 → 尝试浏览器渲染（若启用）
        if (
            allow_browser_fallback
            and self.policy.allow_browser
            and (result.ok or result.needs_browser)
            and (result.needs_browser or self._looks_like_shell(result.text))
        ):
            rendered = await self.render_with_browser(url)
            if rendered.ok:
                if use_cache:
                    self._cache[key] = rendered
                return rendered
            result.error = f'{result.error or "页面需要动态加载"}；{rendered.error}'
        if result.ok and use_cache:
            self._cache[key] = result
        return result

    async def _fetch_with_redirects(
        self,
        url: str,
        *,
        method: str,
        data: dict[str, str] | str | None,
        headers: dict[str, str] | None,
        referer: str,
    ) -> FetchResult:
        current = url
        extra_headers = {"Referer": referer} if referer else {}
        extra_headers.update(headers or {})
        started = time.monotonic()
        last_error = ""
        max_redirects = 5
        for hop in range(max_redirects + 1):
            if self.request_count >= self.policy.max_requests:
                return FetchResult(
                    url=url,
                    final_url=current,
                    error=f"达到单任务最大请求次数 {self.policy.max_requests}，已停止访问",
                )
            try:
                resp = await self._request_once(
                    current, method=method, data=data, headers=extra_headers
                )
            except httpx.TimeoutException:
                last_error = f"请求超时（{self.settings.request_timeout:g}s；若为海外站点请开启系统代理或稍后重试）"
                resp = None
            except httpx.ProxyError:
                last_error = "代理连接失败（请检查代理软件是否正在运行或端口是否正确）"
                resp = None
            except httpx.ConnectError as exc:
                detail_str = f"{exc} {exc.__cause__ or ''}".lower()
                if "ssl" in detail_str or "certificate" in detail_str or "tls" in detail_str:
                    last_error = "HTTPS 安全连接失败（目标站点证书或 TLS 握手异常，可尝试使用系统代理或 HAR 导入）"
                elif self.active_proxy:
                    last_error = "网络连接失败（ConnectError；请确认代理节点连通或目标站未被封锁，也可改用 HAR 导入）"
                else:
                    last_error = "网络连接被重置或无法到达目标服务器（ConnectError；海外站点请开启系统代理，或使用 HAR 导入）"
                resp = None
            except httpx.HTTPError as exc:
                last_error = f"网络错误: {exc.__class__.__name__}"
                resp = None
            except FetchError as exc:
                return FetchResult(url=url, final_url=current, error=str(exc), status=exc.status)

            if resp is None:
                return FetchResult(
                    url=url,
                    final_url=current,
                    error=last_error,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )

            location = resp.headers.get("location", "")
            if resp.status_code in (301, 302, 303, 307, 308) and location:
                if hop >= max_redirects:
                    return FetchResult(
                        url=url,
                        final_url=current,
                        status=resp.status_code,
                        error="重定向次数过多",
                    )
                nxt = urljoin(current, location)
                try:
                    self._check_policy(nxt)
                except UnsafeUrlError as exc:
                    return FetchResult(
                        url=url,
                        final_url=nxt,
                        status=resp.status_code,
                        error=f"重定向目标被安全策略阻止: {exc}",
                    )
                if resp.status_code in (307, 308):
                    pass  # 保持原方法和 body
                else:
                    method, data = "GET", None
                current = nxt
                continue

            return self._build_result(url, current, resp, started)
        return FetchResult(url=url, final_url=current, error="请求链路异常")

    async def _request_once(
        self,
        url: str,
        *,
        method: str,
        data: dict[str, str] | str | None,
        headers: dict[str, str],
    ) -> httpx.Response:
        assert self._client is not None
        attempts = max(0, self.settings.max_retries)
        last_exc: Exception | None = None
        for attempt in range(attempts + 1):
            if self.request_count >= self.policy.max_requests:
                raise FetchError(f'达到单任务最大请求次数 {self.policy.max_requests}，已停止访问')
            self.request_count += 1
            host = urlsplit(url).netloc
            await self.limiter.acquire(host)
            try:
                if isinstance(data, str):
                    # 已按表单字符集转义的请求体必须原样发送，不能再次编码 %xx。
                    request_headers = {'Content-Type': 'application/x-www-form-urlencoded', **headers}
                    resp = await self._client.request(method, url, content=data.encode('utf-8'), headers=request_headers)
                else:
                    resp = await self._client.request(method, url, data=data, headers=headers)
                # 网络错误及临时 5xx 可有限重试；429 遵从网站限流提示停止。
                if resp.status_code in (500, 502, 503, 504) and attempt < attempts:
                    retry_after = resp.headers.get("retry-after", "")
                    delay = 1.0
                    try:
                        delay = min(5.0, max(0.5, float(retry_after)))
                    except (TypeError, ValueError):
                        pass
                    await asyncio.sleep(delay)
                    continue
                return resp
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                last_exc = exc
                if attempt >= attempts:
                    raise
                await asyncio.sleep(0.6 * (attempt + 1))
            finally:
                self.limiter.release(host)
        raise last_exc or httpx.HTTPError("unknown")

    def _build_result(
        self, requested: str, final: str, resp: httpx.Response, started: float
    ) -> FetchResult:
        content_type = resp.headers.get("content-type", "")
        raw = resp.content or b""
        truncated = False
        limit = self.settings.max_html_bytes
        if len(raw) > limit:
            raw = raw[:limit]
            truncated = True
        text, encoding = decode_html(raw, content_type)
        elapsed = int((time.monotonic() - started) * 1000)
        is_script = ('javascript' in content_type or urlsplit(final).path.lower().endswith('.js'))
        blocked = self.detect_access_block(resp.status_code, '' if is_script else text)
        from app.analyzer.body_quality import navigation_shell
        redirected_shell = navigation_shell(text, final)
        needs_browser = redirected_shell and not blocked
        blocked = blocked or redirected_shell
        error = ""
        if blocked:
            error = ('页面为动态中转/加载外壳，需要浏览器渲染，尚未获得正文' if needs_browser
                     else self.access_block_message(resp.status_code, '' if is_script else text))
        elif resp.status_code >= 400:
            error = f"HTTP {resp.status_code}"
        return FetchResult(
            url=requested,
            final_url=final,
            status=resp.status_code,
            headers={k.lower(): v for k, v in resp.headers.items()},
            content=raw,
            text=text,
            encoding=encoding,
            elapsed_ms=elapsed,
            error=error,
            blocked=blocked,
            truncated=truncated,
            needs_browser=needs_browser,
        )

    @staticmethod
    def normal_reload_url(result: FetchResult) -> str:
        """识别服务端要求的简单同地址刷新；不把一般 403 当作可重试。"""
        if result.status != 403 or len(result.text) > 4096 or result.headers.get('www-authenticate'):
            return ''
        from bs4 import BeautifulSoup
        # 某些响应把刷新脚本放在 </html> 之后，标准解析器会保留该片段。
        soup = BeautifulSoup(result.text, 'html.parser')
        if soup.find(['form', 'input', 'iframe', 'img', 'object', 'embed']) is not None or HttpFetcher.detect_access_block(200, result.text):
            return ''
        scripts = soup.find_all('script')
        if len(scripts) != 1 or scripts[0].get('src'):
            return ''
        match = re.fullmatch(r'''\s*(?:window\.)?location(?:\.href)?\s*=\s*(['"])([^'"\r\n]+)\1\s*;?\s*''',
                             scripts[0].get_text())
        if not match:
            return ''
        for tag in soup(['script', 'style', 'noscript']):
            tag.decompose()
        if soup.get_text(' ', strip=True):
            return ''
        current = result.final_url or result.url
        target = urljoin(current, match.group(2))
        return target if url_key(target, strip_trailing=False) == url_key(current, strip_trailing=False) else ''

    @staticmethod
    def access_block_message(status: int, text: str) -> str:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(text or '', 'lxml')
        challenge = soup.select_one('form#challenge-form, #cf-challenge-running') is not None
        for tag in soup(['script', 'style', 'template']):
            tag.decompose()
        visible = soup.get_text(' ', strip=True).lower()
        if status == 429:
            reason = 'HTTP 429：网站请求过于频繁，已停止重试，请稍后再试'
        elif challenge or any(word in visible for word in ('just a moment', 'checking your browser', 'verify you are human')):
            reason = '网站返回安全认证页面，需要在浏览器中人工认证；可使用正常页面的辅助 HTML 或 HAR 继续分析'
        elif status == 401 or any(word in visible for word in ('请登录后', '登录后阅读')):
            reason = '网站要求登录，当前任务没有可用的登录会话'
        elif status == 402 or any(word in visible for word in ('购买本章', '付费阅读', '章节订阅', '余额不足')):
            reason = '网站返回付费或订阅限制，未取得章节内容'
        elif any(word in visible for word in ('验证码', '人机验证', 'captcha', '安全验证', '访问验证')):
            reason = '网站返回验证码或访问验证页面，未取得实际内容；可使用正常页面的辅助 HTML 或 HAR'
        else:
            reason = f'HTTP {status}：网站拒绝访问当前请求' if status >= 400 else '页面明确提示拒绝访问，未取得实际内容'
        return reason

    @staticmethod
    def detect_access_block(status: int, text: str) -> bool:
        if status in (401, 402, 451):
            return True
        if status in (403, 429):
            return True
        value = text or ''
        if '<' in value:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(value, 'lxml')
            if soup.select_one('form#challenge-form, #cf-challenge-running') is not None:
                return True
            # 统计脚本、样式及隐藏模板中的字符串不表示读者遇到了访问限制。
            for tag in soup(['script', 'style', 'template', 'noscript']):
                tag.decompose()
            value = soup.get_text(' ', strip=True)
        head = value[:20000].lower()
        return any(marker.lower() in head for marker in _ACCESS_BLOCK_MARKERS)

    @staticmethod
    def _looks_like_shell(text: str) -> bool:
        """粗略判断页面是否依赖 JS 渲染。"""
        if not text or len(text) > 200_000:
            return False
        lowered = text.lower()
        app_shell = ('<div id="app">' in lowered or "<div id='app'>" in lowered) and len(
            text.strip()
        ) < 6000
        noscript = "<noscript>" in lowered and "javascript" in lowered
        return app_shell or (noscript and len(text.strip()) < 3000)

    def _record_browser_failure(self, exc: Exception) -> None:
        """记录浏览器渲染失败；环境缺失或连续失败达到阈值后自动熔断。"""
        message = str(exc)
        env_fatal = any(
            marker in message
            for marker in ("未包含浏览器组件", "未找到 Microsoft Edge", "无法加载动态页面")
        )
        self.browser_consecutive_failures += 1
        if env_fatal or self.browser_consecutive_failures >= self.browser_circuit_threshold:
            self.browser_circuit_open = True
            if env_fatal:
                self.browser_circuit_reason = f"浏览器环境不可用，已停止后续动态渲染（{message}）"
            else:
                self.browser_circuit_reason = (
                    f"浏览器渲染连续失败 {self.browser_consecutive_failures} 次，已自动熔断停止重复等待"
                    f"（最近原因：{message}）"
                )

    def _record_sniffed_json(self, items: list[dict[str, Any]]) -> None:
        if not items or not self.policy.allow_browser_sniffing:
            return
        from app.models.schemas import HarPage

        for item in items:
            if len(self.sniffed_har_pages) >= 40:
                break
            url = str(item.get("url") or "")
            method = str(item.get("method") or "GET").upper()
            if not url or (method, url) in self._sniffed_seen:
                continue
            self._sniffed_seen.add((method, url))
            self.sniffed_har_pages.append(
                HarPage(
                    url=url,
                    final_url=url,
                    method=method,
                    status=int(item.get("status") or 200),
                    mime_type=str(item.get("mime_type") or "application/json"),
                    html=str(item.get("html") or ""),
                    is_json=True,
                )
            )

    async def probe_search_interactive(self, url: str, keywords: list[str]) -> list[dict[str, Any]]:
        """P3-2（默认关闭）：显式开启时才通过无头浏览器对无 <form> 搜索框交互采样。"""
        if (
            not self.policy.allow_browser
            or not self.policy.allow_browser_search_interaction
            or self.browser_circuit_open
        ):
            return []
        from app.crawler.browser import probe_search_in_browser

        counter = {'n': 0}
        try:
            self._check_policy(url)
            remaining = self.policy.max_requests - self.request_count
            if remaining < 2 or self.browser_count >= 6:
                return []
            self.browser_count += 1
            results = await probe_search_in_browser(
                url,
                keywords[:2],
                timeout=min(self.settings.browser_timeout, 20.0),
                max_resources=min(30, remaining),
                test_mode=self.policy.test_mode,
                allowed_test_hosts=self.policy.allowed_test_hosts,
                user_agent=self.settings.user_agent,
                request_counter=counter,
                allow_fake_ip=self.policy.allow_fake_ip_proxy,
                proxy_url=self.active_proxy,
            )
            self.browser_consecutive_failures = 0
            for item in results:
                self._record_sniffed_json(item.get("captured_json") or [])
            return results
        except Exception as exc:  # noqa: BLE001
            logger.warning("浏览器搜索交互探测失败: %s", exc)
            self._record_browser_failure(exc)
            return []
        finally:
            self.request_count += counter['n']

    async def render_with_browser(self, url: str) -> FetchResult:
        """可选浏览器渲染。未安装 Playwright 时返回明确错误；连续失败自动熔断。"""
        from app.crawler.browser import render_page

        started = time.monotonic()
        counter = {'n': 0}
        try:
            self._check_policy(url)
            if self.browser_circuit_open:
                return FetchResult(
                    url=url,
                    final_url=url,
                    error=self.browser_circuit_reason
                    or "浏览器渲染连续失败，已熔断停止重复等待；请使用辅助 HTML 或 HAR",
                )
            remaining = self.policy.max_requests - self.request_count
            if remaining < 1 or self.browser_count >= 6:
                return FetchResult(url=url, error='浏览器样本或请求预算已用尽，停止加载')
            self.browser_count += 1
            kwargs_extra: dict[str, Any] = {}
            if self.policy.allow_browser_sniffing:
                kwargs_extra["capture_xhr"] = True
            if self.policy.allow_fake_ip_proxy:
                kwargs_extra["allow_fake_ip"] = True
            if self.active_proxy:
                kwargs_extra["proxy_url"] = self.active_proxy
            rendered = await render_page(
                url,
                timeout=self.settings.browser_timeout,
                max_resources=min(40, remaining),
                test_mode=self.policy.test_mode,
                allowed_test_hosts=self.policy.allowed_test_hosts,
                user_agent=self.settings.user_agent,
                request_counter=counter,
                **kwargs_extra,
            )
            self._check_policy(rendered.url)
            self.browser_consecutive_failures = 0
            self._record_sniffed_json(getattr(rendered, "captured_json", []) or [])
            html = rendered.html
            return FetchResult(
                url=url,
                final_url=rendered.url,
                status=200,
                text=html,
                content=html.encode("utf-8", "replace"),
                encoding="utf-8",
                used_browser=True,
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        except Exception as exc:  # noqa: BLE001 - 浏览器失败只降级，不中断整体流程
            logger.warning("浏览器渲染失败: %s", exc)
            self._record_browser_failure(exc)
            error_msg = f"浏览器渲染失败: {exc}"
            if self.browser_circuit_open and self.browser_circuit_reason:
                error_msg = f"{error_msg}；{self.browser_circuit_reason}"
            return FetchResult(
                url=url,
                final_url=url,
                error=error_msg,
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        finally:
            self.request_count += counter['n']
