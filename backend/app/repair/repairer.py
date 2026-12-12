"""自动修复模块。

两条路径：
1. 生成阶段修复：一个字段在第二个页面/章节验证失败时，从候选规则里换一个更好的；
2. 已有书源修复：重新分析网站，生成新规则并与原书源对比，保留原始版本。

所有修复都有最大轮次限制（默认 3 轮），并记录 before/after，禁止无限循环。
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from app.analyzer.content import (
    content_block_candidates,
    diff_content_ad_noise,
    extract_content,
)
from app.analyzer.detail import (
    _find_anchor_by_href,
    _next_content_rule_for,
    _replace_regex_lines,
    build_content_rules,
    build_detail_rules,
)
from app.analyzer.site import AnalysisBundle
from app.analyzer.toc import extract_toc, toc_rule_dict
from app.core.logging import get_logger
from app.models.schemas import CheckResult, RepairAction
from app.rule_engine.legado_parse import RuleExecutor
from app.validator.rules_validator import RuleValidator

logger = get_logger(__name__)

MAX_REPAIR_ROUNDS = 3


def _collect_failure_codes(checks: list[CheckResult]) -> set[str]:
    codes: set[str] = set()
    for check in checks:
        if check.status not in {"failed", "partial"}:
            continue
        raw = check.details.get("failure_codes") if isinstance(check.details, dict) else None
        if isinstance(raw, list):
            codes.update(str(code) for code in raw if code)
    return codes


def repair_rule_candidates(
    bundle: AnalysisBundle,
    source: dict,
    report_checks: list[CheckResult],
    *,
    max_rounds: int = MAX_REPAIR_ROUNDS,
) -> tuple[dict, list[RepairAction]]:
    """失败原因驱动的多路径修复：按 failure_codes 定向切换异构候选，不增加网络请求。"""
    repaired = copy.deepcopy(source)
    actions: list[RepairAction] = []
    if max_rounds <= 0:
        return repaired, actions
    validator = RuleValidator(bundle)
    baseline = validator.validate(repaired)
    ranks = {"passed": 3, "not_applicable": 3, "partial": 1, "untested": 0, "failed": -1}

    def needs_repair(targets: set[str]) -> bool:
        return any(c.name in targets and c.status in {"failed", "partial"} for c in baseline.checks)

    def current_failure_codes() -> set[str]:
        return _collect_failure_codes(baseline.checks) | _collect_failure_codes(report_checks)

    def attempt(
        group: str,
        replacements: dict[str, str],
        targets: set[str],
        *,
        removals: set[str] | None = None,
        reason_hint: str = "",
    ) -> bool:
        nonlocal repaired, baseline
        old_rules = repaired.get(group) or {}
        changes = {k: v for k, v in replacements.items() if v and old_rules.get(k) != v}
        drops = [k for k in (removals or set()) if k in old_rules]
        if not changes and not drops:
            return False
        trial = copy.deepcopy(repaired)
        new_group = {**old_rules, **changes}
        for drop_key in drops:
            new_group.pop(drop_key, None)
        trial[group] = new_group
        report = validator.validate(trial)
        before = {c.name: ranks[c.status] for c in baseline.checks}
        after = {c.name: ranks[c.status] for c in report.checks}
        success = (
            any(after.get(name, -1) > before.get(name, -1) for name in targets)
            and all(after.get(name, -1) >= rank for name, rank in before.items())
        )
        prefix = f"[{reason_hint}] " if reason_hint else ""
        for key, value in changes.items():
            actions.append(RepairAction(
                round=1, field=f"{group}.{key}", old_rule=old_rules.get(key, ""),
                new_rule=value, reason=prefix + ("样本页面重新执行：目标检查改善，其他检查未退化"
                if success else "候选未改善目标检查或使其他检查退化，保留原规则"),
                success=success,
            ))
        for drop_key in drops:
            actions.append(RepairAction(
                round=1, field=f"{group}.{drop_key}", old_rule=old_rules.get(drop_key, ""),
                new_rule="", reason=prefix + ("移除失效规则后目标检查改善"
                if success else "移除规则未改善目标检查，保留原规则"),
                success=success,
            ))
        if success:
            repaired, baseline = trial, report
        return success

    # 1. 详情页多路径修复（结合第二本详情页与站名，按 failure_codes 过滤常量/站名候选）
    if bundle.detail_page is not None:
        fresh_rules = build_detail_rules(
            bundle.detail_page,
            bundle.detail_fields,
            second_page=bundle.second_detail_page,
            second_fields=bundle.second_detail_fields,
            site_name=bundle.site_name,
        )
        detail_targets = {
            "name": {"detail_name", "detail_cross_page"},
            "author": {"detail_author"},
            "coverUrl": {"detail_cover"},
            "tocUrl": {"detail_toc_url"},
        }
        codes = current_failure_codes()
        site_norm = re.sub(r"\s+", "", bundle.site_name or "")
        for field, targets in detail_targets.items():
            if not needs_repair(targets):
                continue
            existing = next((r for r in bundle.detail_rules if r.field == field), None)
            fresh = next((r for r in fresh_rules if r.field == field), None)
            candidates = sorted(
                (existing.candidates if existing else []) + (fresh.candidates if fresh else []),
                key=lambda c: c.score, reverse=True,
            )
            seen = {(repaired.get("ruleBookInfo") or {}).get(field, "")}
            attempts = 0
            for candidate in candidates:
                if candidate.rule in seen or candidate.score <= 0:
                    continue
                # 若明确报常量/站名错误，跳过同样在两页同值或等于站名的候选
                if field == "name" and ({"NAME_CONSTANT_ACROSS_BOOKS", "NAME_MISMATCH_SITE_NAME"} & codes):
                    v1 = RuleExecutor(bundle.detail_page.html, bundle.detail_page.url).execute(candidate.rule).first
                    if site_norm and re.sub(r"\s+", "", v1) == site_norm:
                        continue
                    if bundle.second_detail_page is not None:
                        v2 = RuleExecutor(bundle.second_detail_page.html, bundle.second_detail_page.url).execute(candidate.rule).first
                        if v1 and v2 and re.sub(r"\s+", "", v1) == re.sub(r"\s+", "", v2):
                            continue
                seen.add(candidate.rule)
                attempts += 1
                hint = "NAME_DIFF_REPAIR" if field == "name" and ({"NAME_CONSTANT_ACROSS_BOOKS", "NAME_MISMATCH_SITE_NAME"} & codes) else ""
                if attempt("ruleBookInfo", {field: candidate.rule}, targets, reason_hint=hint):
                    selected = existing or fresh
                    if selected is not None:
                        selected.rule = candidate.rule
                        selected.confidence = min(0.99, candidate.score / 85)
                        if existing is None:
                            bundle.detail_rules.append(selected)
                    break
                if attempts >= max_rounds:
                    break

    # 2. 目录修复
    toc_targets = {"toc_list", "toc_pagination"}
    if bundle.toc_page is not None and needs_repair(toc_targets):
        fresh_toc = extract_toc(bundle.toc_page)
        if fresh_toc.ok:
            if bundle.toc_extra_pages:
                fresh_toc.merged_pages = 1 + len(bundle.toc_extra_pages)
                fresh_toc.pagination_urls = [p.url for p in bundle.toc_pages]
                fresh_toc.pagination_complete = bundle.toc.pagination_complete
            if attempt("ruleToc", toc_rule_dict(fresh_toc), toc_targets):
                bundle.toc = fresh_toc

    # 3. 正文多路径定向修复（按 failure_codes 分流：净化 / 分页 / 容器切换）
    content_targets = {"content_text", "content_cross_page", "content_title", "pagination", "content_clean"}
    if bundle.content_page is not None and needs_repair(content_targets):
        codes = current_failure_codes()

        # 3a. 隐藏噪声或跨章广告泄漏：定向补齐 replaceRegex
        if ({"CONTENT_HAS_HIDDEN_NOISE", "CONTENT_HAS_AD_NOISE"} & codes) or needs_repair({"content_clean"}):
            fresh_c = extract_content(bundle.content_page)
            if fresh_c.ok:
                for hidden_t in bundle.content.hidden_noise_texts:
                    if hidden_t not in fresh_c.hidden_noise_texts:
                        fresh_c.hidden_noise_texts.append(hidden_t)
                if bundle.second_content and bundle.second_content.ok:
                    for pat in diff_content_ad_noise(fresh_c, bundle.second_content):
                        if pat not in fresh_c.ad_diff_regex:
                            fresh_c.ad_diff_regex.append(pat)
                for pat in bundle.content.ad_diff_regex:
                    if pat not in fresh_c.ad_diff_regex:
                        fresh_c.ad_diff_regex.append(pat)
                replace_lines = _replace_regex_lines(fresh_c)
                if replace_lines:
                    if attempt(
                        "ruleContent",
                        {"replaceRegex": replace_lines},
                        {"content_clean", "content_text"},
                        reason_hint="CONTENT_NOISE_REPAIR",
                    ):
                        bundle.content.hidden_noise_texts = list(fresh_c.hidden_noise_texts)
                        bundle.content.ad_diff_regex = list(fresh_c.ad_diff_regex)

        # 3b. 正文分页串章或缺失：定向加 :contains(下一页) 或移除无效分页
        if ({"NEXT_CONTENT_MISFIRE", "NEXT_CONTENT_MISSING"} & codes) or needs_repair({"pagination"}):
            if bundle.content.paginated and bundle.content.next_page_url:
                anchor = _find_anchor_by_href(bundle.content_page, bundle.content.next_page_url)
                if anchor is not None:
                    guarded = _next_content_rule_for(
                        bundle.content_page, anchor, bundle.content.next_page_url
                    )
                    if guarded:
                        attempt(
                            "ruleContent",
                            {"nextContentUrl": guarded},
                            {"pagination"},
                            reason_hint="NEXT_CONTENT_GUARD",
                        )
            elif (repaired.get("ruleContent") or {}).get("nextContentUrl"):
                attempt(
                    "ruleContent",
                    {},
                    {"pagination"},
                    removals={"nextContentUrl"},
                    reason_hint="DROP_INVALID_NEXT_CONTENT",
                )

        # 3c. 正文主体提取失败或过短：先重抽正文，再遍历备选容器 CSS 候选池
        if needs_repair({"content_text", "content_cross_page", "content_title"}):
            fresh_content = extract_content(bundle.content_page)
            if fresh_content.ok:
                # 保留已合并的跨章净化正则与已校验的分页状态
                fresh_content.ad_diff_regex = list(bundle.content.ad_diff_regex)
                fresh_content.paginated = bundle.content.paginated
                fresh_content.next_page_url = bundle.content.next_page_url
                if attempt(
                    "ruleContent",
                    build_content_rules(bundle.content_page, fresh_content),
                    content_targets,
                    reason_hint="CONTENT_REEXTRACT",
                ):
                    bundle.content = fresh_content
            if needs_repair({"content_text", "content_cross_page"}):
                tried = {(repaired.get("ruleContent") or {}).get("content", "")}
                for alt_sel in content_block_candidates(bundle.content_page, limit=4):
                    alt_rule = f"{alt_sel}@html"
                    if alt_rule in tried:
                        continue
                    tried.add(alt_rule)
                    if attempt(
                        "ruleContent",
                        {"content": alt_rule},
                        {"content_text", "content_cross_page"},
                        reason_hint="CONTENT_ALT_CONTAINER",
                    ):
                        break
    return repaired, actions


def diff_sources(old: dict, new: dict) -> list[dict[str, Any]]:
    """比较两个书源的规则差异，供前端“修复前后对比”。"""
    diffs: list[dict[str, Any]] = []
    keys = [
        "searchUrl",
        "exploreUrl",
        "ruleSearch",
        "ruleExplore",
        "ruleBookInfo",
        "ruleToc",
        "ruleContent",
        "bookUrlPattern",
    ]
    for key in keys:
        old_val = old.get(key)
        new_val = new.get(key)
        if json.dumps(old_val, ensure_ascii=False, sort_keys=True) != json.dumps(
            new_val, ensure_ascii=False, sort_keys=True
        ):
            diffs.append({"field": key, "before": old_val, "after": new_val})
    return diffs


def keep_original(source: dict) -> dict:
    """修复时保留用户原有的名称/分组/启用状态。"""
    return copy.deepcopy(source)
