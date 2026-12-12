"""纯内存离线 GoldenFetcher，支持 GET/POST、302 跳转、编码模拟与请求计数，完全不联网。"""

from __future__ import annotations

from urllib.parse import parse_qsl, urljoin, urlsplit

from app.crawler.http_client import FetchResult
from fixtures.golden_corpus.models import MockRoute


class GoldenFetcher:
    """兼容 HttpFetcher 协议的离线内存抓取器。"""

    def __init__(self, routes: dict[str, MockRoute], *, max_requests: int = 60):
        self.routes = dict(routes)
        self.max_requests = max_requests
        self.request_count = 0
        self.calls: list[tuple[str, str]] = []
        self.browser_circuit_open = False
        self._cache: dict[str, FetchResult] = {}

    async def __aenter__(self) -> "GoldenFetcher":
        return self

    async def __aexit__(self, *exc_info) -> None:
        return None

    def _lookup(self, method: str, url: str, data=None) -> MockRoute | None:
        method = method.upper()
        # 1. 精确方法 + URL（含 query）
        key_exact = f"{method} {url}"
        if key_exact in self.routes:
            return self.routes[key_exact]
        # 2. 直接 URL（不限方法）
        if url in self.routes:
            return self.routes[url]
        # 3. POST 带 body 匹配："{method} {url}::{body}"
        if isinstance(data, str) and data:
            key_post = f"{method} {url}::{data}"
            if key_post in self.routes:
                return self.routes[key_post]
        elif isinstance(data, dict) and data:
            body_str = "&".join(f"{k}={v}" for k, v in sorted(data.items()))
            key_post = f"{method} {url}::{body_str}"
            if key_post in self.routes:
                return self.routes[key_post]
        # 4. 忽略 query 顺序的标准化匹配
        parts = urlsplit(url)
        if parts.query:
            sorted_q = "&".join(f"{k}={v}" for k, v in sorted(parse_qsl(parts.query, keep_blank_values=True)))
            norm_url = f"{parts.scheme}://{parts.netloc}{parts.path}?{sorted_q}"
            if f"{method} {norm_url}" in self.routes:
                return self.routes[f"{method} {norm_url}"]
            if norm_url in self.routes:
                return self.routes[norm_url]
        # 5. 无 query 路径通配（键以 "*" 结尾，例如 "GET https://x/s?*"）
        prefix_key = f"{method} {parts.scheme}://{parts.netloc}{parts.path}?*"
        if prefix_key in self.routes:
            return self.routes[prefix_key]
        any_prefix = f"{parts.scheme}://{parts.netloc}{parts.path}?*"
        if any_prefix in self.routes:
            return self.routes[any_prefix]
        return None

    async def fetch(
        self,
        url: str,
        *,
        method: str = "GET",
        data=None,
        headers=None,
        referer: str = "",
        use_cache: bool = True,
        allow_browser_fallback: bool = True,
    ) -> FetchResult:
        method = (method or "GET").upper()
        body_key = data if isinstance(data, str) else (
            "&".join(f"{k}={v}" for k, v in sorted(data.items())) if isinstance(data, dict) else ""
        )
        cache_key = f"{method} {url} {body_key}"
        if use_cache and cache_key in self._cache:
            cached = self._cache[cache_key]
            return FetchResult(**{**cached.__dict__, "from_cache": True})

        current_url = url
        current_method = method
        current_data = data
        for _ in range(6):
            if self.request_count >= self.max_requests:
                return FetchResult(
                    url=url,
                    final_url=current_url,
                    status=0,
                    error=f"达到单任务最大请求次数 {self.max_requests}，已停止访问",
                )
            self.request_count += 1
            self.calls.append((current_method, current_url))
            route = self._lookup(current_method, current_url, current_data)
            if route is None:
                return FetchResult(
                    url=url,
                    final_url=current_url,
                    status=404,
                    error="HTTP 404",
                )
            if route.status in (301, 302, 303, 307, 308) and route.location:
                nxt = urljoin(current_url, route.location)
                if route.status not in (307, 308):
                    current_method, current_data = "GET", None
                current_url = nxt
                continue
            raw_bytes = route.body.encode(route.encoding, errors="replace")
            result = FetchResult(
                url=url,
                final_url=current_url,
                status=route.status,
                headers={"content-type": route.content_type},
                content=raw_bytes,
                text=route.body,
                encoding=route.encoding,
                error="" if route.status < 400 else f"HTTP {route.status}",
            )
            if result.ok and use_cache:
                self._cache[cache_key] = result
            return result
        return FetchResult(url=url, final_url=current_url, status=0, error="重定向次数过多")
