"""HAR（浏览器抓包）驱动的抓取器。

用途：浏览器能访问、但本工具直连被限制（或需要登录态/特殊网络）的站点，
用户可以导出 HAR，程序用捕获的 HTML/JSON 响应完成分析，不重新请求网站。

限制：
- HAR 中必须包含输入页、搜索结果/详情/目录/正文等样本；缺失的页面可以
  选择回退真实网络，或只使用 HAR（缺失就明确失败）。
- HAR 是“已发生的响应”，搜索关键词可能与自动测试关键词不同；匹配时
  优先完整 URL，其次忽略 query 的路径 + 方法。
- 这不是绕过访问控制：HAR 必须由用户本人从合法访问中导出。
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlsplit

from app.core.config import Settings
from app.crawler.http_client import FetchPolicy, FetchResult, HttpFetcher
from app.models.schemas import HarPage


def _normalize_url(url: str) -> str:
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


class HarFetcher:
    def __init__(
        self,
        settings: Settings,
        policy: FetchPolicy | None,
        pages: list[HarPage],
        *,
        allow_network: bool = True,
    ):
        self.settings = settings
        self.policy = policy or FetchPolicy(
            test_mode=settings.test_mode,
            allowed_test_hosts=settings.allowed_test_hosts,
            max_requests=settings.max_requests_per_task,
        )
        self.pages = pages
        self.allow_network = allow_network
        self._har_count = 0
        self._fallback: HttpFetcher | None = None
        self._index_exact: dict[tuple[str, str], HarPage] = {}
        self._index_path: dict[tuple[str, str], HarPage] = {}
        for page in pages:
            method = (page.method or "GET").upper()
            self._index_exact[(method, page.url)] = page
            self._index_path[(method, _normalize_url(page.url))] = page
            if page.final_url:
                self._index_exact[(method, page.final_url)] = page
                self._index_path[(method, _normalize_url(page.final_url))] = page

    async def __aenter__(self) -> "HarFetcher":
        if self.allow_network:
            self._fallback = HttpFetcher(self.settings, self.policy)
            await self._fallback.__aenter__()
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    async def close(self) -> None:
        if self._fallback is not None:
            await self._fallback.close()
            self._fallback = None

    @property
    def request_count(self) -> int:
        return self._har_count + (
            self._fallback.request_count if self._fallback is not None else 0
        )

    def _find(self, url: str, method: str) -> HarPage | None:
        method = (method or "GET").upper()
        page = self._index_exact.get((method, url))
        if page is not None:
            return page
        page = self._index_path.get((method, _normalize_url(url)))
        if page is not None:
            return page
        # 某些 HAR 只记录了 GET/POST 的一种；找不到方法时按路径兜底
        for candidate_method in ("GET", "POST"):
            page = self._index_path.get((candidate_method, _normalize_url(url)))
            if page is not None:
                return page
        return None

    async def fetch(self, url: str, *, method: str = "GET", data=None, **kwargs):
        page = self._find(url, method)
        if page is not None:
            self._har_count += 1
            content_type = page.mime_type or (
                "application/json" if page.is_json else "text/html"
            )
            return FetchResult(
                url=url,
                final_url=page.final_url or page.url,
                status=page.status or 200,
                headers={"content-type": content_type},
                content=(page.html or "").encode("utf-8", "replace"),
                text=page.html or "",
                encoding="utf-8",
                from_cache=True,
            )
        if self._fallback is not None:
            return await self._fallback.fetch(url, method=method, data=data, **kwargs)
        return FetchResult(
            url=url,
            final_url=url,
            status=0,
            error=f"HAR 中没有捕获该页面：{url}",
        )


def build_har_pages_from_raw(items: list[dict]) -> list[HarPage]:
    """把前端提交的简易列表转成 HarPage（保留兼容入口）。"""
    pages: list[HarPage] = []
    for item in items:
        try:
            pages.append(HarPage.model_validate(item))
        except Exception:  # noqa: BLE001
            continue
    return pages
