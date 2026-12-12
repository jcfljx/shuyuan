"""书源自动测试与验证报告。

测试分级（必须诚实区分）：
- 本地解析测试：用本项目实现的 Legado 规则模拟器在本机执行规则；
- Legado 兼容性检查：字段名、JSON 结构、规则静态语法是否符合 3.25 数据模型；
- 真实 APP 导入测试：本工具无法自动完成，报告里明确标记“未实测”。

关键检查：详情书名、目录列表、正文文本。只有关键项实际通过才认为书源“本地验证通过”。
"""

from __future__ import annotations

import re
import json
import time
from datetime import datetime, timezone
from typing import Any

from app.analyzer.body_quality import (
    apply_replace_regex as _apply_replace_regex,
    evaluate_content_rule,
    html_text as _html_text,
)
from app.analyzer.content import is_same_chapter_next_page
from app.analyzer.site import AnalysisBundle
from app.analyzer.page import chapter_titles_match
from app.analyzer.toc import read_toc_chapters, read_toc_pages
from app.core.logging import get_logger
from app.core.verification import critical_checks_passed
from app.models.schemas import CheckResult, TestReport
from app.rule_engine.builder import (
    BOOK_INFO_RULE_FIELDS,
    CONTENT_RULE_FIELDS,
    EXPLORE_RULE_FIELDS,
    SEARCH_RULE_FIELDS,
    TOC_RULE_FIELDS,
    validate_book_source_shape,
)
from app.rule_engine.legado_parse import (
    RuleExecutor,
    detect_mode,
    json_path_values,
    validate_rule_syntax,
)

logger = get_logger(__name__)

CRITICAL_CHECKS = {"detail_name", "toc_list", "content_text"}


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _result(
    name: str,
    label: str,
    status: str,
    message: str,
    *,
    details: dict[str, Any] | None = None,
    elapsed_ms: int = 0,
) -> CheckResult:
    return CheckResult(
        name=name,
        label=label,
        status=status,  # type: ignore[arg-type]
        message=message,
        details=details or {},
        elapsed_ms=elapsed_ms,
    )


def _run(html: str, url: str, rule: str):
    executor = RuleExecutor(html, url)
    return executor.execute(rule)


class RuleValidator:
    def __init__(self, bundle: AnalysisBundle):
        self.bundle = bundle

    def validate(self, source: dict[str, Any], report: TestReport | None = None) -> TestReport:
        report = report or TestReport(tested_at=_now())
        report.tested_at = _now()
        self._check_json(source, report)
        self._check_legado_compat(source, report)
        self._check_search(source, report)
        self._check_detail(source, report)
        self._check_detail_cross_page(source, report)
        self._check_toc(source, report)
        self._check_content(source, report)
        self._check_content_cross_page(source, report)
        self._check_pagination(source, report)
        self._check_clean(source, report)
        self._check_explore(source, report)
        self._finalize(report)
        return report

    # ------------------------------------------------------------------
    def _check_json(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        errors = validate_book_source_shape(source)
        import json

        try:
            text = json.dumps(source, ensure_ascii=False)
            json.loads(text)
            json_ok = True
        except (TypeError, ValueError) as exc:
            json_ok = False
            errors.append(f"JSON 序列化失败: {exc}")
        if errors:
            report.add(
                _result(
                    "json_format",
                    "JSON 格式与书源字段",
                    "failed" if not json_ok else "partial",
                    "；".join(errors[:6]),
                    details={"errors": errors},
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
        else:
            report.add(
                _result(
                    "json_format",
                    "JSON 格式与书源字段",
                    "passed",
                    f"合法 JSON，共 {len(source)} 个顶层字段",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )

    def _check_legado_compat(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        errors: list[str] = []
        notes: list[str] = []
        for key, allowed in (
            ("ruleSearch", SEARCH_RULE_FIELDS),
            ("ruleExplore", EXPLORE_RULE_FIELDS),
            ("ruleBookInfo", BOOK_INFO_RULE_FIELDS),
            ("ruleToc", TOC_RULE_FIELDS),
            ("ruleContent", CONTENT_RULE_FIELDS),
        ):
            rules = source.get(key)
            if not isinstance(rules, dict):
                continue
            for field, value in rules.items():
                if field not in allowed:
                    errors.append(f"{key}.{field} 不是 3.25 已知字段")
                    continue
                if not isinstance(value, str) or not value.strip():
                    errors.append(f"{key}.{field} 为空")
                    continue
                syntax = validate_rule_syntax(value)
                if syntax:
                    errors.append(f"{key}.{field}: {syntax}")
                if detect_mode(value) == "js" or "@js:" in value.lower():
                    notes.append(f"{key}.{field} 使用受控 JS 规则，本地已等价模拟，仍需在 APP 内实测")
        if errors:
            report.add(
                _result(
                    "legado_compat",
                    "Legado 3.25 字段/语法兼容性",
                    "partial",
                    "；".join(errors[:6]),
                    details={"errors": errors, "notes": notes},
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            report.legado_compat_verified = False
        else:
            report.add(
                _result(
                    "legado_compat",
                    "Legado 3.25 字段/语法兼容性",
                    "passed",
                    "字段名与规则语法符合官方数据模型；不等于 APP 内实测",
                    details={"notes": notes + ["真实 APP 导入测试：未执行"]},
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            report.legado_compat_verified = True
        report.app_import_tested = False

    # ------------------------------------------------------------------
    def _check_search(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        discovery = self.bundle.search
        if not discovery.supported or not source.get("ruleSearch"):
            report.add(
                _result(
                    "search_result",
                    "搜索规则",
                    "not_applicable",
                    discovery.analysis.error or "网站未提供可用搜索，已跳过",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return
        rules = source.get("ruleSearch") or {}
        book_list_rule = rules.get("bookList", "")
        name_rule = rules.get("name", "")
        if discovery.json_books is not None:
            jb = discovery.json_books
            items = [item for item in json_path_values(discovery.json_data, book_list_rule) if isinstance(item, dict)]
            valid_items = []
            for item in items[:5]:
                executor = RuleExecutor(json.dumps(item, ensure_ascii=False), discovery.result_url)
                name = executor.execute(name_rule).first
                url = executor.execute(rules.get('bookUrl', '')).first
                if name and url.startswith(('http://', 'https://', '/')):
                    valid_items.append(item)
            if valid_items and len(valid_items) == len(items[:5]):
                report.add(
                    _result(
                        "search_result",
                        "搜索规则",
                        "passed",
                        f"JSON 搜索接口返回 {len(items)} 本书，抽样书名与详情地址规则执行正常",
                        details={"result_url": discovery.result_url, "count": len(items)},
                        elapsed_ms=int((time.monotonic() - started) * 1000),
                    )
                )
            else:
                report.add(
                    _result(
                        "search_result",
                        "搜索规则",
                        "failed",
                        "JSON 搜索书名或详情地址规则未完整命中",
                        elapsed_ms=int((time.monotonic() - started) * 1000),
                    )
                )
            return

        page = discovery.page
        if page is None or not book_list_rule:
            report.add(
                _result(
                    "search_result",
                    "搜索规则",
                    "failed",
                    "没有搜索结果页面或 bookList 规则缺失",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return
        executor = RuleExecutor(page.html, page.url)
        items = executor.select_elements(book_list_rule)
        names: list[str] = []
        empty_names = 0
        for item in items[:5]:
            try:
                vals = executor.execute_on_element(item, name_rule) if name_rule else []
            except Exception:  # noqa: BLE001
                vals = []
            if vals:
                names.append(vals[0])
            else:
                empty_names += 1
        if len(items) >= 1 and names:
            report.add(
                _result(
                    "search_result",
                    "搜索规则",
                    "passed",
                    f"搜索结果命中 {len(items)} 项，成功解析 {len(names)} 个书名",
                    details={
                        "count": len(items),
                        "names": names[:5],
                        "result_url": discovery.result_url,
                    },
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
        else:
            report.add(
                _result(
                    "search_result",
                    "搜索规则",
                    "failed",
                    f"bookList 命中 {len(items)} 项，书名解析失败 {empty_names} 项",
                    details={"bookList": book_list_rule, "name": name_rule},
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )

    # ------------------------------------------------------------------
    def _check_detail(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        page = self.bundle.detail_page
        rules = source.get("ruleBookInfo") or {}
        expected = self.bundle.detail_fields
        if page is None:
            report.add(
                _result(
                    "detail_name", "小说详情", "failed", "没有详情页样本",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return
        name_check = _run(page.html, page.url, rules.get("name", ""))
        name = name_check.first
        site_norm = re.sub(r"\s+", "", self.bundle.site_name or "")
        name_norm = re.sub(r"\s+", "", name or "")
        hit_site_name = bool(site_norm and name_norm and name_norm == site_norm)
        name_ok = bool(name) and not hit_site_name and (
            not expected.name or expected.name[:4] in name or name[:4] in expected.name
        )
        name_failure_codes: list[str] = []
        if hit_site_name:
            name_failure_codes.append("NAME_MISMATCH_SITE_NAME")
        elif not name_ok:
            name_failure_codes.append("NAME_MISMATCH" if name else "NAME_MISSING")
        report.add(
            _result(
                "detail_name",
                "小说详情：书名",
                "passed" if name_ok else "failed",
                f"解析书名: {name or '(空)'}"
                if name_ok
                else (
                    f"书名规则误命中站点名称（{name}）"
                    if hit_site_name
                    else f"书名规则失败: {name_check.error or '结果为空'}"
                ),
                details={
                    "rule": rules.get("name", ""),
                    "values": name_check.values[:3],
                    "failure_codes": name_failure_codes,
                },
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        )

        author_check = _run(page.html, page.url, rules.get("author", ""))
        author_ok = bool(author_check.first) and (
            not expected.author or expected.author[:3] in author_check.first
        )
        report.add(
            _result(
                "detail_author",
                "小说详情：作者",
                "passed" if author_ok else "partial",
                f"解析作者: {author_check.first or '(空)'}" if author_ok else "作者规则未命中（不影响阅读核心功能）",
                details={"rule": rules.get("author", "")},
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        )

        cover_check = _run(page.html, page.url, rules.get("coverUrl", ""))
        cover_ok = cover_check.first.startswith(("http://", "https://", "/"))
        report.add(
            _result(
                "detail_cover",
                "小说详情：封面",
                "passed" if cover_ok else "partial",
                f"封面: {cover_check.first[:80]}" if cover_ok else "封面规则未命中（可选字段）",
                details={"rule": rules.get("coverUrl", "")},
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        )

        toc_rule = rules.get("tocUrl", "")
        if not toc_rule:
            same_page = self.bundle.toc_page is not None and (
                self.bundle.toc_page.url.rstrip("/") == page.url.rstrip("/")
            )
            report.add(
                _result(
                    "detail_toc_url",
                    "小说详情：目录入口",
                    "not_applicable" if same_page else "failed",
                    "目录与详情同页，tocUrl 留空（Legado 回退到详情页 URL）" if same_page
                    else "目录与详情不同页，但缺少 tocUrl 规则",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
        else:
            toc_check = _run(page.html, page.url, toc_rule)
            url = toc_check.first
            ok = bool(url) and url.startswith(("http://", "https://"))
            report.add(
                _result(
                    "detail_toc_url",
                    "小说详情：目录入口",
                    "passed" if ok else "failed",
                    f"目录 URL: {url[:100]}" if ok else f"tocUrl 规则失败: {toc_check.error}",
                    details={"rule": toc_rule},
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )

    def _check_detail_cross_page(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        page = self.bundle.second_detail_page
        if page is None:
            report.add(
                _result(
                    "detail_cross_page",
                    "详情规则跨页面验证",
                    "untested",
                    "只有一个详情页样本，无法交叉验证",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return
        rules = source.get("ruleBookInfo") or {}
        expected = self.bundle.second_detail_fields
        values = _run(page.html, page.url, rules.get("name", ""))
        first_name = (
            _run(self.bundle.detail_page.html, self.bundle.detail_page.url, rules.get("name", "")).first
            if self.bundle.detail_page is not None
            else ""
        )
        same_across_books = bool(
            first_name
            and values.first
            and re.sub(r"\s+", "", first_name) == re.sub(r"\s+", "", values.first)
        )
        ok = bool(values.first) and not same_across_books and (
            not expected.name or values.first[:4] in expected.name or expected.name[:4] in values.first
        )
        cross_codes: list[str] = []
        if same_across_books:
            cross_codes.append("NAME_CONSTANT_ACROSS_BOOKS")
        elif not ok:
            cross_codes.append("NAME_CROSS_PAGE_FAILED")
        report.add(
            _result(
                "detail_cross_page",
                "详情规则跨页面验证",
                "passed" if ok else ("failed" if same_across_books else "partial"),
                (
                    f"第二本小说书名解析: {values.first or '(空)'}"
                    if ok
                    else (
                        f"两本详情页书名完全相同（{values.first}），疑似命中模板常量"
                        if same_across_books
                        else "第二本小说书名解析失败"
                    )
                ),
                details={
                    "page": page.url,
                    "rule": rules.get("name", ""),
                    "failure_codes": cross_codes,
                },
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        )

    # ------------------------------------------------------------------
    def _check_toc(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        pages = self.bundle.toc_pages
        rules = source.get("ruleToc") or {}
        if not pages:
            report.add(
                _result(
                    "toc_list", "章节目录", "failed", "没有目录页样本",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return
        chapters, stats = read_toc_pages(pages, rules)
        real_chapters = [c for c in chapters if not c.is_volume]
        names = [c.title for c in chapters[:5]]
        absolute_urls = [c.url for c in real_chapters[:5]]
        has_volume_rule = bool((rules.get("isVolume") or "").strip())
        volume_ok = (not has_volume_rule) or stats["volume_count"] > 0
        ok = bool(real_chapters) and stats["invalid_count"] == 0 and volume_ok
        if ok:
            parts = []
            if stats["pages_merged"] > 1:
                parts.append(f"已合并 {stats['pages_merged']} 页目录")
            parts.append(f"chapterList 命中 {stats['matched_count']} 项，去重后有效 {stats['chapter_count']} 章")
            if stats["volume_count"] > 0:
                parts.append(f"含 {stats['volume_count']} 个分卷（isVolume 验证通过）")
            parts.append("章节名/链接解析正常")
            report.add(
                _result(
                    "toc_list",
                    "章节目录",
                    "passed",
                    "，".join(parts),
                    details={
                        "count": stats["chapter_count"],
                        **stats,
                        "first": names[:4],
                        "first_urls": absolute_urls[:2],
                        "chapterList": rules.get("chapterList", ""),
                        "isVolume": rules.get("isVolume", ""),
                        "order_mode": self.bundle.toc.order_mode,
                        "pagination_complete": self.bundle.toc.pagination_complete,
                    },
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
        else:
            reason = (
                "isVolume 规则未命中任何卷名"
                if (has_volume_rule and not volume_ok and stats["invalid_count"] == 0 and real_chapters)
                else f"chapterList 命中 {stats['matched_count']} 项，有效 {stats['chapter_count']} 章，无效条目 {stats['invalid_count']}"
            )
            report.add(
                _result(
                    "toc_list",
                    "章节目录",
                    "failed",
                    reason,
                    details={
                        "chapterList": rules.get("chapterList", ""),
                        "chapterName": rules.get("chapterName", ""),
                        "chapterUrl": rules.get("chapterUrl", ""),
                        "isVolume": rules.get("isVolume", ""),
                        "pages_merged": stats["pages_merged"],
                        "volume_count": stats["volume_count"],
                    },
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )

    # ------------------------------------------------------------------
    def _check_content(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        page = self.bundle.content_page
        rules = source.get("ruleContent") or {}
        if page is None:
            report.add(
                _result(
                    "content_text", "章节正文", "failed",
                    "没有可验证的正文页样本" + ("；" + "；".join(self.bundle.content.notes[:3]) if self.bundle.content.notes else ""),
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return
        body = evaluate_content_rule(
            page,
            rules.get("content", ""),
            self.bundle.detail_fields.intro,
            self.bundle.expected_chapter_title(page),
            replace_regex=rules.get("replaceRegex", ""),
        )
        if self.bundle.content_uses_browser and '"webView":true' not in (source.get('ruleToc') or {}).get('chapterUrl', '').replace(' ', ''):
            body.reason = '正文样本依赖浏览器，但导出章节地址未启用 WebView，不能标为通过'
        text, char_count, ok = body.text, body.char_count, body.ok
        if ok:
            report.add(
                _result(
                    "content_text",
                    "章节正文",
                    "passed",
                    f"正文规则提取 {char_count} 字，未发现简介、推荐列表或验证页特征",
                    details={
                        "char_count": char_count,
                        "preview": text[:200],
                        "rule": rules.get("content", ""),
                        "page": page.url,
                        "evidence_version": 2,
                    },
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
        else:
            report.add(
                _result(
                    "content_text",
                    "章节正文",
                    "failed",
                    body.reason,
                    details={
                        "char_count": char_count,
                        "rule": rules.get("content", ""),
                        "page": page.url,
                        "failure_codes": ["CONTENT_TOO_SHORT"],
                    },
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )

        title_check = _run(page.html, page.url, rules.get("title", ""))
        if rules.get("title"):
            expected_title = self.bundle.expected_chapter_title(page)
            title = re.sub(r'\s+', '', title_check.first)
            expected = re.sub(r'\s+', '', expected_title)
            correct_title = bool(title) and (not expected or chapter_titles_match(expected_title, title_check.first))
            message = f"标题: {title_check.first[:60]}" if correct_title else (
                f"章节标题与目录不一致：期望 {expected_title[:60]}，实际 {title_check.first[:60]}"
                if title and expected else "章节标题规则未命中（可选）")
            report.add(
                _result(
                    "content_title",
                    "章节标题",
                    "passed" if correct_title else "partial",
                    message,
                    details={"rule": rules.get("title", ""), "expected": expected_title},
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )

    def _check_content_cross_page(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        page = self.bundle.second_content_page
        if page is None:
            report.add(
                _result(
                    "content_cross_page",
                    "正文规则跨章节验证",
                    "untested",
                    "只有一个正文样本，无法交叉验证" if self.bundle.content_page is not None else "未获得正文样本，无法交叉验证",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return
        c_rules = source.get("ruleContent") or {}
        body = evaluate_content_rule(
            page,
            c_rules.get("content", ""),
            self.bundle.detail_fields.intro,
            self.bundle.expected_chapter_title(page),
            replace_regex=c_rules.get("replaceRegex", ""),
        )
        text, count = body.text, body.char_count
        report.add(
            _result(
                "content_cross_page",
                "正文规则跨章节验证",
                "passed" if body.ok else "failed",
                f"第二章正文 {count} 字" if body.ok else body.reason,
                details={
                    "page": page.url,
                    "preview": text[:120],
                    "failure_codes": [] if body.ok else ["CONTENT_TOO_SHORT"],
                },
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        )

    # ------------------------------------------------------------------
    def _check_pagination(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        content_rules = source.get("ruleContent") or {}
        toc_rules = source.get("ruleToc") or {}
        next_rule = content_rules.get("nextContentUrl", "")
        if not self.bundle.content.paginated and not next_rule:
            report.add(
                _result(
                    "pagination",
                    "分页规则",
                    "not_applicable",
                    "未检测到正文分页",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
        else:
            page = self.bundle.content_page
            url = ""
            if page is not None and next_rule:
                result = _run(page.html, page.url, next_rule)
                url = result.first
            expected = self.bundle.content.next_page_url
            toc_urls = {c.url for c in self.bundle.toc.real_chapters if c.url}
            same_chapter_ok = bool(
                page is not None and url and is_same_chapter_next_page(page.url, url, toc_urls)
            )
            ok = bool(url) and url.startswith(("http://", "https://")) and same_chapter_ok
            if ok and expected:
                ok = url.rstrip("/") == expected.rstrip("/")
            if ok and self.bundle.content_next_page is not None:
                # 闭环验证第 2 页也能用同一正文规则提取内容
                p2 = self.bundle.content_next_page
                p2_vals = _run(p2.html, p2.url, content_rules.get("content", "")).values
                p2_text = _apply_replace_regex(
                    _html_text("\n".join(p2_vals)) if p2_vals else "",
                    content_rules.get("replaceRegex", ""),
                )
                if len(re.sub(r"\s+", "", p2_text)) < 30:
                    ok = False
            pag_codes: list[str] = []
            if not ok:
                pag_codes.append("NEXT_CONTENT_MISFIRE" if url else "NEXT_CONTENT_MISSING")
            report.add(
                _result(
                    "pagination", "分页规则", "passed" if ok else "partial",
                    f"同章续页 URL: {url[:100]}" if ok else (
                        "下一页规则可能跳转至下一章或非同章页面" if url else "未生成可验证的下一页规则"
                    ),
                    details={"nextContentUrl": next_rule, "expected": expected,
                             "page_param": self.bundle.search.analysis.page_param,
                             "failure_codes": pag_codes},
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
        if self.bundle.toc.paginated:
            next_toc = toc_rules.get("nextTocUrl", "")
            page = self.bundle.toc_page
            url = _run(page.html, page.url, next_toc).first if page and next_toc else ""
            expected = self.bundle.toc.next_toc_url
            ok = url.startswith(("http://", "https://")) and (
                not expected or url.rstrip("/") == expected.rstrip("/")
            )
            merged_pages = len(self.bundle.toc_pages)
            if ok and merged_pages > 1:
                suffix = (
                    f"（已完整合并 {merged_pages} 页）"
                    if self.bundle.toc.pagination_complete
                    else f"（已合并前 {merged_pages} 页，受预算截断）"
                )
            else:
                suffix = ""
            report.add(
                _result(
                    "toc_pagination",
                    "目录分页",
                    "passed" if ok else "partial",
                    f"下一页目录 URL: {url}{suffix}" if ok else "目录分页规则未命中正确的下一页 URL",
                    details={
                        "nextTocUrl": next_toc,
                        "merged_pages": merged_pages,
                        "pagination_complete": self.bundle.toc.pagination_complete,
                    },
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )

    def _check_clean(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        content = self.bundle.content
        if not content.ok:
            report.add(
                _result(
                    "content_clean",
                    "正文净化",
                    "not_applicable",
                    "正文未提取成功，无法比较净化效果",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return
        removed = len(content.noise) + len(content.replace_regex)
        page = self.bundle.content_page
        c_rules = source.get("ruleContent") or {}
        rule = c_rules.get("content", "")
        replace_regex = c_rules.get("replaceRegex", "")
        values = _run(page.html, page.url, rule).values if page else []
        raw_cleaned = _html_text("\n".join(values)) if values else ""
        cleaned = _apply_replace_regex(raw_cleaned, replace_regex)
        norm_cleaned = re.sub(r"\s+", "", cleaned)
        leaked_hidden = [
            t for t in getattr(content, "hidden_noise_texts", []) if t and re.sub(r"\s+", "", t) in norm_cleaned
        ]
        has_noise_left = any(
            k in cleaned for k in ("请记住本站", "广告位", "加入书签", "最新域名", "牢记", "www.")
        )
        clean_codes: list[str] = []
        if leaked_hidden:
            clean_codes.append("CONTENT_HAS_HIDDEN_NOISE")
        if has_noise_left:
            clean_codes.append("CONTENT_HAS_AD_NOISE")
        if not cleaned:
            status, message = "partial", "正文规则未提取到可检查的内容"
        elif leaked_hidden:
            status, message = "failed", f"导出正文规则仍泄漏 {len(leaked_hidden)} 处隐藏干扰文本"
        elif has_noise_left:
            status, message = "partial", "正文仍有明显噪音，请检查净化规则"
        elif removed:
            status, message = "passed", f"识别 {removed} 处噪音，净化后无明显广告或隐藏干扰文本"
        else:
            status, message = "not_applicable", "未识别到明显噪音，无需净化"
        report.add(
            _result(
                "content_clean",
                "正文净化",
                status,
                message,
                details={
                    "removed": [f"{n.reason}: {n.sample[:40]}" for n in content.noise],
                    "cleaned_preview": cleaned[:200],
                    "leaked_hidden": leaked_hidden[:5],
                    "failure_codes": clean_codes,
                },
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        )

    def _check_explore(self, source: dict[str, Any], report: TestReport) -> None:
        started = time.monotonic()
        if not self.bundle.explore_kinds:
            report.add(
                _result(
                    "explore",
                    "发现规则",
                    "not_applicable",
                    "网站没有可识别的分类/排行榜入口",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return
        page = self.bundle.explore_page
        rules = source.get("ruleExplore") or {}
        if page is None or not rules:
            report.add(
                _result(
                    "explore",
                    "发现规则",
                    "partial",
                    f"发现 {len(self.bundle.explore_kinds)} 个分类入口，但规则未生成/未验证",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return
        executor = RuleExecutor(page.html, page.url)
        items = executor.select_elements(rules.get("bookList", ""))
        report.add(
            _result(
                "explore",
                "发现规则",
                "passed" if items else "failed",
                f"发现页解析到 {len(items)} 本书"
                if items
                else "发现页 bookList 规则未命中",
                details={"kinds": [k.name for k in self.bundle.explore_kinds]},
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        )

    # ------------------------------------------------------------------
    def _finalize(self, report: TestReport) -> None:
        checks = report.checks
        critical = [c for c in checks if c.name in CRITICAL_CHECKS]
        critical_passed = critical_checks_passed(report)
        critical_failed = any(c.status == "failed" for c in critical)
        failed = [c for c in checks if c.status == "failed"]
        partial = [c for c in checks if c.status == "partial"]
        report.local_parse_verified = critical_passed
        if critical_failed:
            report.overall = "failed"
        elif failed:
            report.overall = "partial"
        elif partial or any(c.status == "untested" for c in checks):
            report.overall = "partial"
        else:
            report.overall = "passed"
        report.notes.extend(
            [
                "本报告为本地规则模拟 + 字段兼容性检查结果。",
                "没有在真实阅读 APP（3.25）中执行导入与阅读测试，APP 内表现可能不同。",
                "若站点改版或增加访问限制，规则可能失效，可使用“书源修复”重新分析。",
            ]
        )
