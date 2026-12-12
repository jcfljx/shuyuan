"""系统信息 API：健康检查、版本、本地测试站、Legado 字段说明。"""

from __future__ import annotations

import platform
import sys
import time
from pathlib import Path

from fastapi import APIRouter

import app as app_pkg
from app.api.deps import settings_dep
from app.core.config import DATA_DIR, PROJECT_ROOT, get_settings
from app.models.schemas import HealthResponse, ImportedFixture
from app.rule_engine.builder import LEGADO_TARGET_VERSION

router = APIRouter(tags=["system"])

_STARTED_AT = time.monotonic()


@router.get("/system/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(
        status="ok",
        version=app_pkg.__version__,
        legado_target=LEGADO_TARGET_VERSION,
        ai_provider=settings.ai.provider,
        test_mode=settings.test_mode,
        uptime_s=round(time.monotonic() - _STARTED_AT, 1),
    )


@router.get("/system/info")
async def info() -> dict:
    from app.crawler.browser import browser_available
    settings = get_settings()
    frontend_dist = PROJECT_ROOT / "frontend" / "dist" / "index.html"
    return {
        "app": "智能书源生成器",
        "version": app_pkg.__version__,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "data_dir": str(DATA_DIR),
        "frontend_built": frontend_dist.exists(),
        "legado_target": LEGADO_TARGET_VERSION,
        "test_mode": settings.test_mode,
        "allowed_test_hosts": settings.allowed_test_hosts,
        "browser_available": browser_available(),
        "browser_enabled": settings.enable_browser,
    }


@router.get("/system/fixtures", response_model=list[ImportedFixture])
async def fixtures() -> list[ImportedFixture]:
    base = "http://127.0.0.1:18080"
    return [
        ImportedFixture(
            name="本地测试小说站（经典桌面站）",
            url=f"{base}/",
            page_type="homepage",
            description="GET 搜索、独立目录、正文分页、相对链接；需先运行 fixtures/server.py 并开启测试模式",
        ),
        ImportedFixture(
            name="本地测试站-移动端（详情+目录同页）",
            url=f"{base}/m/",
            page_type="homepage",
            description="移动端布局，详情与目录合并",
        ),
        ImportedFixture(
            name="本地测试站-JSON 搜索接口",
            url=f"{base}/api/search?q=小说",
            page_type="search",
            description="公开 JSON API 搜索",
        ),
        ImportedFixture(
            name="本地测试站-GBK 页面",
            url=f"{base}/gbk/book/1/",
            page_type="book_detail",
            description="GBK 编码详情页",
        ),
        ImportedFixture(
            name="本地测试站-需要 JS 渲染",
            url=f"{base}/js/",
            page_type="unknown",
            description="只有 JS 外壳页，用于验证降级提示（未安装 Playwright 时应报告需要浏览器）",
        ),
    ]


@router.get("/system/legado-fields")
async def legado_fields() -> dict:
    return {
        "target_version": LEGADO_TARGET_VERSION,
        "book_source": [
            "bookSourceUrl",
            "bookSourceName",
            "bookSourceGroup",
            "bookSourceType",
            "bookUrlPattern",
            "customOrder",
            "enabled",
            "enabledExplore",
            "header",
            "exploreUrl",
            "searchUrl",
            "ruleSearch",
            "ruleExplore",
            "ruleBookInfo",
            "ruleToc",
            "ruleContent",
            "bookSourceComment",
            "lastUpdateTime",
            "respondTime",
            "weight",
        ],
        "rule_search": [
            "bookList",
            "name",
            "author",
            "intro",
            "kind",
            "lastChapter",
            "coverUrl",
            "bookUrl",
            "wordCount",
            "updateTime",
            "checkKeyWord",
        ],
        "rule_book_info": [
            "init",
            "name",
            "author",
            "intro",
            "kind",
            "lastChapter",
            "updateTime",
            "coverUrl",
            "tocUrl",
            "wordCount",
            "canReName",
        ],
        "rule_toc": ["chapterList", "chapterName", "chapterUrl", "isVolume", "nextTocUrl"],
        "rule_content": [
            "content",
            "title",
            "nextContentUrl",
            "replaceRegex",
            "webJs",
            "sourceRegex",
            "imageStyle",
        ],
        "syntax": {
            "css": "默认，支持 @text/@href/@src/@html 取值",
            "xpath": "以 @XPath: 或 / 开头",
            "jsonpath": "以 @Json: 或 $. 开头",
            "regex_replace": "选择器@text##匹配正则##替换文本",
            "javascript": "@js: 规则（本工具不执行、不验证）",
            "variables": "{{key}} / {{page}} / {{$.字段}}",
        },
        "evidence": "字段取自 Legado 官方 BookSource.kt 3.22/3.26 数据模型对比，详见 docs/legado-research.md",
    }
