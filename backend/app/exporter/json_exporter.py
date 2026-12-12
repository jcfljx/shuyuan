"""Legado 书源 JSON 导入 / 导出。

- 支持单个对象、对象数组、JSON 字符串；
- 导入时校验格式，清理 Cookie/Authorization 等敏感请求头；
- 导出时去掉空值、格式化、UTF-8 编码；
- 多书源合并导出为数组；
- 生成失败的书源允许导出，但必须在注释与界面上标记“未验证草稿”。
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

from app.rule_engine.builder import validate_book_source_shape
from app.security.redact import safe_export_headers

_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_GENERATED_SUFFIX_RE = re.compile(r"\s*[（(]\s*自动生成\s*[）)]\s*$")


class ExportError(ValueError):
    pass


def parse_import_payload(payload: Any) -> list[dict]:
    """把用户导入的内容解析为书源对象列表。"""
    data = payload
    if isinstance(data, str):
        text = data.strip()
        if not text:
            raise ExportError("导入内容为空")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ExportError(f"不是合法 JSON：{exc}") from exc
    if isinstance(data, dict):
        if "bookSourceUrl" in data:
            return [data]
        # 某些导出文件外层包了一层
        for key in ("data", "sources", "bookSources"):
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict)]
        raise ExportError("JSON 对象中找不到 bookSourceUrl 字段")
    if isinstance(data, list):
        items = [x for x in data if isinstance(x, dict)]
        if not items:
            raise ExportError("JSON 数组中没有书源对象")
        return items
    raise ExportError("不支持的导入格式（应为对象或数组）")


def sanitize_header(header: Any) -> str:
    """清理请求头中的敏感信息。"""
    if not header:
        return ""
    parsed: dict[str, str] = {}
    if isinstance(header, str):
        try:
            raw = json.loads(header)
            if isinstance(raw, dict):
                parsed = {str(k): str(v) for k, v in raw.items()}
        except json.JSONDecodeError:
            return ""
    elif isinstance(header, dict):
        parsed = {str(k): str(v) for k, v in header.items()}
    safe = safe_export_headers(parsed)
    return json.dumps(safe, ensure_ascii=False) if safe else ""


def sanitize_source(source: dict) -> dict:
    """导出前清洗：移除敏感请求头、空字段，确保可安全分享。"""
    out = dict(source)
    if "header" in out:
        cleaned = sanitize_header(out["header"])
        if cleaned:
            out["header"] = cleaned
        else:
            out.pop("header", None)
    for key in ("loginUi", "loginCheckJs", "loginUrl", "jsLib"):
        # 登录相关配置默认不导出，避免把用户凭据随书源分享出去
        out.pop(key, None)
    out.pop("bookSourceIcon", None)
    return {k: v for k, v in out.items() if v not in (None, "", [], {})}


def export_single(source: dict, *, pretty: bool = True) -> str:
    """导出单个书源。

    Legado 3.25 的“本地导入/导入书源”按数组反序列化，单对象会报
    ``Expected BEGIN_ARRAY but was BEGIN_OBJECT``，因此文件默认写成数组，
    即使只有一个书源。
    """
    cleaned = sanitize_source(source)
    errors = validate_book_source_shape(cleaned)
    if errors:
        raise ExportError("书源字段校验失败：" + "；".join(errors[:5]))
    return json.dumps([cleaned], ensure_ascii=False, indent=2 if pretty else None)


def export_many(sources: list[dict], *, pretty: bool = True) -> str:
    cleaned = [sanitize_source(s) for s in sources]
    if not cleaned:
        raise ExportError("没有可导出的书源")
    for index, source in enumerate(cleaned):
        errors = validate_book_source_shape(source)
        if errors:
            raise ExportError(f"第 {index + 1} 个书源校验失败：" + "；".join(errors[:4]))
    return json.dumps(cleaned, ensure_ascii=False, indent=2 if pretty else None)


def make_filename(sources: list[dict]) -> str:
    """按网站名下载，去掉生成器附加的标记；多个站点使用名称组合。"""
    names: list[str] = []
    for source in sources:
        name = _GENERATED_SUFFIX_RE.sub("", str(source.get("bookSourceName") or "")).strip()
        name = name or site_domain(source) or "书源"
        safe = _INVALID_FILENAME_RE.sub("_", name).strip(" ._")[:80].rstrip(" .") or "书源"
        if safe.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL"} | {
            f"{prefix}{index}" for prefix in ("COM", "LPT") for index in range(1, 10)
        }:
            safe = "_" + safe
        if safe not in names:
            names.append(safe)
    stem = "_".join(names[:3])[:120].rstrip(" .") or "书源"
    if len(names) > 3:
        stem += f"_等{len(names)}个网站"
    return f"{stem}.json"


def mark_unverified(source: dict, warnings: list[str] | None = None) -> dict:
    """给未验证草稿加上醒目标记（注释与分组）。"""
    out = dict(source)
    comment = str(out.get("bookSourceComment") or "")
    tag = "【未验证草稿】本文件由智能书源生成器生成，但关键规则未全部通过本地验证，导入后可能无法正常搜索/阅读。"
    out["bookSourceComment"] = (tag + "\n" + comment).strip()
    group = str(out.get("bookSourceGroup") or "").strip()
    if "未验证" not in group:
        out["bookSourceGroup"] = (group + ",未验证" if group else "未验证").strip(",")
    if warnings:
        out["bookSourceComment"] += "\n" + "\n".join(f"- {w}" for w in warnings[:8])
    return out


def site_domain(source: dict) -> str:
    try:
        return urlsplit(str(source.get("bookSourceUrl", ""))).netloc
    except ValueError:
        return ""
