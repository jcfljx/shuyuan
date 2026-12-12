"""已有书源检测与修复服务。

检测：用书源自身的 searchUrl / ruleSearch / ruleBookInfo / ruleToc / ruleContent
在真实站点上执行，逐项报告状态。
修复：重新分析网站，生成新规则，保留用户原有名称/分组/启用状态，
并自动保存修复前历史版本。
"""

from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import quote_plus, urlsplit, urljoin

from bs4 import BeautifulSoup

from app.analyzer.site import AnalysisError, analyze_site
from app.core.config import Settings
from app.core.logging import get_logger
from app.core.verification import critical_checks_passed, is_source_verified
from app.crawler.http_client import FetchPolicy, HttpFetcher, policy_from_settings
from app.exporter.json_exporter import sanitize_source
from app.models.schemas import CheckResult, ExplainFailure, SourceTestResult, TestReport
from app.repair.repairer import diff_sources
from app.rule_engine.builder import build_book_source
from app.rule_engine.legado_parse import (
    RuleExecutor,
    detect_mode,
    json_path_values,
    validate_rule_syntax,
)
from app.storage.db import repository
from app.validator.rules_validator import RuleValidator
from app.analyzer.body_quality import evaluate_content_rule

logger = get_logger(__name__)


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _check(name: str, label: str, status: str, message: str, details: dict | None = None) -> CheckResult:
    return CheckResult(
        name=name,
        label=label,
        status=status,  # type: ignore[arg-type]
        message=message,
        details=details or {},
    )


def split_search_url(search_url: str) -> tuple[str, dict]:
    """解析 Legado 的 ``url,{json}`` 形式，返回 (url, options)。"""
    search_url = (search_url or "").strip()
    if not search_url:
        return "", {}
    if "," in search_url:
        url, _, rest = search_url.partition(",")
        try:
            opts = json.loads(rest)
            if isinstance(opts, dict):
                return url.strip(), opts
        except json.JSONDecodeError:
            pass
    return search_url, {}


def _substitute(template: str, keyword: str, page: int = 1, charset: str = "utf-8") -> str:
    try:
        encoded = quote_plus(keyword, encoding=charset)
    except LookupError:
        encoded = quote_plus(keyword)
    return template.replace("{{key}}", encoded).replace("{{page}}", str(page))


async def test_source(
    source: dict,
    settings: Settings,
    *,
    test_mode: bool = False,
    keyword: str = "",
    fetcher: HttpFetcher | None = None,
) -> SourceTestResult:
    """执行真实请求检测已有书源。"""
    started = time.monotonic()
    report = TestReport(tested_at=_now())
    explain: list[ExplainFailure] = []
    effective_test_mode = bool(test_mode and settings.test_mode)
    keyword = keyword.strip() or "小说"

    owns_fetcher = fetcher is None
    if fetcher is None:
        fetcher = HttpFetcher(
            settings,
            policy_from_settings(
                settings,
                test_mode=effective_test_mode,
                max_requests=min(settings.max_requests_per_task, 60),
                allow_browser=settings.enable_browser,
            ),
        )
        await fetcher.__aenter__()
    assert fetcher is not None
    try:
        search_url, opts = split_search_url(str(source.get("searchUrl") or ""))
        rules = source.get("ruleSearch") if isinstance(source.get("ruleSearch"), dict) else {}
        book_url = ""
        search_page = None
        if not search_url or not rules:
            report.add(
                _check(
                    "source_search",
                    "搜索规则",
                    "failed",
                    "书源没有 searchUrl 或 ruleSearch，无法搜索",
                )
            )
            explain.append(
                ExplainFailure(
                    module="搜索",
                    reason="缺少 searchUrl/ruleSearch",
                    suggestion="重新生成书源，或在编辑器中补充搜索规则",
                )
            )
        else:
            method = str(opts.get("method", "GET")).upper()
            charset = str(opts.get("charset") or "utf-8")
            url = _substitute(search_url, keyword, charset=charset)
            body = _substitute(str(opts.get("body", "")), keyword, charset=charset)
            headers = opts.get("headers") if isinstance(opts.get("headers"), dict) else None
            if method == "POST":
                res = await fetcher.fetch(url, method="POST", data=body, headers=headers)
            else:
                res = await fetcher.fetch(url, headers=headers)
            if not res.ok:
                report.add(
                    _check(
                        "source_search",
                        "搜索规则",
                        "failed",
                        f"搜索请求失败：{res.error or res.status}",
                        {"url": url},
                    )
                )
                explain.append(
                    ExplainFailure(
                        module="搜索",
                        reason=res.error or f"HTTP {res.status}",
                        suggestion="网站可能改版、需要登录，或 searchUrl 失效",
                    )
                )
            else:
                items = []
                name_values: list[str] = []
                if res.text.lstrip().startswith(("{", "[")):
                    try:
                        data = json.loads(res.text)
                        book_list_rule = rules.get("bookList", "")
                        if book_list_rule.startswith("$"):
                            items = [v for v in json_path_values(data, book_list_rule) if isinstance(v, dict)]
                            for item in items[:3]:
                                for key in ("name", "bookUrl"):
                                    rule = rules.get(key, "")
                                    if rule.startswith("$."):
                                        vals = RuleExecutor(json.dumps(item, ensure_ascii=False), res.final_url or url).execute(rule).values
                                        if vals:
                                            if key == "name":
                                                name_values.append(str(vals[0]))
                                            elif not book_url:
                                                book_url = urljoin(res.final_url or url, str(vals[0]))
                    except json.JSONDecodeError:
                        pass
                else:
                    search_page = __import__("app.analyzer.page", fromlist=["Page"]).Page(
                        res.text, res.final_url or url
                    )
                    executor = RuleExecutor(search_page.html, search_page.url)
                    elements = executor.select_elements(rules.get("bookList", ""))
                    items = elements
                    for element in elements[:3]:
                        try:
                            name = executor.execute_on_element(element, rules.get("name", ""))
                            burl = executor.execute_on_element(element, rules.get("bookUrl", ""))
                        except Exception:  # noqa: BLE001
                            continue
                        if name:
                            name_values.append(name[0])
                        if burl and not book_url:
                            book_url = burl[0]
                if items and name_values:
                    report.add(
                        _check(
                            "source_search",
                            "搜索规则",
                            "passed",
                            f"搜索命中 {len(items)} 项，书名示例：{'、'.join(name_values[:3])}",
                            {"url": res.final_url or url},
                        )
                    )
                else:
                    report.add(
                        _check(
                            "source_search",
                            "搜索规则",
                            "failed",
                            f"搜索页可访问但未解析出书名（bookList 命中 {len(items)}）",
                            {"bookList": rules.get("bookList", "")},
                        )
                    )
                    explain.append(
                        ExplainFailure(
                            module="搜索",
                            reason="bookList/name 规则未命中",
                            suggestion="使用书源修复功能重新分析网站列表结构",
                        )
                    )

        # 详情
        book_source_url = str(source.get("bookSourceUrl", ""))
        book_url = book_url or book_source_url
        detail_page = None
        detail_fields: dict[str, str] = {}
        if book_url:
            res = await fetcher.fetch(book_url)
            if res.ok:
                from app.analyzer.page import Page

                detail_page = Page(res.text, res.final_url or book_url)
                executor = RuleExecutor(detail_page.html, detail_page.url)
                info_rules = source.get("ruleBookInfo") if isinstance(source.get("ruleBookInfo"), dict) else {}
                for field in ("name", "author", "coverUrl", "tocUrl", "intro"):
                    rule = info_rules.get(field, "")
                    if not rule:
                        continue
                    result = executor.execute(rule)
                    if result.first:
                        detail_fields[field] = result.first
                name = detail_fields.get("name", "")
                status = "passed" if name else "failed"
                report.add(
                    _check(
                        "source_detail",
                        "小说详情",
                        status,
                        f"书名：{name}" if name else "详情页规则未解析到书名",
                        {"url": book_url, "fields": list(detail_fields)},
                    )
                )
                if not name:
                    explain.append(
                        ExplainFailure(
                            module="详情",
                            reason="ruleBookInfo.name 未命中",
                            suggestion="详情页结构可能已变化，使用修复功能重新分析",
                        )
                    )
            else:
                report.add(
                    _check("source_detail", "小说详情", "failed", f"详情页访问失败：{res.error or res.status}")
                )
        else:
            report.add(_check("source_detail", "小说详情", "untested", "没有可用的书籍详情 URL"))
            explain.append(
                ExplainFailure(
                    module="详情",
                    reason="没有书籍 URL",
                    suggestion="先修复搜索规则，或手动指定一本小说详情页 URL",
                )
            )

        # 目录（支持 isVolume 卷名、复杂重排与分页跟随合并）
        toc_url = detail_fields.get("tocUrl") or book_url
        toc_rules = source.get("ruleToc") if isinstance(source.get("ruleToc"), dict) else {}
        chapter_url = ""
        chapter_title = ""
        if toc_url and toc_rules:
            res = await fetcher.fetch(toc_url)
            if res.ok:
                from app.analyzer.page import Page
                from app.analyzer.toc import _extract_next_urls_from_page, read_toc_pages
                from app.crawler.url_options import url_key
                from app.security.url_guard import origin_of

                toc_page = Page(res.text, res.final_url or toc_url)
                toc_pages = [toc_page]
                next_toc_rule = str(toc_rules.get("nextTocUrl") or "").strip()
                if next_toc_rule:
                    base_origin = origin_of(toc_page.url)
                    visited_toc = {url_key(toc_page.url)}
                    pending_toc = _extract_next_urls_from_page(toc_page, next_toc_rule, base_origin)
                    while pending_toc and len(toc_pages) < 5:
                        next_u = pending_toc.pop(0)
                        if url_key(next_u) in visited_toc:
                            continue
                        visited_toc.add(url_key(next_u))
                        next_res = await fetcher.fetch(next_u)
                        if not next_res.ok:
                            break
                        np = Page(next_res.text, next_res.final_url or next_u)
                        visited_toc.add(url_key(np.url))
                        toc_pages.append(np)
                        for more_u in _extract_next_urls_from_page(np, next_toc_rule, base_origin):
                            if url_key(more_u) not in visited_toc and all(url_key(q) != url_key(more_u) for q in pending_toc):
                                pending_toc.append(more_u)

                chapters, toc_stats = read_toc_pages(toc_pages, toc_rules)
                real_chapters = [c for c in chapters if not c.is_volume]
                if real_chapters:
                    chapter_url = real_chapters[0].url
                    chapter_title = real_chapters[0].title
                has_vol_rule = bool(str(toc_rules.get("isVolume") or "").strip())
                vol_ok = (not has_vol_rule) or toc_stats["volume_count"] > 0
                ok = bool(real_chapters) and toc_stats["invalid_count"] == 0 and vol_ok
                names = [c.title for c in chapters[:4]]
                msg_parts = [f"目录命中 {toc_stats['chapter_count']} 章"]
                if toc_stats["pages_merged"] > 1:
                    msg_parts.append(f"合并 {toc_stats['pages_merged']} 页")
                if toc_stats["volume_count"] > 0:
                    msg_parts.append(f"含 {toc_stats['volume_count']} 卷")
                report.add(
                    _check(
                        "source_toc",
                        "章节目录",
                        "passed" if ok else "failed",
                        "（".join([msg_parts[0], "，".join(msg_parts[1:]) + "）"]) if (ok and len(msg_parts) > 1)
                        else (msg_parts[0] if ok else "chapterList/chapterName/chapterUrl 未完整命中"),
                        {
                            "first": names[:3],
                            "url": toc_url,
                            "pages_merged": toc_stats["pages_merged"],
                            "volume_count": toc_stats["volume_count"],
                        },
                    )
                )
                if not ok:
                    explain.append(
                        ExplainFailure(
                            module="目录",
                            reason="chapterList 或章节名规则未命中",
                            suggestion="使用修复功能重新识别目录容器",
                        )
                    )
            else:
                report.add(
                    _check("source_toc", "章节目录", "failed", f"目录页访问失败：{res.error or res.status}")
                )
        else:
            report.add(_check("source_toc", "章节目录", "untested", "缺少目录 URL 或 ruleToc"))

        # 正文
        content_rules = source.get("ruleContent") if isinstance(source.get("ruleContent"), dict) else {}
        if chapter_url and content_rules:
            res = await fetcher.fetch(chapter_url)
            if res.ok:
                from app.analyzer.page import Page

                content_page = Page(res.text, res.final_url or chapter_url)
                body = evaluate_content_rule(content_page, content_rules.get("content", ""), detail_fields.get('intro', ''), chapter_title)
                text, count, ok = body.text, body.char_count, body.ok
                report.add(
                    _check(
                        "source_content",
                        "章节正文",
                        "passed" if ok else "failed",
                        f"正文 {count} 字" if ok else body.reason,
                        {"url": chapter_url, "preview": text[:150]},
                    )
                )
                if not ok:
                    explain.append(
                        ExplainFailure(
                            module="正文",
                            reason=body.reason,
                            suggestion="使用修复功能重新分析正文容器",
                        )
                    )
            else:
                report.add(
                    _check("source_content", "章节正文", "failed", f"正文页访问失败：{res.error or res.status}")
                )
        else:
            report.add(_check("source_content", "章节正文", "untested", "缺少章节 URL 或 ruleContent"))

        # 语法与兼容性
        syntax_errors = []
        for key in ("ruleSearch", "ruleBookInfo", "ruleToc", "ruleContent", "ruleExplore"):
            value = source.get(key)
            if isinstance(value, dict):
                for field, rule in value.items():
                    if isinstance(rule, str):
                        error = validate_rule_syntax(rule)
                        if error:
                            syntax_errors.append(f"{key}.{field}: {error}")
        report.add(
            _check(
                "source_syntax",
                "规则语法",
                "partial" if syntax_errors else "passed",
                "；".join(syntax_errors[:4]) if syntax_errors else "规则语法静态检查通过",
            )
        )
        report.legado_compat_verified = not syntax_errors
        report.app_import_tested = False
        report.local_parse_verified = critical_checks_passed(report)
        statuses = [c.status for c in report.checks]
        if "failed" in statuses:
            report.overall = "failed"
        elif "partial" in statuses or "untested" in statuses:
            report.overall = "partial"
        else:
            report.overall = "passed"
        report.notes.append("本检测直接访问目标网站执行规则；结果受网站改版、访问限制影响。")
        report.notes.append("未在真实阅读 APP 内验证。")
        repository.update_status(int(source.get("_id", 0)), report.model_dump())
        return SourceTestResult(
            source_id=int(source.get("_id", 0)),
            report=report,
            verified=is_source_verified(source, report),
            explain=explain,
            repaired=False,
        )
    finally:
        if owns_fetcher:
            await fetcher.close()


async def repair_existing_source(
    source_id: int,
    settings: Settings,
    *,
    test_mode: bool = False,
    test_keyword: str = "",
) -> dict[str, Any]:
    """重新分析网站并生成修复版本；原始版本由 storage 自动保存。"""
    row = repository.get(source_id)
    if row is None:
        raise ValueError("书源不存在")
    original = row["book_source"]
    url = str(original.get("bookSourceUrl", ""))
    if not url:
        raise ValueError("书源缺少 bookSourceUrl，无法修复")
    effective_test_mode = bool(test_mode and settings.test_mode)
    policy = policy_from_settings(
        settings,
        test_mode=effective_test_mode,
        allow_browser=settings.enable_browser,
    )
    async with HttpFetcher(settings, policy) as fetcher:
        try:
            bundle = await analyze_site(
                url, fetcher, settings, test_keyword=test_keyword, enable_explore=False
            )
        except AnalysisError as exc:
            raise ValueError(f"重新分析失败：{exc}") from exc
        draft = build_book_source(bundle, settings)
        report = RuleValidator(bundle).validate(draft.book_source)
        draft = build_book_source(bundle, settings, report=report)
        new_source = dict(draft.book_source)
        # 保留用户原有个性化字段
        for key in ("bookSourceName", "bookSourceGroup", "enabled", "enabledExplore", "customOrder"):
            if original.get(key) not in (None, ""):
                new_source[key] = original[key]
        new_source = sanitize_source(new_source)
        repository.upsert(
            new_source,
            report=report.model_dump(),
            warnings=draft.warnings,
            source_type=row.get("source_type", "imported"),
            note="自动修复前备份",
        )
        return {
            "source_id": source_id,
            "report": report.model_dump(),
            "diff": diff_sources(original, new_source),
            "before": original,
            "after": new_source,
            "verified": is_source_verified(new_source, report),
        }
