"""规则调试 API：抓取页面 HTML、执行单条规则、查看元素匹配结果。

仅用于本地界面调试；页面 HTML 来自目标网站（不可信数据），前端必须按文本渲染。
"""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException

from app.analyzer.page import Page
from app.analyzer.page_type import guess_page_type
from app.api.deps import effective_test_mode
from app.core.config import get_settings
from app.crawler.http_client import FetchPolicy, HttpFetcher, policy_from_settings
from app.models.schemas import DebugPageRequest, DebugRunRequest, PageSnapshot, RuleTestResponse
from app.rule_engine.legado_parse import RuleExecutor

router = APIRouter(tags=["debug"])


async def _fetch_html(url: str, test_mode: bool) -> tuple[str, str, str, int]:
    settings = get_settings()
    policy = policy_from_settings(
        settings,
        test_mode=effective_test_mode(test_mode),
        max_requests=6,
        allow_browser=False,
    )
    async with HttpFetcher(settings, policy) as fetcher:
        res = await fetcher.fetch(url)
        if not res.ok:
            raise HTTPException(
                status_code=400,
                detail=f"页面访问失败：{res.error or f'HTTP {res.status}'}",
            )
        return res.text, res.final_url or url, res.encoding, res.status


@router.post("/debug/page", response_model=PageSnapshot)
async def debug_page(request: DebugPageRequest) -> PageSnapshot:
    try:
        html, final_url, encoding, status = await _fetch_html(request.url, request.test_mode)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"抓取失败: {exc}") from exc
    truncated = len(html) > request.max_chars
    page = Page(html[: request.max_chars], final_url, encoding=encoding)
    guess = guess_page_type(page)
    return PageSnapshot(
        url=request.url,
        final_url=final_url,
        status=status,
        encoding=encoding,
        title=page.title,
        html=html[: request.max_chars],
        text_preview=page.body_text()[:2000],
        page_type=guess.page_type,
        truncated=truncated,
    )


@router.post("/debug/rule", response_model=RuleTestResponse)
async def debug_rule(request: DebugRunRequest) -> RuleTestResponse:
    started = time.monotonic()
    html = request.html
    base_url = request.base_url or request.url
    if not html:
        if not request.url:
            raise HTTPException(status_code=400, detail="需要提供 url 或 html")
        try:
            html, base_url, _, _ = await _fetch_html(request.url, request.test_mode)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"抓取失败: {exc}") from exc
    executor = RuleExecutor(html, base_url)
    result = executor.execute(request.rule)
    return RuleTestResponse(
        ok=result.ok,
        values=result.values[:50],
        error=result.error,
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )
