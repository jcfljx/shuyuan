"""书源生成流水线：输入 URL → 分析 → 规则 → 测试 → 修复 → 保存。

这是后端最核心的编排层；具体能力分别由 analyzer / rule_engine / validator /
repair / storage 模块提供，便于独立测试与替换。
"""

from __future__ import annotations

import time
from typing import Any

from app.ai.analyzer import enhance_with_ai
from app.analyzer.page import Page
from app.analyzer.site import AnalysisBundle, AnalysisError, analyze_site
from app.core.config import get_settings
from app.core.logging import get_logger
from app.crawler.har_fetcher import HarFetcher
from app.crawler.http_client import FetchPolicy, HttpFetcher, detect_active_proxy, policy_from_settings
from app.models.schemas import (
    BookSourceDraft,
    GenerateOptions,
    GenerationResult,
    TestReport,
)
from app.repair.repairer import repair_rule_candidates
from app.rule_engine.builder import build_book_source, summarize_fields
from app.security.url_guard import UnsafeUrlError, check_url, normalize_url
from app.services.task_manager import TaskContext
from app.storage.db import repository
from app.validator.rules_validator import RuleValidator

logger = get_logger(__name__)


class GenerationError(RuntimeError):
    pass


class GenerationService:
    async def run(
        self,
        ctx: TaskContext,
        url: str,
        options: GenerateOptions,
        *,
        har_pages: list | None = None,
        har_only: bool = False,
    ) -> None:
        settings = get_settings()
        started = time.monotonic()
        effective_test_mode = bool(options.test_mode and settings.test_mode)
        if options.test_mode and not settings.test_mode:
            ctx.log(
                "请求了隔离测试模式，但服务器未开启 test_mode；已按生产模式 SSRF 防护执行",
                level="warning",
                stage="security",
            )

        try:
            normalized = normalize_url(url, keep_fragment=True)
        except UnsafeUrlError as exc:
            raise GenerationError(f"网址不合法：{exc}") from exc
        active_proxy = detect_active_proxy(
            proxy_url=settings.proxy_url,
            use_system_proxy=settings.use_system_proxy,
            test_mode=effective_test_mode,
        )
        check = check_url(
            normalized,
            test_mode=effective_test_mode,
            allowed_test_hosts=settings.allowed_test_hosts,
            allow_fake_ip=settings.allow_fake_ip_proxy,
            proxy_mode=bool(active_proxy),
        )
        if not check.allowed:
            if "域名解析失败" in check.reason:
                raise GenerationError(check.reason)
            raise GenerationError(f"网址被安全策略拒绝：{check.reason}")

        ctx.set_status("running", "开始分析网站")
        ctx.stage("fetch", "正在访问网站…")
        ctx.progress(0.02, "检查网址与网络连通性", stage="fetch")

        policy = policy_from_settings(
            settings,
            test_mode=effective_test_mode,
            allow_browser=options.use_browser and settings.enable_browser,
        )
        if active_proxy:
            ctx.log(f"已检测到系统/自定义代理，将通过代理访问外部网站", stage="fetch")
        if options.use_browser and not settings.enable_browser:
            ctx.log("已请求浏览器渲染，但设置中未启用 Playwright；将使用普通 HTTP", level="warning")

        if har_pages:
            ctx.log(
                f"使用 HAR 抓包模式：{len(har_pages)} 个捕获页面"
                + ("（不联网，缺失页面直接失败）" if har_only else "（缺失页面回退真实网络）"),
                stage="fetch",
            )
            fetcher_context = HarFetcher(
                settings, policy, har_pages, allow_network=not har_only
            )
        else:
            fetcher_context = HttpFetcher(settings, policy)

        async with fetcher_context as fetcher:
            try:
                bundle = await analyze_site(
                    normalized,
                    fetcher,
                    settings,
                    test_keyword=options.test_keyword,
                    enable_explore=options.enable_explore,
                    detail_sample_url=options.detail_sample_url,
                    toc_sample_url=options.toc_sample_url,
                    content_sample_url=options.content_sample_url,
                    on_progress=lambda stage, progress, message: ctx.progress(
                        progress, message, stage=stage
                    ),
                )
            except AnalysisError as exc:
                raise GenerationError(str(exc)) from exc
            except UnsafeUrlError as exc:
                raise GenerationError(f"访问被安全策略阻止：{exc}") from exc

            ctx.log(f"网站名称：{bundle.site_name}（{bundle.root_url}）", stage="analyze")
            ctx.log(
                f"发现 {len(bundle.samples)} 个样本页面，访问 {fetcher.request_count} 次",
                stage="analyze",
            )
            if bundle.search.supported:
                ctx.log(
                    f"搜索接口：{bundle.search.analysis.method} {bundle.search.analysis.action}",
                    level="success",
                    stage="search",
                )
            else:
                ctx.log(
                    f"搜索不可用：{bundle.search.analysis.error}",
                    level="warning",
                    stage="search",
                )

            # AI 辅助（可选，失败自动回退）
            ai_candidates = 0
            if options.use_ai:
                if not settings.ai.enabled:
                    ctx.log("已请求 AI 辅助，但未配置可用 AI Provider，跳过", level="warning")
                else:
                    ctx.stage("ai", "AI 正在分析页面结构…")
                    try:
                        candidates = await enhance_with_ai(bundle, settings.ai)
                        ai_candidates = len(candidates)
                        ctx.log(
                            f"AI 返回 {ai_candidates} 条通过本地验证的候选规则",
                            level="success" if ai_candidates else "warning",
                            stage="ai",
                        )
                    except Exception as exc:  # noqa: BLE001
                        ctx.log(f"AI 分析失败，已回退确定性算法：{exc}", level="warning", stage="ai")

            ctx.stage("build", "正在组装书源 JSON…")
            draft = build_book_source(bundle, settings)
            ctx.log(f"书源字段：{summarize_fields(draft.book_source)}", stage="build")

            report: TestReport | None = None
            repairs = []
            if options.auto_test:
                ctx.stage("test", "正在执行本地规则测试…")
                ctx.progress(0.96, "验证搜索/详情/目录/正文规则", stage="test")
                report = RuleValidator(bundle).validate(draft.book_source)
                ctx.log(
                    f"测试结果：{report.overall}，通过 {sum(1 for c in report.checks if c.status == 'passed')}/{len(report.checks)} 项",
                    level="success" if report.overall == "passed" else "warning",
                    stage="test",
                )

                if options.auto_repair and settings.enable_auto_repair and any(c.status in {'failed', 'partial'} for c in report.checks):
                    ctx.stage("repair", "检测到失败项，尝试自动修复…")
                    for round_index in range(1, settings.auto_repair_rounds + 1):
                        if ctx.cancelled:
                            raise GenerationError("任务已取消")
                        fixed, actions = repair_rule_candidates(
                            bundle, draft.book_source, report.checks
                        )
                        repairs.extend(actions)
                        if not actions:
                            ctx.log(
                                f"第 {round_index} 轮：没有可用替代候选，停止修复",
                                level="warning",
                                stage="repair",
                            )
                            break
                        for action in actions:
                            action.round = round_index
                        improved = any(action.success for action in actions)
                        new_report = RuleValidator(bundle).validate(fixed)
                        ctx.log(
                            f"第 {round_index} 轮修复：{len(actions)} 次尝试，结果 {new_report.overall}",
                            level="success" if improved else "warning",
                            stage="repair",
                        )
                        report = new_report
                        if report.overall == "passed" or not improved:
                            break
                    draft = build_book_source(bundle, settings, report=report)

            draft = build_book_source(bundle, settings, report=report)
            if not draft.verified:
                ctx.log(
                    "书源未通过全部关键验证，将以“未验证草稿”形式保存并标记",
                    level="warning",
                    stage="save",
                )

            ctx.stage("save", "正在保存书源…")
            source_id = repository.upsert(
                draft.book_source,
                report=report.model_dump() if report else None,
                warnings=draft.warnings,
                source_type="generated",
            )
            ctx.log(f"书源已保存（ID: {source_id}）", level="success", stage="save")

            elapsed_ms = int((time.monotonic() - started) * 1000)
            result = GenerationResult(
                task_id=ctx.state.id,
                source_id=source_id,
                site=bundle.to_site_analysis(draft.book_source),
                draft=draft,
                report=report or TestReport(),
                repairs=repairs,
                requests_made=fetcher.request_count,
                elapsed_ms=elapsed_ms,
                limitations=bundle.limitations + bundle.notes,
            )
            ctx.state.result = result
            status = {
                "passed": "succeeded",
                "partial": "partial",
                "failed": "failed",
                "untested": "partial",
            }.get(result.report.overall, "partial")
            ctx.log(
                f"完成：{self._summary_message(result)}（耗时 {elapsed_ms} ms，请求 {fetcher.request_count} 次）",
                level="success" if status == "succeeded" else "warning",
                stage="done",
            )
            ctx.set_status(status, self._summary_message(result))

    @staticmethod
    def _summary_message(result: GenerationResult) -> str:
        report = result.report
        if report.overall == "passed":
            return "书源已生成并通过本地验证（真实 APP 导入未实测）"
        if report.overall == "partial":
            if result.draft.verified:
                pending = [c.label for c in report.checks if c.status in {'failed', 'partial', 'untested'}]
                if not result.site.search.supported:
                    pending.insert(0, '搜索功能')
                return '关键解析已通过；仍需检查：' + '、'.join(pending[:3])
            return "书源已生成，部分检查未通过，请查看测试报告"
        if report.overall == "failed":
            return "书源关键规则验证失败，仅作为未验证草稿导出"
        return "书源已生成，但未执行测试"

    async def run_with_assist(
        self,
        ctx: TaskContext,
        url: str,
        options: GenerateOptions,
        *,
        html: str,
        page_type: str = "",
    ) -> None:
        """用户辅助模式：用用户合法获取的 HTML 代替输入页面，其余流程在线继续。"""
        settings = get_settings()
        effective_test_mode = bool(options.test_mode and settings.test_mode)
        if not html.strip():
            raise GenerationError("辅助 HTML 为空")
        try:
            normalized = normalize_url(url or "http://example.invalid/")
        except UnsafeUrlError as exc:
            raise GenerationError(f"辅助模式的站点 URL 不合法：{exc}") from exc
        page = Page(html, normalized)
        ctx.log(f"使用用户提供的 HTML（{len(html)} 字节）作为输入页面", stage="fetch")
        ctx.set_status("running", "使用辅助 HTML 开始分析")
        policy = policy_from_settings(
            settings,
            test_mode=effective_test_mode,
            allow_browser=False,
        )
        async with HttpFetcher(settings, policy) as fetcher:
            try:
                bundle = await analyze_site(
                    normalized,
                    fetcher,
                    settings,
                    test_keyword=options.test_keyword,
                    enable_explore=options.enable_explore,
                    input_page_override=page,
                    detail_sample_url=options.detail_sample_url,
                    toc_sample_url=options.toc_sample_url,
                    content_sample_url=options.content_sample_url,
                    on_progress=lambda stage, progress, message: ctx.progress(
                        progress, message, stage=stage
                    ),
                )
            except AnalysisError as exc:
                raise GenerationError(str(exc)) from exc
            draft = build_book_source(bundle, settings)
            report = RuleValidator(bundle).validate(draft.book_source) if options.auto_test else None
            draft = build_book_source(bundle, settings, report=report)
            source_id = repository.upsert(
                draft.book_source,
                report=report.model_dump() if report else None,
                warnings=draft.warnings,
                source_type="assisted",
            )
            ctx.state.result = GenerationResult(
                task_id=ctx.state.id,
                site=bundle.to_site_analysis(draft.book_source),
                draft=draft,
                report=report or TestReport(),
                requests_made=fetcher.request_count,
                elapsed_ms=0,
                limitations=bundle.limitations + bundle.notes,
            )
            ctx.set_status(
                "succeeded" if draft.verified else "partial",
                self._summary_message(ctx.state.result),
            )
