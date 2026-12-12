"""Legado 书源 JSON 组装。

字段以官方 BookSource / SearchRule / BookInfoRule / TocRule / ContentRule
数据模型为准（见 docs/legado-rules.md 的调研说明），仅导出目标版本 3.25
确定支持的字段，并省略空值，避免把无关/不兼容字段写进书源。

安全：不写入 Cookie、Authorization、API Key、请求日志等敏感信息。
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from app.analyzer.detail import detail_rule_dict
from app.analyzer.site import AnalysisBundle
from app.core.config import Settings
from app.core.verification import is_source_verified, source_uses_js
from app.models.schemas import BookSourceDraft, FieldRule, TestReport

LEGADO_TARGET_VERSION = "3.25"

# 构建版本 3.25 支持的核心 BookSource 字段（详情见 docs/legado-rules.md）
BOOK_SOURCE_FIELDS_325 = {
    "bookSourceUrl",
    "bookSourceName",
    "bookSourceGroup",
    "bookSourceType",
    "bookUrlPattern",
    "customOrder",
    "enabled",
    "enabledExplore",
    "concurrentRate",
    "header",
    "loginUrl",
    "loginUi",
    "loginCheckJs",
    "bookSourceComment",
    "lastUpdateTime",
    "respondTime",
    "weight",
    "exploreUrl",
    "ruleExplore",
    "searchUrl",
    "ruleSearch",
    "ruleBookInfo",
    "ruleToc",
    "ruleContent",
}

SEARCH_RULE_FIELDS = {
    "checkKeyWord",
    "bookList",
    "name",
    "author",
    "intro",
    "kind",
    "lastChapter",
    "updateTime",
    "bookUrl",
    "coverUrl",
    "wordCount",
    "nextPageUrl",
    "hasMoreRule",
}

BOOK_INFO_RULE_FIELDS = {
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
    "downloadUrls",
}

TOC_RULE_FIELDS = {
    "preUpdateJs",
    "chapterList",
    "chapterName",
    "chapterUrl",
    "isVolume",
    "isVip",
    "isPay",
    "updateTime",
    "nextTocUrl",
}

CONTENT_RULE_FIELDS = {
    "content",
    "title",
    "nextContentUrl",
    "webJs",
    "sourceRegex",
    "replaceRegex",
    "imageStyle",
    "subContent",
}

EXPLORE_RULE_FIELDS = SEARCH_RULE_FIELDS


def _now_ms() -> int:
    return int(time.time() * 1000)


def _clean_rules(rules: dict[str, str], allowed: set[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in rules.items():
        if key not in allowed or not isinstance(value, str) or not value.strip():
            continue
        out[key] = value.strip()
    return out


def _book_url_pattern(bundle: AnalysisBundle) -> str:
    if bundle.detail_page is None:
        return ""
    url = bundle.detail_page.url.split("?")[0]
    parts = urlsplit(url)
    path = parts.path
    # 把纯数字段替换为 \d+，便于阅读 APP 识别详情页
    new_path = re.sub(r"/\d+(?=/|$)", r"/\\d+", path)
    if new_path == path:
        return ""
    return f"{parts.scheme}://{parts.netloc}{new_path}"


def _comment(bundle: AnalysisBundle, report: TestReport | None) -> str:
    lines = [
        "由「智能书源生成器」自动生成。",
        f"目标阅读版本: {LEGADO_TARGET_VERSION}（字段按官方数据模型核对，未做真实 APP 导入测试）。",
        f"生成时间: {datetime.now(timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M:%S %z')}",
        f"分析站点: {bundle.homepage_url or bundle.input_url}",
    ]
    if report is not None:
        lines.append(f"本地验证: {report.overall}（本地规则模拟，不等于 APP 内实测）")
    for limitation in bundle.limitations[:8]:
        lines.append(f"限制: {limitation}")
    lines.append("请遵守目标网站的服务条款与版权规定，仅用于公开可访问内容的个人阅读。")
    return "\n".join(lines)


def build_book_source(
    bundle: AnalysisBundle,
    settings: Settings,
    *,
    report: TestReport | None = None,
) -> BookSourceDraft:
    """把分析结果组装成可导入 Legado 的书源 JSON。"""
    warnings: list[str] = []
    if bundle.detail_page is None:
        warnings.append("没有可用的详情页样本，书源未经验证")
    if not bundle.search.supported:
        warnings.append(f"搜索不可用：{bundle.search.analysis.error or '网站可能无搜索功能'}")
    if not bundle.toc.chapter_list_rule:
        warnings.append("目录规则生成失败")
    if not bundle.content.ok:
        warnings.append("正文规则生成失败")
    if bundle.content_uses_browser:
        warnings.append('正文需要 WebView 动态加载，章节地址已附带浏览器选项；仍需在阅读 APP 实测')

    detail_rules = detail_rule_dict(bundle.detail_rules)
    # 目录与详情同页时不写 tocUrl，Legado 会回退用详情页 URL
    if bundle.toc_page is not None and bundle.detail_page is not None:
        if bundle.toc_page.url.rstrip("/") == bundle.detail_page.url.rstrip("/"):
            detail_rules.pop("tocUrl", None)
    detail_rules = _clean_rules(detail_rules, BOOK_INFO_RULE_FIELDS)
    if "name" not in detail_rules and bundle.detail_fields.name:
        warnings.append("详情页规则缺少书名规则")

    toc_rules = _clean_rules(bundle.toc_rule_dict(), TOC_RULE_FIELDS)
    content_rules = _clean_rules(bundle.content_rule_dict(), CONTENT_RULE_FIELDS)
    search_rules = _clean_rules(bundle.search_rules, SEARCH_RULE_FIELDS)
    explore_rules = _clean_rules(bundle.explore_rules, EXPLORE_RULE_FIELDS)

    uses_js_rule = any(source_uses_js(rules) for rules in (
        search_rules, explore_rules, detail_rules, toc_rules, content_rules
    ))
    if uses_js_rule:
        toc_uses_js = source_uses_js(toc_rules)
        content_uses_js = source_uses_js(content_rules)
        if toc_uses_js and not content_uses_js:
            warnings.append(
                "书源目录包含受控 JavaScript 规则（用于复杂倒序/分卷重排），"
                "本地已做等价重排验证，未在阅读 APP 内实测，已按未验证草稿处理"
            )
        elif toc_uses_js and content_uses_js:
            warnings.append(
                "书源包含受控 JavaScript 规则（目录复杂重排及正文 Base64 解码），"
                "本地已做等价模拟验证，未在阅读 APP 内实测，已按未验证草稿处理"
            )
        else:
            warnings.append(
                "书源包含受限 JavaScript 规则（用于 Base64 正文解码），"
                "本地仅做等价解码模拟，未在阅读 APP 内实测，已按未验证草稿处理"
            )

    header = {
        "User-Agent": settings.user_agent,
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if bundle.root_url:
        header["Referer"] = bundle.root_url + "/"

    book_source: dict[str, Any] = {
        "bookSourceUrl": bundle.root_url,
        "bookSourceName": f"{bundle.site_name or urlsplit(bundle.root_url).netloc}（自动生成）",
        "bookSourceGroup": "智能生成",
        "bookSourceType": 0,
        "bookUrlPattern": _book_url_pattern(bundle),
        "customOrder": 0,
        "enabled": True,
        "enabledExplore": bool(explore_rules),
        "header": json.dumps(header, ensure_ascii=False),
        "searchUrl": bundle.search_url() if search_rules else "",
        "exploreUrl": (
            json.dumps(
                [{"title": k.name, "url": k.url} for k in bundle.explore_kinds],
                ensure_ascii=False,
            )
            if explore_rules and bundle.explore_kinds
            else ""
        ),
        "ruleSearch": search_rules,
        "ruleExplore": explore_rules,
        "ruleBookInfo": detail_rules,
        "ruleToc": toc_rules,
        "ruleContent": content_rules,
        "bookSourceComment": _comment(bundle, report),
        "lastUpdateTime": _now_ms(),
        "respondTime": 180000,
        "weight": 0,
    }

    # 去掉空值，保持 JSON 干净；但 enabled 等布尔值保留
    book_source = {
        k: v
        for k, v in book_source.items()
        if v not in (None, "", [], {}) or k in ("enabled", "enabledExplore")
    }
    if not book_source.get("searchUrl"):
        book_source.pop("searchUrl", None)
        book_source.pop("ruleSearch", None)
        book_source["enabledExplore"] = bool(explore_rules)
    if not book_source.get("exploreUrl"):
        book_source.pop("exploreUrl", None)
        book_source.pop("ruleExplore", None)

    unknown = set(book_source) - BOOK_SOURCE_FIELDS_325
    if unknown:
        warnings.append(f"存在未确认兼容的字段已移除: {sorted(unknown)}")
        for key in unknown:
            book_source.pop(key, None)

    verified = False
    confidence = 0.0
    if report is not None:
        verified = is_source_verified(book_source, report)
        confidence = round(
            sum(1 for c in report.checks if c.status == "passed")
            / max(1, len([c for c in report.checks if c.status != "not_applicable"])),
            2,
        )
    return BookSourceDraft(
        book_source=book_source,
        verified=verified,
        warnings=warnings,
        confidence=confidence,
        source_type="generated",
    )


def build_multi_source_json(sources: list[dict[str, Any]], *, pretty: bool = True) -> str:
    """合并导出多个书源为 Legado 可导入的 JSON 数组。"""
    return json.dumps(sources, ensure_ascii=False, indent=2 if pretty else None)


def validate_book_source_shape(source: dict[str, Any]) -> list[str]:
    """校验书源字段是否合法（用于导出前最终检查）。"""
    errors: list[str] = []
    if not isinstance(source, dict):
        return ["书源必须是 JSON 对象"]
    url = source.get("bookSourceUrl")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        errors.append("bookSourceUrl 必须是 http/https 地址")
    name = source.get("bookSourceName")
    if not isinstance(name, str) or not name.strip():
        errors.append("bookSourceName 不能为空")
    if not isinstance(source.get("bookSourceType", 0), int):
        errors.append("bookSourceType 必须是整数")
    for key, allowed in (
        ("ruleSearch", SEARCH_RULE_FIELDS),
        ("ruleExplore", EXPLORE_RULE_FIELDS),
        ("ruleBookInfo", BOOK_INFO_RULE_FIELDS),
        ("ruleToc", TOC_RULE_FIELDS),
        ("ruleContent", CONTENT_RULE_FIELDS),
    ):
        value = source.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                errors.append(f"{key} 是字符串但不是合法 JSON")
                continue
        if not isinstance(value, dict):
            errors.append(f"{key} 必须是对象")
            continue
        unknown = set(value) - allowed
        if unknown:
            errors.append(f"{key} 包含未知字段: {sorted(unknown)}")
        for rule_key, rule_value in value.items():
            if rule_value is not None and not isinstance(rule_value, str):
                errors.append(f"{key}.{rule_key} 必须是字符串")
    header = source.get("header")
    if header:
        if isinstance(header, str):
            try:
                parsed = json.loads(header)
                if not isinstance(parsed, dict):
                    errors.append("header 必须是 JSON 对象字符串")
            except json.JSONDecodeError:
                errors.append("header 不是合法 JSON")
    if not source.get("ruleBookInfo") or not source.get("ruleToc") or not source.get("ruleContent"):
        errors.append("缺少详情/目录/正文规则之一，书源无法阅读")
    return errors


def summarize_fields(source: dict[str, Any]) -> str:
    """生成字段摘要，便于日志与前端展示。"""
    parts = []
    for key in ("ruleSearch", "ruleBookInfo", "ruleToc", "ruleContent"):
        value = source.get(key)
        if isinstance(value, dict):
            parts.append(f"{key}({len(value)})")
    return " ".join(parts) or "（空）"
