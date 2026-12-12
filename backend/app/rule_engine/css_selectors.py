"""CSS 选择器生成与评分。

原则：
1. 优先 id、语义化 class；
2. 避免绝对路径 XPath / 深层 nth-child；
3. 避免把随机 hash class 写进规则；
4. 选择器必须在真实页面上唯一/数量合理（由调用方验证）；
5. 同一规则在不同页面都要稳定（跨页面验证见 rule_engine/scoring.py）。
"""

from __future__ import annotations

import re
from typing import Iterable

from bs4 import Tag

_RANDOM_CLASS_RE = re.compile(r"^(?:[a-z]{1,4}[-_])?[a-f0-9]{6,}$", re.I)
_HASHY_RE = re.compile(r"[a-f0-9]{8,}", re.I)
_LAYOUT_CLASSES = {
    "clearfix",
    "row",
    "col",
    "container",
    "wrapper",
    "active",
    "current",
    "on",
    "hide",
    "show",
    "flex",
    "inline-flex",
    "block",
    "inline-block",
    "relative",
    "absolute",
    "fixed",
    "sticky",
    "truncate",
    "border",
    "rounded",
    "shadow",
    "grow",
    "shrink",
    "transition",
    "hidden",
    "sr-only",
}
# Tailwind / UnoCSS 原子类识别（带变体冒号/任意值方括号/透明度斜杠，或明确样式原子前缀+值）
_UTILITY_SYNTAX_RE = re.compile(r"[:/\[\]]")
_UTILITY_NUMERIC_PREFIX_RE = re.compile(
    r"^-?(?:p|px|py|pt|pb|pl|pr|m|mx|my|mt|mb|ml|mr|w|h|min-w|max-w|min-h|max-h|"
    r"gap|gap-x|gap-y|space-x|space-y|grid-cols|grid-rows|col-span|row-span|"
    r"line-clamp|opacity|z|top|right|bottom|left|inset|border|rounded|ring|shadow|"
    r"shrink|grow|basis|order|duration|delay|scale|rotate|translate-x|translate-y|"
    r"flex|leading|tracking)-(?:\d+(?:\.\d+)?|px|auto|full|screen|min|max|fit|none|xs|sm|md|lg|xl|2xl|3xl)$",
    re.I,
)
_UTILITY_COLOR_OR_ENUM_RE = re.compile(
    r"^(?:(?:bg|text|border|ring|divide|fill|stroke|from|via|to)-(?:white|black|transparent|current|"
    r"(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)(?:-\d{2,3})?)|"
    r"text-(?:xs|sm|base|lg|xl|2xl|3xl|4xl|left|center|right|justify|ellipsis|clip|wrap|nowrap)|"
    r"font-(?:thin|extralight|light|normal|medium|semibold|bold|extrabold|black|sans|serif|mono)|"
    r"(?:items|justify|self|content|place)-(?:start|end|center|between|around|evenly|stretch|baseline)|"
    r"flex-(?:row|row-reverse|col|col-reverse|wrap|nowrap|1|auto|initial|none)|"
    r"overflow(?:-[xy])?-(?:auto|hidden|clip|visible|scroll)|"
    r"object-(?:contain|cover|fill|none|scale-down|center|top|bottom|left|right)|"
    r"cursor-(?:auto|default|pointer|wait|text|move|not-allowed)|"
    r"rounded(?:-[trblxy]{1,2})?-(?:none|sm|md|lg|xl|2xl|3xl|full)|"
    r"border(?:-[trblxy])?-(?:\d+|solid|dashed|dotted|none)|"
    r"transition-(?:none|all|colors|opacity|shadow|transform))$",
    re.I,
)


_UTILITY_SINGLETONS = {
    "flex",
    "inline-flex",
    "block",
    "inline-block",
    "relative",
    "absolute",
    "fixed",
    "sticky",
    "truncate",
    "border",
    "rounded",
    "shadow",
    "grow",
    "shrink",
    "transition",
    "hidden",
    "sr-only",
}


def is_utility_class(name: str) -> bool:
    """判断类名是否为 Tailwind / UnoCSS 等原子化样式类（跨项易变、无语义）。"""
    name = (name or "").strip()
    if not name:
        return False
    if name.lower() in _UTILITY_SINGLETONS:
        return True
    if _UTILITY_SYNTAX_RE.search(name):
        return True
    if _UTILITY_NUMERIC_PREFIX_RE.match(name):
        return True
    if _UTILITY_COLOR_OR_ENUM_RE.match(name):
        return True
    return False


def css_escape(value: str) -> str:
    """转义 CSS 标识符中的特殊字符。"""
    return re.sub(r"([^\w\-])", r"\\\1", value, flags=re.UNICODE)


def is_stable_class(name: str) -> bool:
    name = (name or "").strip()
    if not name or len(name) > 40:
        return False
    if name.lower() in _LAYOUT_CLASSES:
        return False
    if is_utility_class(name):
        return False
    if _RANDOM_CLASS_RE.match(name):
        return False
    if _HASHY_RE.search(name) and any(ch.isdigit() for ch in name):
        return False
    return True


def class_selector(tag: Tag) -> str:
    """用标签名 + 稳定 class 组成选择器（最多 2 个 class）。"""
    classes = [c for c in (tag.get("class") or []) if is_stable_class(c)]
    base = tag.name
    if classes:
        base += "".join("." + css_escape(c) for c in classes[:2])
    return base


def _matches(soup: Tag, selector: str) -> list[Tag]:
    try:
        return soup.select(selector)
    except Exception:  # noqa: BLE001
        return []


def unique_selector(soup: Tag, element: Tag, *, max_depth: int = 6) -> str:
    """为 element 生成在 soup 范围内唯一、尽量简洁的 CSS 选择器。"""
    el_id = element.get("id")
    if el_id and len(el_id) <= 60 and is_stable_class(el_id):
        selector = "#" + css_escape(el_id)
        if len(_matches(soup, selector)) == 1:
            return selector

    parts: list[str] = []
    current: Tag | None = element
    depth = 0
    while current is not None and current.name not in ("html", "body") and depth < max_depth:
        part = class_selector(current)
        # 如果同级同签名的兄弟过多，追加 nth-of-type 保证定位
        siblings = [s for s in current.parent.find_all(current.name, recursive=False)] if current.parent else []
        if len(siblings) > 1:
            same = [s for s in siblings if _signature(s) == _signature(current)]
            if len(same) > 1:
                try:
                    part += f":nth-of-type({siblings.index(current) + 1})"
                except ValueError:
                    pass
        parts.insert(0, part)
        selector = " > ".join(parts)
        if len(_matches(soup, selector)) == 1:
            return _prefer_semantic_prefix(soup, selector, element)
        current = current.parent if isinstance(current.parent, Tag) else None
        depth += 1

    # 兜底：从 element 到 body 的完整路径
    path: list[str] = []
    cur: Tag | None = element
    while cur is not None and cur.name not in ("html", "[document]"):
        part = cur.name
        if cur.get("id"):
            part = "#" + css_escape(str(cur.get("id")))
            path.insert(0, part)
            break
        if cur.parent:
            same = [s for s in cur.parent.find_all(cur.name, recursive=False)]
            if len(same) > 1:
                part += f":nth-of-type({same.index(cur) + 1})"
        path.insert(0, part)
        cur = cur.parent if isinstance(cur.parent, Tag) else None
    return " > ".join(path)


def _stable_selector(tag: Tag) -> str:
    if tag.get("id") and is_stable_class(str(tag.get("id"))):
        return "#" + css_escape(str(tag.get("id")))
    return class_selector(tag)


def _prefer_semantic_prefix(soup: Tag, selector: str, element: Tag) -> str:
    """像 ``img`` / ``p:nth-of-type(1) > a`` 这种过泛的选择器，优先加上语义化父容器。"""
    first = selector.split(" ")[0]
    if not re.match(r"^[a-z][a-z0-9]*(\:[\w-]+\([^)]*\))?$", first):
        return selector
    parent = element.parent if isinstance(element.parent, Tag) else None
    depth = 0
    while parent is not None and parent.name not in ("html", "body") and depth < 3:
        parent_sel = _stable_selector(parent)
        if parent_sel != parent.name:
            candidate = f"{parent_sel} {selector}"
            if len(_matches(soup, candidate)) == 1:
                return candidate
        parent = parent.parent if isinstance(parent.parent, Tag) else None
        depth += 1
    return selector


def relative_selector(container: Tag, target: Tag, *, max_up: int = 6) -> str:
    """生成从 container 出发、定位 target 的相对 CSS 选择器。"""
    if container is target:
        return ""
    path: list[str] = []
    cur: Tag | None = target
    while cur is not None and cur is not container:
        part = class_selector(cur)
        parent = cur.parent if isinstance(cur.parent, Tag) else None
        if parent is not None and parent is not container:
            same = [
                s
                for s in parent.find_all(cur.name, recursive=False)
                if _signature(s) == _signature(cur)
            ]
            if len(same) > 1:
                try:
                    part += f":nth-of-type({same.index(cur) + 1})"
                except ValueError:
                    pass
        path.insert(0, part)
        cur = parent
        if len(path) > max_up:
            break
    selector = " ".join(path)
    # 校验：相对选择器在容器内能够命中 target
    try:
        matched = container.select(selector)
    except Exception:  # noqa: BLE001
        return ""
    if target not in matched:
        # 退回直接子代路径
        direct: list[str] = []
        cur = target
        while cur is not None and cur is not container:
            direct.insert(0, class_selector(cur))
            cur = cur.parent if isinstance(cur.parent, Tag) else None
            if len(direct) > max_up:
                break
        selector = " > ".join(direct)
        try:
            if target not in container.select(selector):
                return ""
        except Exception:  # noqa: BLE001
            return ""
    return selector


def _signature(tag: Tag) -> tuple:
    return (tag.name, tuple(sorted(tag.get("class") or [])), tag.get("id"))


def selector_complexity(selector: str) -> int:
    """选择器复杂度（越小越稳定）。"""
    if not selector:
        return 99
    score = selector.count(" ") + selector.count(">") * 2
    if ":nth-of-type" in selector or ":nth-child" in selector:
        score += 3
    if selector.startswith("#"):
        score -= 1
    if len(selector) > 60:
        score += 2
    return max(0, score)


def container_selector(soup: Tag, container: Tag) -> str:
    """列表容器选择器：优先 id/class，回退到唯一路径。"""
    return unique_selector(soup, container)


def common_selector(candidates: Iterable[str]) -> str:
    """给多个页面上的同一字段选择器投票，返回出现次数最多者。"""
    counts: dict[str, int] = {}
    for item in candidates:
        counts[item] = counts.get(item, 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: (kv[1], -selector_complexity(kv[0])))[0]
