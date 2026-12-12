"""P0 Golden Corpus 评分器、基线快照读写与 CLI。

运行方式：
  python -m fixtures.golden_corpus.scorer --update-baseline
  python -m fixtures.golden_corpus.scorer --check
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

# 确保以模块或脚本方式运行时 backend 都在 sys.path
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.analyzer.body_quality import html_text as _html_text
from app.analyzer.site import AnalysisError, analyze_site
from app.analyzer.toc import read_toc_pages
from app.core.config import Settings
from app.crawler.har_fetcher import HarFetcher
from app.crawler.http_client import FetchPolicy
from app.repair.repairer import repair_rule_candidates
from app.rule_engine.builder import build_book_source
from app.rule_engine.legado_parse import RuleExecutor
from app.validator.rules_validator import RuleValidator

from fixtures.golden_corpus.fetcher import GoldenFetcher
from fixtures.golden_corpus.models import (
    FC_ANALYSIS_ERROR,
    FC_AUTHOR_MISMATCH,
    FC_AUTHOR_MISSING,
    FC_CONTENT_HAS_AD_NOISE,
    FC_CONTENT_HAS_HIDDEN_NOISE,
    FC_CONTENT_MISSING,
    FC_CONTENT_OVER_CLEANED,
    FC_CONTENT_TOO_SHORT,
    FC_COVER_MISMATCH,
    FC_HAR_XHR_UNEXTRACTED,
    FC_NAME_CONSTANT_ACROSS_BOOKS,
    FC_NAME_MISMATCH,
    FC_NAME_MISMATCH_SITE_NAME,
    FC_NEXT_CONTENT_MISFIRE,
    FC_NEXT_CONTENT_MISSING,
    FC_SEARCH_302_UNHANDLED,
    FC_SEARCH_MISSING,
    FC_SEARCH_UNEXPECTED_SUPPORTED,
    FC_TOC_FIRST_MISMATCH,
    FC_TOC_LAST_MISMATCH,
    FC_VERIFICATION_FAILED,
    BaselineReport,
    GoldenSite,
    SiteScore,
)
from fixtures.golden_corpus.sites import all_golden_sites

BASELINE_PATH = Path(__file__).resolve().parent / "baseline.json"
SCHEMA_VERSION = 1
_WS_RE = re.compile(r"[\s\u3000]+")


def _norm(value: str) -> str:
    return _WS_RE.sub("", value or "").strip()


def apply_legado_replace_regex(text: str, replace_regex: str) -> str:
    """按 Legado 3.25 规则应用 ruleContent.replaceRegex。"""
    if not text or not replace_regex:
        return text
    out = text
    for raw_line in replace_regex.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("##"):
            parts = line[2:].split("##")
            pattern = parts[0]
            replacement = parts[1] if len(parts) >= 2 else ""
        else:
            pattern = line
            replacement = ""
        if not pattern:
            continue
        try:
            out = re.sub(pattern, replacement, out, flags=re.S)
        except re.error:
            continue
    return out


def _eval_content_text(html: str, url: str, content_rules: dict[str, Any]) -> str:
    rule = str(content_rules.get("content") or "")
    if not rule:
        return ""
    values = RuleExecutor(html, url).execute(rule).values
    raw = _html_text("\n".join(values)) if values else ""
    replace_regex = str(content_rules.get("replaceRegex") or "")
    return apply_legado_replace_regex(raw, replace_regex)


async def score_site(site: GoldenSite) -> SiteScore:
    """对单个 GoldenSite 运行完整分析 → 构源 → 验证 → 自动修复 → 真值规则回放评分。"""
    started = time.monotonic()
    settings = Settings(
        min_request_interval=0,
        max_sample_pages=16,
        max_requests_per_task=60,
        enable_browser=False,
        enable_auto_repair=True,
        auto_repair_rounds=2,
    )
    policy = FetchPolicy(
        test_mode=True,
        allowed_test_hosts=[],
        max_requests=60,
        allow_browser=False,
    )
    if site.mode == "har":
        fetcher: Any = HarFetcher(settings, policy, site.har_pages, allow_network=False)
    else:
        fetcher = GoldenFetcher(site.routes, max_requests=60)

    failure_codes: list[str] = []
    field_accuracy: dict[str, bool] = {}
    extracted: dict[str, Any] = {}
    noise_leak = False
    verified = False
    error_msg = ""

    async with fetcher:
        try:
            bundle = await analyze_site(
                site.entry_url,
                fetcher,
                settings,
                enable_explore=site.enable_explore,
            )
        except AnalysisError as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            error_msg = str(exc)
            failure_codes.append(FC_ANALYSIS_ERROR)
            if site.mode == "har":
                failure_codes.append(FC_HAR_XHR_UNEXTRACTED)
            field_accuracy = {
                "name": False,
                "author": False,
                "toc_first": False,
                "toc_last": False,
                "content_contains": False,
                "content_clean": False,
            }
            if site.ground_truth.expect_search_supported is not None:
                field_accuracy["search"] = False
            if site.ground_truth.expect_next_content_url:
                field_accuracy["pagination"] = False
            return SiteScore(
                site_id=site.site_id,
                target_phase=site.target_phase,
                mode=site.mode,
                is_negative_control=site.is_negative_control,
                expected_verified=site.expected_verified,
                known_failure_codes=list(site.known_failure_codes),
                verified=False,
                passed=False,
                failure_codes=sorted(set(failure_codes)),
                field_accuracy=field_accuracy,
                noise_leak=False,
                requests=fetcher.request_count,
                elapsed_ms=elapsed_ms,
                extracted=extracted,
                error=error_msg,
            )

        draft = build_book_source(bundle, settings)
        source = draft.book_source
        report = RuleValidator(bundle).validate(source)
        if any(c.status in {"failed", "partial"} for c in report.checks):
            for _ in range(settings.auto_repair_rounds):
                fixed, actions = repair_rule_candidates(bundle, source, report.checks)
                if not actions:
                    break
                new_report = RuleValidator(bundle).validate(fixed)
                source = fixed
                report = new_report
                if report.overall == "passed" or not any(a.success for a in actions):
                    break
        draft = build_book_source(bundle, settings, report=report)
        source = draft.book_source
        verified = bool(report.local_parse_verified)
        if not verified:
            failure_codes.append(FC_VERIFICATION_FAILED)

        gt = site.ground_truth
        book_info = source.get("ruleBookInfo") or {}
        toc_rules = source.get("ruleToc") or {}
        content_rules = source.get("ruleContent") or {}

        # 1. 详情页书名 / 作者 / 封面（直接执行导出规则）
        detail_page = bundle.detail_page
        got_name = ""
        got_author = ""
        got_cover = ""
        if detail_page is not None:
            if book_info.get("name"):
                got_name = RuleExecutor(detail_page.html, detail_page.url).execute(book_info["name"]).first
            if book_info.get("author"):
                got_author = RuleExecutor(detail_page.html, detail_page.url).execute(book_info["author"]).first
            if book_info.get("coverUrl"):
                got_cover = RuleExecutor(detail_page.html, detail_page.url).execute(book_info["coverUrl"]).first

        extracted["name"] = got_name
        extracted["author"] = got_author
        extracted["cover"] = got_cover

        name_ok = _norm(got_name) == _norm(gt.name)
        field_accuracy["name"] = name_ok
        if not name_ok:
            if any(_norm(bad) and _norm(bad) == _norm(got_name) for bad in gt.forbidden_names):
                failure_codes.append(FC_NAME_MISMATCH_SITE_NAME)
            else:
                failure_codes.append(FC_NAME_MISMATCH)

        # 检查两本详情页书名是否退化为相同常量（即使未命中 forbidden_names 也能揪出）
        second_detail = bundle.second_detail_page
        if second_detail is not None and book_info.get("name") and got_name:
            second_name = RuleExecutor(second_detail.html, second_detail.url).execute(book_info["name"]).first
            extracted["second_name"] = second_name
            if second_name and _norm(second_name) == _norm(got_name):
                failure_codes.append(FC_NAME_CONSTANT_ACROSS_BOOKS)
                field_accuracy["name"] = False
        elif not name_ok and any(_norm(bad) == _norm(got_name) for bad in gt.forbidden_names):
            # 站名占了 h1 时，other_details 可能也未识别出第二本书；用静态第二本详情路由兜底验证常量问题
            for route_url, route in site.routes.items():
                if detail_page is not None and route_url.startswith("http") and "/book/" in route_url and route_url.endswith("/") and route_url != detail_page.url:
                    other_name = RuleExecutor(route.body, route_url).execute(book_info.get("name", "")).first
                    if other_name and _norm(other_name) == _norm(got_name):
                        failure_codes.append(FC_NAME_CONSTANT_ACROSS_BOOKS)
                        break

        author_ok = _norm(got_author) == _norm(gt.author)
        field_accuracy["author"] = author_ok
        if not author_ok:
            failure_codes.append(FC_AUTHOR_MISSING if not _norm(got_author) else FC_AUTHOR_MISMATCH)

        if gt.cover_contains:
            cover_ok = gt.cover_contains in got_cover
            field_accuracy["cover"] = cover_ok
            if not cover_ok:
                failure_codes.append(FC_COVER_MISMATCH)

        # 2. 目录首尾章
        toc_first = ""
        toc_last = ""
        if bundle.toc_pages and toc_rules:
            chapters, _ = read_toc_pages(bundle.toc_pages, toc_rules)
            real_chapters = [c for c in chapters if not c.is_volume]
            if real_chapters:
                toc_first = real_chapters[0].title
                toc_last = real_chapters[-1].title
        extracted["toc_first"] = toc_first
        extracted["toc_last"] = toc_last
        toc_first_ok = _norm(toc_first) == _norm(gt.toc_first)
        toc_last_ok = _norm(toc_last) == _norm(gt.toc_last)
        field_accuracy["toc_first"] = toc_first_ok
        field_accuracy["toc_last"] = toc_last_ok
        if not toc_first_ok:
            failure_codes.append(FC_TOC_FIRST_MISMATCH)
        if not toc_last_ok:
            failure_codes.append(FC_TOC_LAST_MISMATCH)

        # 3. 正文内容 + 净化效果（含 replaceRegex）
        content_text = ""
        if bundle.content_page is not None:
            content_text = _eval_content_text(bundle.content_page.html, bundle.content_page.url, content_rules)
        norm_content = _norm(content_text)
        extracted["content_chars"] = len(norm_content)

        if not norm_content:
            field_accuracy["content_contains"] = False
            field_accuracy["content_clean"] = False
            failure_codes.append(FC_CONTENT_MISSING)
        else:
            missing_phrases = [p for p in gt.content_contains if _norm(p) not in norm_content]
            contains_ok = len(missing_phrases) == 0
            field_accuracy["content_contains"] = contains_ok
            if not contains_ok:
                failure_codes.append(FC_CONTENT_OVER_CLEANED)
            if len(norm_content) < gt.min_content_chars:
                failure_codes.append(FC_CONTENT_TOO_SHORT)

            hidden_hits = [bad for bad in gt.hidden_forbidden if _norm(bad) in norm_content]
            ad_hits = [
                bad
                for bad in gt.content_forbidden
                if bad not in gt.hidden_forbidden and _norm(bad) in norm_content
            ]
            if hidden_hits:
                failure_codes.append(FC_CONTENT_HAS_HIDDEN_NOISE)
                noise_leak = True
            if ad_hits:
                failure_codes.append(FC_CONTENT_HAS_AD_NOISE)
                noise_leak = True
            field_accuracy["content_clean"] = not noise_leak
            if hidden_hits or ad_hits:
                extracted["leaked_noise"] = hidden_hits + ad_hits

        # 4. 正文分页闭环验证（不串入下一章）
        if gt.expect_next_content_url:
            next_rule = str(content_rules.get("nextContentUrl") or "")
            next_url = ""
            if bundle.content_page is not None and next_rule:
                next_url = RuleExecutor(bundle.content_page.html, bundle.content_page.url).execute(next_rule).first
            extracted["next_content_url"] = next_url
            if not next_url:
                field_accuracy["pagination"] = False
                failure_codes.append(FC_NEXT_CONTENT_MISSING)
            else:
                next_res = await fetcher.fetch(next_url, allow_browser_fallback=False)
                if not next_res.ok:
                    field_accuracy["pagination"] = False
                    failure_codes.append(FC_NEXT_CONTENT_MISFIRE)
                else:
                    p2_text = _norm(_eval_content_text(next_res.text, next_res.final_url or next_url, content_rules))
                    has_expected = all(_norm(p) in p2_text for p in gt.second_page_content_contains)
                    no_next_chapter = all(_norm(p) not in p2_text for p in gt.second_page_content_forbidden)
                    # 同时检查末页（第 3 页）执行 nextContentUrl 不能跳进下一章
                    p3_clean = True
                    p2_next = RuleExecutor(next_res.text, next_res.final_url or next_url).execute(next_rule).first
                    if p2_next:
                        p3_res = await fetcher.fetch(p2_next, allow_browser_fallback=False)
                        if p3_res.ok:
                            p3_next = RuleExecutor(p3_res.text, p3_res.final_url or p2_next).execute(next_rule).first
                            if p3_next:
                                p4_res = await fetcher.fetch(p3_next, allow_browser_fallback=False)
                                if p4_res.ok:
                                    p4_text = _norm(_eval_content_text(p4_res.text, p4_res.final_url or p3_next, content_rules))
                                    if any(_norm(p) in p4_text for p in gt.second_page_content_forbidden):
                                        p3_clean = False
                    pag_ok = has_expected and no_next_chapter and p3_clean
                    field_accuracy["pagination"] = pag_ok
                    if not pag_ok:
                        failure_codes.append(FC_NEXT_CONTENT_MISFIRE)

        # 5. 搜索支持度检查
        if gt.expect_search_supported is not None:
            got_search = bool(bundle.search.supported and source.get("ruleSearch"))
            extracted["search_supported"] = got_search
            search_ok = got_search == gt.expect_search_supported
            field_accuracy["search"] = search_ok
            if not search_ok:
                if gt.expect_search_supported:
                    failure_codes.append(
                        FC_SEARCH_302_UNHANDLED if site.site_id == "search_302_exact" else FC_SEARCH_MISSING
                    )
                else:
                    failure_codes.append(FC_SEARCH_UNEXPECTED_SUPPORTED)

    elapsed_ms = int((time.monotonic() - started) * 1000)
    unique_codes = sorted(set(failure_codes))
    passed = verified and len(unique_codes) == 0
    return SiteScore(
        site_id=site.site_id,
        target_phase=site.target_phase,
        mode=site.mode,
        is_negative_control=site.is_negative_control,
        expected_verified=site.expected_verified,
        known_failure_codes=list(site.known_failure_codes),
        verified=verified,
        passed=passed,
        failure_codes=unique_codes,
        field_accuracy=field_accuracy,
        noise_leak=noise_leak,
        requests=fetcher.request_count,
        elapsed_ms=elapsed_ms,
        extracted=extracted,
        error=error_msg,
    )


def compute_report(
    scores: list[SiteScore],
    previous_baseline: dict[str, Any] | None = None,
) -> BaselineReport:
    gate_sites = [s for s in scores if s.expected_verified]
    gate_pass_rate = (
        sum(1 for s in gate_sites if s.passed) / len(gate_sites) if gate_sites else 1.0
    )

    phases = sorted({s.target_phase for s in scores})
    target_pass_rates: dict[str, float] = {}
    for phase in phases:
        group = [s for s in scores if s.target_phase == phase]
        target_pass_rates[phase] = sum(1 for s in group if s.passed) / len(group) if group else 1.0

    known_fail_count = sum(1 for s in scores if (not s.expected_verified) and (not s.passed))

    prev_map: dict[str, dict[str, Any]] = {}
    if previous_baseline and isinstance(previous_baseline.get("sites"), list):
        prev_map = {item["site_id"]: item for item in previous_baseline["sites"] if "site_id" in item}

    regression_count = 0
    for s in scores:
        prev = prev_map.get(s.site_id)
        if prev is not None:
            if prev.get("passed") and not s.passed:
                regression_count += 1
        elif s.expected_verified and not s.passed:
            regression_count += 1

    noise_leak_rate = sum(1 for s in scores if s.noise_leak) / len(scores) if scores else 0.0

    http_sites = [s for s in scores if s.mode == "http"]
    har_sites = [s for s in scores if s.mode == "har"]
    avg_requests_http = sum(s.requests for s in http_sites) / len(http_sites) if http_sites else 0.0
    avg_requests_har = sum(s.requests for s in har_sites) / len(har_sites) if har_sites else 0.0

    field_totals: dict[str, list[bool]] = {}
    for s in scores:
        for k, ok in s.field_accuracy.items():
            field_totals.setdefault(k, []).append(ok)
    field_accuracy_summary = {
        k: (sum(1 for ok in vals if ok) / len(vals) if vals else 0.0)
        for k, vals in sorted(field_totals.items())
    }

    return BaselineReport(
        schema_version=SCHEMA_VERSION,
        site_count=len(scores),
        gate_pass_rate=gate_pass_rate,
        target_pass_rates=target_pass_rates,
        known_fail_count=known_fail_count,
        regression_count=regression_count,
        noise_leak_rate=noise_leak_rate,
        avg_requests_http=avg_requests_http,
        avg_requests_har=avg_requests_har,
        field_accuracy_summary=field_accuracy_summary,
        sites=scores,
    )


async def run_all(
    sites: list[GoldenSite] | None = None,
    previous_baseline: dict[str, Any] | None = None,
) -> BaselineReport:
    target_sites = sites if sites is not None else all_golden_sites()
    scores: list[SiteScore] = []
    for site in target_sites:
        scores.append(await score_site(site))
    return compute_report(scores, previous_baseline=previous_baseline)


def load_baseline(path: Path = BASELINE_PATH) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save_baseline(report: BaselineReport, path: Path = BASELINE_PATH) -> None:
    path.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def format_report(report: BaselineReport) -> str:
    lines = [
        f"=== Golden Corpus 评分报告（共 {report.site_count} 个站型）===",
        f"gate_pass_rate    : {report.gate_pass_rate * 100:.1f}%",
        f"target_pass_rates : "
        + ", ".join(f"{k}={v * 100:.1f}%" for k, v in report.target_pass_rates.items()),
        f"known_fail_count  : {report.known_fail_count}",
        f"regression_count  : {report.regression_count}",
        f"noise_leak_rate   : {report.noise_leak_rate * 100:.1f}%",
        f"avg_requests      : http={report.avg_requests_http:.2f}, har={report.avg_requests_har:.2f}",
        "field_accuracy    : "
        + ", ".join(f"{k}={v * 100:.0f}%" for k, v in report.field_accuracy_summary.items()),
        "",
        f"{'site_id':<30} {'phase':<5} {'exp':<5} {'pass':<5} {'req':<4} {'leak':<5} failure_codes",
        "-" * 96,
    ]
    for s in report.sites:
        codes = ",".join(s.failure_codes) if s.failure_codes else "-"
        lines.append(
            f"{s.site_id:<30} {s.target_phase:<5} {str(s.expected_verified):<5} "
            f"{str(s.passed):<5} {s.requests:<4} {str(s.noise_leak):<5} {codes}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Golden Corpus 离线基线评分器")
    parser.add_argument("--update-baseline", action="store_true", help="运行并更新 baseline.json")
    parser.add_argument("--check", action="store_true", help="对比 baseline.json 执行门禁校验")
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH, help="基线文件路径")
    args = parser.parse_args(argv)

    prev = load_baseline(args.baseline)
    report = asyncio.run(run_all(previous_baseline=prev))
    print(format_report(report))

    if args.update_baseline:
        save_baseline(report, args.baseline)
        print(f"\n已更新基线快照：{args.baseline}")
        return 0

    if args.check:
        errors: list[str] = []
        if report.gate_pass_rate < 1.0:
            errors.append(f"gate_pass_rate={report.gate_pass_rate:.2%} < 100%")
        if report.regression_count > 0:
            errors.append(f"regression_count={report.regression_count} > 0")
        if prev is not None and report.known_fail_count > int(prev.get("known_fail_count", 999)):
            errors.append(
                f"known_fail_count={report.known_fail_count} 超过了基线 {prev.get('known_fail_count')}"
            )
        if errors:
            print("\n基线门禁未通过：" + "；".join(errors), file=sys.stderr)
            return 1
        print("\n基线门禁检查通过。")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
