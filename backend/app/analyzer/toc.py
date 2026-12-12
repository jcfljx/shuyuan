"""章节目录识别、卷名提取、复杂倒序重排与全量目录分页合并。

处理真实小说站的典型目录形态：
- “最新章节”前置倒序区与完整目录混在同一容器内；
- 重复链接 / 导航广告混入；
- 相对链接；
- 分卷目录（`<dl>` 内 `<dt>`+`<dd>`、同列表内卷名项、多卷嵌套区块），生成 `isVolume` 规则；
- 简单倒序（`-` 前缀）与复杂倒序重排（前置最新章节 CSS 剥离、卷内/卷间/全卷倒序、页内倒序、章节号乱序）；
- 目录分页识别与全量分页抓取合并、跨页去重与跨页顺序修正。

输出可直接转成 Legado TocRule 的 chapterList / chapterName / chapterUrl / isVolume / nextTocUrl。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from bs4 import Tag

from app.analyzer.page import Page, clean_text, is_chapter_title
from app.crawler.url_options import split_url_options, url_key
from app.rule_engine.css_selectors import (
    css_escape,
    is_stable_class,
    unique_selector,
)
from app.rule_engine.legado_parse import (
    RuleExecutor,
    build_toc_reorder_js,
    detect_mode,
    json_path_values,
    split_toc_reorder_js,
)
from app.security.url_guard import origin_of

_NAV_TEXTS = {
    "上一章",
    "下一章",
    "上一页",
    "下一页",
    "下页",
    "下一頁",
    "目录",
    "返回目录",
    "加入书签",
    "首页",
    "书架",
    "登录",
    "注册",
}
_SEMANTIC_RE = re.compile(r"(chapter|toc|catalog|list|dir|volume|section)", re.I)

_LATEST_HEADER_RE = re.compile(r"(?:最新章节|最近更新|最新更新|最新连载)", re.I)
_VOLUME_EXCLUDE_RE = re.compile(
    r"(?:最新章节|最近更新|最新更新|热门推荐|猜你喜欢|相关推荐|上一页|下一页|上一章|下一章|返回目录|广告|公告|声明|登录|注册)",
    re.I,
)
_VOLUME_TITLE_RE = re.compile(
    r"(?:"
    r"第\s*(?:[0-9]+|[一二三四五六七八九十百千零两]+)\s*[卷部篇辑集季]"
    r"|^卷\s*(?:[0-9]+|[一二三四五六七八九十百千零两]+)"
    r"|^(?:正文卷?|作品相关|序卷|前传|外篇|番外卷?|免费卷|VIP卷|公众卷|正文分卷|"
    r"上部|中部|下部|上卷|中卷|下卷|终卷|第一部分|第二部分|第三部分|"
    r"Volume\s*\d+|Vol\.?\s*\d+|Part\s*\d+|Book\s*\d+)"
    r")",
    re.I,
)
_VOLUME_TEXT_FILTER_REGEX = (
    r"^(?!.*(?:第\s*[0-9一二三四五六七八九十百千零两]+\s*[卷部篇辑集季]|"
    r"卷\s*[0-9一二三四五六七八九十百千零两]+|"
    r"正文卷?|作品相关|序卷|前传|外篇|番外卷?|VIP卷|免费卷|公众卷|"
    r"上部|中部|下部|上卷|中卷|下卷|终卷|Volume\s*\d+|Vol\.?\s*\d+|Part\s*\d+)).*$"
)
_VOLUME_CLASS_RE = re.compile(r"(?:^|[-_])(vol|volume|part|group|section[-_]?title|vtitle)(?:$|[-_])", re.I)
_NEXT_TOC_TEXTS = ("下一页", "下页", "下一頁", "next", "next page")


@dataclass
class ChapterLink:
    title: str
    url: str
    element: Tag
    is_volume: bool = False


@dataclass
class TocResult:
    ok: bool = False
    url: str = ""
    container: Tag | None = None
    container_selector: str = ""
    item_selector: str = ""
    chapter_list_rule: str = ""
    chapter_name_rule: str = ""
    chapter_url_rule: str = ""
    is_volume_rule: str = ""
    next_toc_url: str = ""
    next_toc_rule: str = ""
    chapters: list[ChapterLink] = field(default_factory=list)
    paginated: bool = False
    merged_pages: int = 1
    pagination_urls: list[str] = field(default_factory=list)
    pagination_complete: bool = True
    reversed_order: bool = False
    order_mode: str = "normal"
    volume_count: int = 0
    duplicate_urls: int = 0
    notes: list[str] = field(default_factory=list)
    _chapters_already_ordered: bool = False

    @property
    def chapter_count(self) -> int:
        return sum(1 for c in self.chapters if not c.is_volume)

    @property
    def real_chapters(self) -> list[ChapterLink]:
        return [c for c in self.chapters if not c.is_volume]

    def ordered_real_chapters(self) -> list[ChapterLink]:
        items = self.real_chapters
        if self.reversed_order and not self._chapters_already_ordered:
            return list(reversed(items))
        return items


def _signature(tag: Tag) -> tuple:
    return (tag.name, tuple(sorted(tag.get("class") or [])), tag.get("id"))


def _is_truthy_flag(values: list[str]) -> bool:
    if not values:
        return False
    val = values[0].strip().lower()
    return bool(val) and val not in ("false", "0", "null", "none")


def _looks_like_volume(title: str) -> bool:
    title = clean_text(title)
    if not title or len(title) > 60:
        return False
    if _VOLUME_EXCLUDE_RE.search(title):
        return False
    if _VOLUME_TITLE_RE.search(title):
        return True
    return False


def _looks_like_chapter(url: str, title: str) -> bool:
    try:
        url, _ = split_url_options(url)
    except ValueError:
        return False
    if not title or len(title) > 80:
        return False
    if title in _NAV_TEXTS:
        return False
    if is_chapter_title(title):
        return True
    parts = urlsplit(url)
    path = (
        urlsplit(parts.fragment.lstrip("!")).path.lower()
        if parts.fragment.startswith(("/", "!/"))
        else parts.path.lower()
    )
    numeric_file = bool(re.search(r"/\d+/\d+(?:_\d+)?\.html?$", path))
    if len(title) < 2:
        return numeric_file
    if re.search(r"(chapter|read|content|/c/|/\d+_\d+\.html)", path):
        return True
    # 同一书籍目录下的数字文件也包括感言、说明等无章节编号的条目。
    if numeric_file:
        return True
    # 纯数字标题（如 “1”）也可能是章节，但优先级低
    return bool(re.fullmatch(r"\d{1,5}[、.．]?\s*\S{0,20}", title))


def _read_single_page_items(
    page: Page,
    rules: dict[str, str],
    *,
    strip_leading_reverse: bool = False,
) -> tuple[list[ChapterLink], dict[str, int]]:
    """在单页上执行 ruleToc（保留原始去重前信息供单页或多页合并使用）。"""
    list_rule = (rules.get("chapterList") or "").strip()
    is_vol_rule = (rules.get("isVolume") or "").strip()
    name_rule = rules.get("chapterName", "")
    url_rule = rules.get("chapterUrl", "")

    clean_list = list_rule[1:].lstrip() if list_rule.startswith("-") else list_rule
    if clean_list and detect_mode(clean_list) == "json":
        reverse = list_rule.startswith("-") and not strip_leading_reverse
        try:
            data = json.loads(page.html or "")
        except json.JSONDecodeError:
            data = None
        raw_items = [x for x in json_path_values(data, clean_list) if isinstance(x, dict)] if data is not None else []
        if reverse:
            raw_items = list(reversed(raw_items))
        entries: list[ChapterLink] = []
        stats = {
            "matched_count": len(raw_items),
            "duplicate_count": 0,
            "invalid_count": 0,
            "volume_count": 0,
            "chapter_count": 0,
        }
        for item in raw_items:
            item_json = json.dumps(item, ensure_ascii=False)
            item_exec = RuleExecutor(item_json, page.url)
            name = clean_text(item_exec.execute(name_rule).first) if name_rule else ""
            raw_url = item_exec.execute(url_rule).first if url_rule else ""
            url = page.absolute(raw_url) if raw_url else ""
            vol_vals = item_exec.execute(is_vol_rule).values if is_vol_rule else []
            if _is_truthy_flag(vol_vals):
                if not name or len(name) > 80:
                    stats["invalid_count"] += 1
                    continue
                entries.append(ChapterLink(title=name, url="", element=None, is_volume=True))
                continue
            if not url.startswith(("http://", "https://")) or not _looks_like_chapter(url, name):
                stats["invalid_count"] += 1
                continue
            entries.append(ChapterLink(title=name, url=url, element=None, is_volume=False))
        return entries, stats

    executor = RuleExecutor(page.html, page.url)
    if strip_leading_reverse and list_rule.startswith("-"):
        list_rule = list_rule[1:].lstrip()
    items = executor.select_elements(list_rule)

    entries: list[ChapterLink] = []
    stats = {
        "matched_count": len(items),
        "duplicate_count": 0,
        "invalid_count": 0,
        "volume_count": 0,
        "chapter_count": 0,
    }
    for item in items:
        try:
            names = executor.execute_on_element(item, name_rule) if name_rule else []
            urls = executor.execute_on_element(item, url_rule) if url_rule else []
            vol_vals = executor.execute_on_element(item, is_vol_rule) if is_vol_rule else []
        except Exception:  # 无法执行的字段规则也计为无效，不能中断整份报告。
            stats["invalid_count"] += 1
            continue
        name = clean_text(names[0]) if names else ""
        url = page.absolute(urls[0]) if urls else ""
        is_vol = _is_truthy_flag(vol_vals)
        if is_vol:
            if not name or len(name) > 80:
                stats["invalid_count"] += 1
                continue
            entries.append(ChapterLink(title=name, url="", element=item, is_volume=True))
            continue
        if not url.startswith(("http://", "https://")) or not _looks_like_chapter(url, name):
            stats["invalid_count"] += 1
            continue
        entries.append(ChapterLink(title=name, url=url, element=item, is_volume=False))
    return entries, stats


def _dedupe_entries(entries: list[ChapterLink]) -> tuple[list[ChapterLink], int]:
    """对目录条目去重（章节按 url_key 去重，连续同名卷名去重）。"""
    out: list[ChapterLink] = []
    seen_urls: set[str] = set()
    seen_volumes: set[str] = set()
    dup_count = 0
    for entry in entries:
        if entry.is_volume:
            vkey = entry.title.strip()
            if vkey in seen_volumes and out and out[-1].is_volume and out[-1].title.strip() == vkey:
                dup_count += 1
                continue
            seen_volumes.add(vkey)
            out.append(entry)
            continue
        key = url_key(entry.url)
        if key in seen_urls:
            dup_count += 1
            continue
        seen_urls.add(key)
        out.append(entry)
    return out, dup_count


def read_toc_chapters(page: Page, rules: dict) -> tuple[list[ChapterLink], dict[str, int]]:
    """对单个目录页执行 ruleToc，支持 isVolume 卷名与普通章节。"""
    raw, stats = _read_single_page_items(page, rules)
    chapters, dup_count = _dedupe_entries(raw)
    stats["duplicate_count"] = dup_count
    stats["volume_count"] = sum(1 for c in chapters if c.is_volume)
    stats["chapter_count"] = sum(1 for c in chapters if not c.is_volume)
    return chapters, stats


def read_toc_pages(pages: list[Page], rules: dict) -> tuple[list[ChapterLink], dict[str, int]]:
    """按 Legado 语义在多页目录上统一执行 ruleToc 并合并去重。

    关键语义：
    - 若 chapterList 以 `-` 开头，Legado 在合并全部目录页后再整体反序；
    - 若 chapterList 含单页受控重排（如 page_local_reversed），每页独立重排后再按页序拼接。
    """
    valid_pages = [p for p in pages if p is not None]
    if not valid_pages:
        return [], {
            "matched_count": 0,
            "duplicate_count": 0,
            "invalid_count": 0,
            "volume_count": 0,
            "chapter_count": 0,
            "pages_merged": 0,
        }
    if len(valid_pages) == 1:
        chapters, stats = read_toc_chapters(valid_pages[0], rules)
        stats["pages_merged"] = 1
        return chapters, stats

    list_rule = (rules.get("chapterList") or "").strip()
    global_reverse = list_rule.startswith("-")
    all_entries: list[ChapterLink] = []
    total_matched = 0
    total_invalid = 0
    for page in valid_pages:
        entries, stats = _read_single_page_items(page, rules, strip_leading_reverse=global_reverse)
        total_matched += stats["matched_count"]
        total_invalid += stats["invalid_count"]
        all_entries.extend(entries)
    if global_reverse:
        all_entries.reverse()
    chapters, dup_count = _dedupe_entries(all_entries)
    return chapters, {
        "matched_count": total_matched,
        "duplicate_count": dup_count,
        "invalid_count": total_invalid,
        "volume_count": sum(1 for c in chapters if c.is_volume),
        "chapter_count": sum(1 for c in chapters if not c.is_volume),
        "pages_merged": len(valid_pages),
    }


def _candidate_groups(page: Page) -> dict[int, tuple[Tag, list[Tag]]]:
    """把章节链接按“列表容器”分组。"""
    groups: dict[int, tuple[Tag, list[Tag]]] = {}
    for a in page.soup.find_all("a", href=True):
        if not isinstance(a, Tag):
            continue
        url = page.absolute(str(a.get("href", "")))
        title = clean_text(a.get_text())
        if not url or not _looks_like_chapter(url, title):
            continue
        current: Tag = a
        for _ in range(4):
            parent = current.parent
            if not isinstance(parent, Tag):
                break
            siblings = [s for s in parent.find_all(current.name, recursive=False)]
            same = [s for s in siblings if _signature(s) == _signature(current)]
            if 3 <= len(same) <= 5000:
                key = id(parent)
                if key not in groups:
                    groups[key] = (parent, [])
                groups[key][1].append(a)
                break
            current = parent
    return groups


def _score_group(page: Page, container: Tag, anchors: list[Tag]) -> float:
    unique_urls = {
        page.absolute(str(a.get("href", ""))) for a in anchors if a.get("href")
    }
    classes = " ".join(container.get("class") or []) + " " + str(container.get("id") or "")
    chapter_hits = sum(1 for a in anchors if is_chapter_title(clean_text(a.get_text())))
    score = len(unique_urls) * 4 + chapter_hits * 6
    if _SEMANTIC_RE.search(classes):
        score += 80
    if "latest" in classes.lower() or "new" in classes.lower():
        score -= 40
    if len(unique_urls) < 3:
        score -= 100
    if container.find("nav") is not None:
        score -= 30
    if len(unique_urls) > 5000:
        score -= 500
    return score


def _chinese_to_int(text: str) -> int:
    digits = {
        "零": 0,
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
    }
    units = {"十": 10, "百": 100, "千": 1000}
    if text and all(char in digits for char in text):
        return int("".join(str(digits[char]) for char in text))
    total = 0
    current = 0
    for ch in text:
        if ch in digits:
            current = digits[ch]
        elif ch in units:
            total += (current or 1) * units[ch]
            current = 0
    return total + current


def _extract_chapter_number(title: str) -> int | None:
    """提取章节标题中的序数（支持中文数字、阿拉伯数字、英文 Chapter、前置纯数字）。"""
    title = clean_text(title)
    m = re.search(r"第\s*([0-9]+|[一二三四五六七八九十百千零两]+)\s*[章节回话集]", title)
    if m:
        raw = m.group(1)
        return int(raw) if raw.isdigit() else _chinese_to_int(raw)
    m = re.search(r"(?:chapter|ch\.?|ep\.?|section)\s*(\d+)", title, re.I)
    if m:
        return int(m.group(1))
    m = re.match(r"^(\d{1,5})(?:[.、．\s]|$)", title)
    if m:
        return int(m.group(1))
    return None


def _extract_volume_number(title: str) -> int | None:
    title = clean_text(title)
    m = re.search(r"第\s*([0-9]+|[一二三四五六七八九十百千零两]+)\s*[卷部篇辑集季]", title)
    if m:
        raw = m.group(1)
        return int(raw) if raw.isdigit() else _chinese_to_int(raw)
    m = re.search(r"^卷\s*([0-9]+|[一二三四五六七八九十百千零两]+)", title)
    if m:
        raw = m.group(1)
        return int(raw) if raw.isdigit() else _chinese_to_int(raw)
    m = re.search(r"(?:volume|vol\.?|part|book)\s*(\d+)", title, re.I)
    if m:
        return int(m.group(1))
    return None


def _extract_url_chapter_id(url: str) -> int | None:
    try:
        raw_url, _ = split_url_options(url)
    except ValueError:
        raw_url = url
    parts = urlsplit(raw_url)
    path = (
        urlsplit(parts.fragment.lstrip("!")).path
        if parts.fragment.startswith(("/", "!/"))
        else parts.path
    )
    m = re.search(r"/(\d+)(?:\.html?)?/?$", path)
    if m:
        return int(m.group(1))
    return None


def _parse_chapter_numbers(chapters: list[ChapterLink]) -> list[int]:
    numbers: list[int] = []
    for ch in chapters[:200]:
        if ch.is_volume:
            continue
        num = _extract_chapter_number(ch.title)
        if num is not None:
            numbers.append(num)
    return numbers


def _order_ratios(numbers: list[int]) -> tuple[float, float]:
    """返回相邻非相等序数对中的 (递增占比, 递减占比)。"""
    pairs = [(a, b) for a, b in zip(numbers, numbers[1:]) if a != b]
    if not pairs:
        return 0.0, 0.0
    asc = sum(1 for a, b in pairs if a < b)
    desc = sum(1 for a, b in pairs if a > b)
    return asc / len(pairs), desc / len(pairs)


def _chapter_order_sequence(chapters: list[ChapterLink]) -> tuple[list[int], str]:
    """提取用于判断正/倒序的序数序列，优先标题编号，其次 URL 尾部数字 ID。"""
    real = [c for c in chapters if not c.is_volume][:200]
    if not real:
        return [], "none"
    title_nums = [n for c in real if (n := _extract_chapter_number(c.title)) is not None]
    if len(title_nums) >= 3 and len(title_nums) / len(real) >= 0.45:
        return title_nums, "title"
    url_nums = [n for c in real if (n := _extract_url_chapter_id(c.url)) is not None]
    if len(url_nums) >= 4 and len(url_nums) / len(real) >= 0.8:
        return url_nums, "url"
    return title_nums, "title"


def _simple_tag_selector(tag: Tag) -> str:
    classes = [c for c in (tag.get("class") or []) if is_stable_class(c)]
    return tag.name + ("." + css_escape(classes[0]) if classes else "")


def _is_volume_element(el: Tag) -> bool:
    """判断单个元素是否为无章节链接的卷名项。"""
    if el.name == "a" and el.get("href"):
        return False
    # 卷名项通常不含指向章节的链接
    for a in el.find_all("a", href=True):
        href = str(a.get("href", "")).strip()
        if href and not href.startswith(("#", "javascript:")):
            return False
    text = clean_text(el.get_text())
    if _looks_like_volume(text):
        return True
    classes = " ".join(el.get("class") or [])
    if _VOLUME_CLASS_RE.search(classes) and text and len(text) <= 50 and not _VOLUME_EXCLUDE_RE.search(text):
        return True
    return False


def _build_is_volume_rule_for_items(
    vol_items: list[Tag], chapter_items: list[Tag]
) -> tuple[str, str]:
    """为同列表内的卷名项构造 (isVolume规则, JS用卷名选择器)。"""
    chapter_tags = {el.name for el in chapter_items}
    vol_tags = {el.name for el in vol_items}
    if len(vol_tags) == 1 and next(iter(vol_tags)) not in chapter_tags:
        tag_name = next(iter(vol_tags))
        return f"{tag_name}@text", tag_name

    chapter_classes = {cls for el in chapter_items for cls in (el.get("class") or [])}
    vol_class_sets = [
        {cls for cls in (el.get("class") or []) if is_stable_class(cls) and cls not in chapter_classes}
        for el in vol_items
    ]
    common_classes = sorted(set.intersection(*vol_class_sets)) if vol_class_sets else []
    if common_classes:
        sel = f".{css_escape(common_classes[0])}"
        return f"{sel}@text", sel
    # 多个不同稳定 class（均不出现在章节项中）
    if vol_class_sets and all(vol_class_sets):
        uniq = sorted({next(iter(sorted(s))) for s in vol_class_sets})[:4]
        sel = ", ".join(f".{css_escape(c)}" for c in uniq)
        return f"{sel}@text", sel

    # 卷名项独有的子标签（如 h2/h3/h4/strong）
    chapter_subtags = {
        sub.name for el in chapter_items for sub in el.find_all(["h2", "h3", "h4", "h5", "strong", "b"])
    }
    for candidate_tag in ("h2", "h3", "h4", "h5", "strong", "b"):
        if candidate_tag not in chapter_subtags and all(el.find(candidate_tag) is not None for el in vol_items):
            return f"{candidate_tag}@text", candidate_tag

    # 回退：通过标准 Legado 正则替换把非卷名置空、仅保留卷名文本
    return f"text##{_VOLUME_TEXT_FILTER_REGEX}##", ""


def _find_volume_heading_for_block(block: Tag, list_container: Tag) -> Tag | None:
    """在多卷区块中查找与章节列表容器配对的卷标题元素。"""
    # 1. list_container 之前的最近兄弟元素
    for prev in list_container.find_previous_siblings():
        if not isinstance(prev, Tag):
            continue
        if prev.name in ("h2", "h3", "h4", "h5", "dt", "div", "p", "header"):
            if _is_volume_element(prev):
                return prev
            # 标题可能包在 header/div 内部的 h2/h3/span 中
            for inner in prev.find_all(["h2", "h3", "h4", "h5", "span"], limit=3):
                if isinstance(inner, Tag) and _is_volume_element(inner):
                    return inner
        break
    # 2. block 自身的直接子标题
    for child in block.find_all(["h2", "h3", "h4", "h5", "dt"], recursive=False):
        if isinstance(child, Tag) and child is not list_container and _is_volume_element(child):
            return child
    return None


def _multi_volume_candidates(
    page: Page, groups: dict[int, tuple[Tag, list[Tag]]]
) -> list[TocResult]:
    """发现跨多卷区块的目录结构（如 #catalog 下多个 div.volume > (h3 + ul > li)）。"""
    results: list[TocResult] = []
    by_ancestor: dict[int, tuple[Tag, list[tuple[Tag, Tag, list[Tag]]]]] = {}

    for container, anchors in groups.values():
        if len(anchors) < 2:
            continue
        # 向上找 1~2 层共同祖先（block -> root）
        parent = container.parent
        if not isinstance(parent, Tag) or parent.name in ("body", "html", "[document]"):
            continue
        # 情况 1：container 的父级就是卷区块（div.volume），祖父是总容器（#catalog）
        grand = parent.parent
        if isinstance(grand, Tag) and grand.name not in ("body", "html", "[document]"):
            key = id(grand)
            by_ancestor.setdefault(key, (grand, []))[1].append((parent, container, anchors))
        # 情况 2：多个 ul/dl 直接挂在同一个父容器（#catalog）下
        key_p = id(parent)
        by_ancestor.setdefault(key_p, (parent, []))[1].append((container, container, anchors))

    seen_rules: set[str] = set()
    for root, entries in by_ancestor.values():
        # 去重同一 container
        uniq_entries: list[tuple[Tag, Tag, list[Tag]]] = []
        seen_c: set[int] = set()
        for blk, cont, ancs in entries:
            if id(cont) not in seen_c:
                seen_c.add(id(cont))
                uniq_entries.append((blk, cont, ancs))
        if len(uniq_entries) < 2:
            continue
        # 确认各分卷列表结构同构（相同容器标签与列表项标签）
        container_tags = {cont.name for _, cont, _ in uniq_entries}
        if len(container_tags) != 1:
            continue

        # 确定列表项模板
        first_cont, first_ancs = uniq_entries[0][1], uniq_entries[0][2]
        template = first_ancs[0]
        cur = first_ancs[0]
        for _ in range(3):
            p = cur.parent
            if not isinstance(p, Tag):
                break
            if p is first_cont:
                template = cur
                break
            cur = p
        cont_sel = _simple_tag_selector(first_cont)
        item_sel = _simple_tag_selector(template)
        root_sel = unique_selector(page.soup, root)
        if not root_sel:
            continue

        is_anchor = template.name == "a"
        chapter_part = f"{root_sel} {cont_sel} > {item_sel}"
        vol_headings: list[Tag] = []
        for blk, cont, _ in uniq_entries:
            vh = _find_volume_heading_for_block(blk, cont)
            if vh is not None:
                vol_headings.append(vh)

        res = TocResult(url=page.url, container=root, container_selector=root_sel, item_selector=item_sel)
        if len(vol_headings) >= 2:
            vol_sels = {_simple_tag_selector(vh) for vh in vol_headings}
            vol_sel = next(iter(vol_sels)) if len(vol_sels) == 1 else vol_headings[0].name
            res.chapter_list_rule = f"{root_sel} {vol_sel}, {chapter_part}"
            res.chapter_name_rule = "text" if is_anchor else "a@text||text"
            res.chapter_url_rule = "href" if is_anchor else "a@href"
            res.is_volume_rule = f"{vol_sel}@text"
        else:
            res.chapter_list_rule = chapter_part
            res.chapter_name_rule = "text" if is_anchor else "a@text"
            res.chapter_url_rule = "href" if is_anchor else "a@href"

        if res.chapter_list_rule in seen_rules:
            continue
        seen_rules.add(res.chapter_list_rule)

        chapters, stats = read_toc_chapters(page, toc_rule_dict(res))
        if stats["invalid_count"] > 0 or stats["chapter_count"] < 4:
            continue
        # 至少应比最大的单个子卷多出章节，才算有效多卷合并
        max_single = max(len(ancs) for _, _, ancs in uniq_entries)
        if stats["chapter_count"] <= max_single:
            continue

        res.chapters = chapters
        res.volume_count = stats["volume_count"]
        res.duplicate_urls = stats["duplicate_count"]
        if res.volume_count:
            res.notes.append(f"已聚合多卷目录并生成卷名规则（识别 {res.volume_count} 个分卷）")
        else:
            res.notes.append(f"已聚合 {len(uniq_entries)} 个同构目录区块")
        _finalize_toc_order_and_pagination(page, res)
        res.ok = True
        results.append(res)
    return results


def _try_dl_volume_and_latest_strip(
    page: Page, container: Tag, result: TocResult
) -> bool:
    """针对 `<dl>` 容器识别 `<dt>` 卷名及剥离前置“最新章节”区块。"""
    if container.name != "dl" or not result.item_selector.startswith("dd"):
        return False
    dts = [dt for dt in container.find_all("dt", recursive=False) if isinstance(dt, Tag)]
    if not dts:
        return False

    first_text = clean_text(dts[0].get_text())
    has_leading_latest = bool(
        len(dts) >= 2 and _LATEST_HEADER_RE.search(first_text)
    )
    # 若第一个 dt 含“最新章节”，验证后面 dt 后确实有完整正文 dd
    if has_leading_latest:
        body_dts = dts[1:]
        body_vol_dts = [dt for dt in body_dts if _is_volume_element(dt)]
        dd_rule = f"{result.container_selector} > dt:nth-of-type(2) ~ {result.item_selector}"
        if body_vol_dts and len(body_vol_dts) == len(body_dts):
            trial_list = f"{result.container_selector} > dt:nth-of-type(n+2), {dd_rule}"
            trial_rules = {
                "chapterList": trial_list,
                "chapterName": "a@text||text",
                "chapterUrl": "a@href",
                "isVolume": "dt@text",
            }
        else:
            trial_list = dd_rule
            trial_rules = {
                "chapterList": trial_list,
                "chapterName": result.chapter_name_rule,
                "chapterUrl": result.chapter_url_rule,
            }
        trial_chapters, trial_stats = read_toc_chapters(page, trial_rules)
        if trial_stats["invalid_count"] == 0 and trial_stats["chapter_count"] >= 2:
            result.chapter_list_rule = trial_list
            result.chapter_name_rule = trial_rules["chapterName"]
            result.chapter_url_rule = trial_rules["chapterUrl"]
            result.is_volume_rule = trial_rules.get("isVolume", "")
            result.chapters = trial_chapters
            result.volume_count = trial_stats["volume_count"]
            result.duplicate_urls = trial_stats["duplicate_count"]
            result.order_mode = "leading_latest"
            result.notes.append("检测到目录顶部“最新章节”重复区，已通过 CSS 规则跳过前置区块")
            if result.volume_count:
                result.notes.append(f"已识别 <dl>/<dt> 分卷结构（{result.volume_count} 个分卷）并生成 isVolume 规则")
            return True

    # 无前置最新章节区：检查所有 dt 是否为有效卷名
    vol_dts = [dt for dt in dts if _is_volume_element(dt)]
    if vol_dts and len(vol_dts) == len(dts):
        trial_list = f"{result.container_selector} > dt, {result.chapter_list_rule}"
        trial_rules = {
            "chapterList": trial_list,
            "chapterName": "a@text||text",
            "chapterUrl": "a@href",
            "isVolume": "dt@text",
        }
        trial_chapters, trial_stats = read_toc_chapters(page, trial_rules)
        orig_urls = {url_key(c.url) for c in result.real_chapters}
        new_urls = {url_key(c.url) for c in trial_chapters if not c.is_volume}
        if (
            trial_stats["invalid_count"] == 0
            and trial_stats["volume_count"] == len(vol_dts)
            and orig_urls <= new_urls
        ):
            result.chapter_list_rule = trial_list
            result.chapter_name_rule = "a@text||text"
            result.chapter_url_rule = "a@href"
            result.is_volume_rule = "dt@text"
            result.chapters = trial_chapters
            result.volume_count = trial_stats["volume_count"]
            result.duplicate_urls = trial_stats["duplicate_count"]
            result.notes.append(f"已识别 <dl>/<dt> 分卷结构（{result.volume_count} 个分卷）并生成 isVolume 规则")
            return True
    return False


def _try_strip_leading_latest_items(page: Page, result: TocResult) -> bool:
    """在同标签列表中检测前置“最新章节”重复区，并用纯 CSS :nth-child / :nth-of-type 跳过。"""
    if result.order_mode == "leading_latest" or result.volume_count > 0:
        return False
    if "," in result.chapter_list_rule or result.chapter_list_rule.startswith("-"):
        return False
    raw, _ = _read_single_page_items(page, toc_rule_dict(result))
    if len(raw) < 6:
        return False
    # 尝试找出最大连续重复前缀 k：前 k 项中多数在后续重复出现，且紧随其后的首章明显小于前缀章号
    max_k = min(15, len(raw) // 2)
    best_k = 0
    for k in range(2, max_k + 1):
        prefix = raw[:k]
        tail = raw[k:]
        tail_urls = {url_key(c.url) for c in tail if c.url}
        dup_hits = sum(1 for c in prefix if c.url and url_key(c.url) in tail_urls)
        if dup_hits < max(2, int(k * 0.6)):
            continue
        p_nums = [n for c in prefix if (n := _extract_chapter_number(c.title)) is not None]
        t_first = _extract_chapter_number(tail[0].title) if tail else None
        if p_nums and t_first is not None and min(p_nums) > t_first + 2:
            best_k = k
            break
    if not best_k:
        return False

    target_el = raw[best_k].element
    parent = target_el.parent
    if not isinstance(parent, Tag):
        return False
    all_children = [c for c in parent.children if isinstance(c, Tag)]
    same_tag_children = [c for c in all_children if c.name == target_el.name]
    try:
        child_pos = all_children.index(target_el) + 1
        type_pos = same_tag_children.index(target_el) + 1
    except ValueError:
        return False

    expected_urls = {url_key(c.url) for c in raw[best_k:] if c.url}
    for pseudo in (f":nth-of-type(n+{type_pos})", f":nth-child(n+{child_pos})"):
        candidate_rule = result.chapter_list_rule + pseudo
        trial_rules = {**toc_rule_dict(result), "chapterList": candidate_rule}
        trial_chapters, trial_stats = read_toc_chapters(page, trial_rules)
        if (
            trial_stats["invalid_count"] == 0
            and {url_key(c.url) for c in trial_chapters if not c.is_volume} == expected_urls
        ):
            result.chapter_list_rule = candidate_rule
            result.chapters = trial_chapters
            result.duplicate_urls = trial_stats["duplicate_count"]
            result.order_mode = "leading_latest"
            result.notes.append(f"检测到列表前 {best_k} 项为重复最新章节，已通过 CSS {pseudo} 跳过")
            return True
    return False


def _detect_volume_blocks(entries: list[ChapterLink]) -> list[tuple[ChapterLink | None, list[ChapterLink]]]:
    blocks: list[tuple[ChapterLink | None, list[ChapterLink]]] = []
    cur_vol: ChapterLink | None = None
    cur_items: list[ChapterLink] = []
    started = False
    for entry in entries:
        if entry.is_volume:
            if started:
                blocks.append((cur_vol, cur_items))
            cur_vol = entry
            cur_items = []
            started = True
        else:
            if not started:
                cur_vol = None
                cur_items = []
                started = True
            cur_items.append(entry)
    if started:
        blocks.append((cur_vol, cur_items))
    return blocks


def _volume_selector_for_js(is_volume_rule: str) -> str:
    """从 isVolume CSS 规则中提取可用于 JSoup element.select(...) 的选择器。"""
    rule = (is_volume_rule or "").strip()
    if not rule or "##" in rule or rule.startswith(("text", "@text", "@XPath:", "@Json:")):
        return ""
    if "@" in rule:
        sel = rule.split("@", 1)[0].strip()
        if sel and sel.lower() not in ("text", "owntext", "html"):
            return sel
    return ""


def _analyze_and_apply_order(page: Page, result: TocResult) -> None:
    """识别目录正序/简单倒序/复杂分卷倒序/乱序，并应用最稳妥的重排规则。"""
    _try_strip_leading_latest_items(page, result)

    # 1. 包含卷名的复杂倒序检测
    if result.volume_count > 0:
        blocks = [b for b in _detect_volume_blocks(result.chapters) if b[1]]
        if blocks:
            inner_rev_votes = 0
            inner_checked = 0
            for _, chs in blocks:
                seq, kind = _chapter_order_sequence(chs)
                if len(seq) >= 2:
                    inner_checked += 1
                    _, desc_r = _order_ratios(seq)
                    min_ratio = 0.85 if kind == "url" else 0.75
                    if seq[0] > seq[-1] and desc_r >= min_ratio:
                        inner_rev_votes += 1
            inner_reversed = inner_checked > 0 and (inner_rev_votes / inner_checked) >= 0.6

            blocks_reversed = False
            if len(blocks) >= 2:
                # 优先用卷号判断卷块顺序，否则用每卷章节号中位数判断
                vol_nums = [
                    _extract_volume_number(vol.title) if vol is not None else None
                    for vol, _ in blocks
                ]
                if all(n is not None for n in vol_nums):
                    seq_v = [n for n in vol_nums if n is not None]
                    _, desc_v = _order_ratios(seq_v)
                    blocks_reversed = seq_v[0] > seq_v[-1] and desc_v >= 0.75
                else:
                    medians: list[int] = []
                    for _, chs in blocks:
                        seq, _ = _chapter_order_sequence(chs)
                        if seq:
                            s = sorted(seq)
                            medians.append(s[len(s) // 2])
                    if len(medians) >= 2:
                        _, desc_m = _order_ratios(medians)
                        blocks_reversed = medians[0] > medians[-1] and desc_m >= 0.75

            mode = ""
            if blocks_reversed and inner_reversed:
                mode = "volume_all_reversed"
            elif inner_reversed:
                mode = "volume_chapters_reversed"
            elif blocks_reversed:
                mode = "volume_blocks_reversed"

            if mode:
                base_rule = result.chapter_list_rule.lstrip("-").strip()
                vol_sel = _volume_selector_for_js(result.is_volume_rule)
                js_block = build_toc_reorder_js(mode, volume_selector=vol_sel)
                candidate = f"{base_rule}\n{js_block}"
                trial_rules = {**toc_rule_dict(result), "chapterList": candidate}
                reordered, stats = read_toc_chapters(page, trial_rules)
                if stats["invalid_count"] == 0 and stats["chapter_count"] == result.chapter_count:
                    result.chapter_list_rule = candidate
                    result.reversed_order = False
                    result.order_mode = mode
                    result.chapters = reordered
                    result._chapters_already_ordered = True
                    mode_desc = {
                        "volume_all_reversed": "卷序与卷内章节均倒序",
                        "volume_chapters_reversed": "卷序正序但卷内章节倒序",
                        "volume_blocks_reversed": "卷序倒序但卷内章节正序",
                    }[mode]
                    result.notes.append(
                        f"检测到分卷目录复杂倒序（{mode_desc}），已生成受控重排规则并保持卷名位于每卷开头"
                    )
        return

    # 2. 不含卷名：优先检查纯整体倒序（Legado 原生 `-` 前缀，零 JS）
    seq, kind = _chapter_order_sequence(result.chapters)
    if len(seq) >= 3:
        asc_r, desc_r = _order_ratios(seq)
        min_desc = 0.85 if kind == "url" else 0.75
        if seq[0] > seq[-1] and desc_r >= min_desc:
            result.reversed_order = True
            result.order_mode = "reversed"
            result.notes.append("检测到原始目录倒序，导出 chapterList 已添加反序选项，按正序阅读")
            return

        # 3. 混合乱序 / 分块倒序（例如 [3,2,1, 6,5,4]）：非正序且非纯倒序
        real_count = max(1, result.chapter_count)
        if kind == "title" and len(seq) >= 4 and len(seq) / real_count >= 0.7 and asc_r < 0.75:
            # 确认排序后能显著恢复单调递增
            if len(set(seq)) >= 4:
                base_rule = result.chapter_list_rule.lstrip("-").strip()
                js_block = build_toc_reorder_js("chapter_number_asc")
                candidate = f"{base_rule}\n{js_block}"
                trial_rules = {**toc_rule_dict(result), "chapterList": candidate}
                reordered, stats = read_toc_chapters(page, trial_rules)
                new_seq, _ = _chapter_order_sequence(reordered)
                new_asc, _ = _order_ratios(new_seq)
                if (
                    stats["invalid_count"] == 0
                    and stats["chapter_count"] == result.chapter_count
                    and new_asc >= 0.9
                ):
                    result.chapter_list_rule = candidate
                    result.reversed_order = False
                    result.order_mode = "chapter_number_asc"
                    result.chapters = reordered
                    result._chapters_already_ordered = True
                    result.notes.append("检测到目录存在分块倒序/乱序，已生成受控按章节号升序重排规则")


def _extract_next_toc(page: Page, result: TocResult) -> None:
    """识别目录分页入口并生成跨页稳定的 nextTocUrl 规则。"""
    chapter_urls = {url_key(c.url) for c in result.real_chapters if c.url}
    page_origin = origin_of(page.url)
    executor = RuleExecutor(page.html, page.url)

    def _stable_anchor_rule(anchor: Tag, target_url: str) -> str:
        # 1. rel="next"
        rels = [r.lower() for r in (anchor.get("rel") or [])]
        if "next" in rels:
            rule = "a[rel=next]@href"
            if executor.execute(rule).first == target_url:
                return rule
        # 2. 稳定语义 class（不带脆弱的 nth-child）
        classes = [c for c in (anchor.get("class") or []) if is_stable_class(c)]
        for cls in classes:
            rule = f"a.{css_escape(cls)}@href"
            res = executor.execute(rule)
            if len(res.values) == 1 and res.first == target_url:
                return rule
        # 3. 精确文本定位（跨页稳定，不受第 2 页多出“上一页”按钮影响）
        text = clean_text(anchor.get_text())
        if text in ("下一页", "下页", "下一頁"):
            parent = anchor.parent if isinstance(anchor.parent, Tag) else None
            if parent is not None and parent.name not in ("body", "html"):
                p_sel = unique_selector(page.soup, parent)
                if p_sel and ":nth-of-type" not in p_sel and ":nth-child" not in p_sel:
                    rule = f"{p_sel} a:contains({text})@href"
                    res = executor.execute(rule)
                    if res.first == target_url:
                        return rule
            rule = f"a:contains({text})@href"
            res = executor.execute(rule)
            if len(res.values) == 1 and res.first == target_url:
                return rule
        # 4. 兜底：唯一选择器
        sel = unique_selector(page.soup, anchor)
        if sel:
            return f"{sel}@href"
        return ""

    # 优先级 1：rel="next" 或 精确“下一页”文本链接，其次语义 class
    candidates: list[tuple[int, Tag, str]] = []
    for a in page.soup.find_all("a", href=True):
        if not isinstance(a, Tag):
            continue
        text = clean_text(a.get_text())
        if text in ("下一章", "上一章", "上一页", "上页"):
            continue
        href = page.absolute(str(a.get("href", "")))
        if not href or url_key(href) == url_key(page.url):
            continue
        if origin_of(href) != page_origin or url_key(href) in chapter_urls:
            continue
        rels = [r.lower() for r in (a.get("rel") or [])]
        cls_str = " ".join(a.get("class") or []).lower()
        if "next" in rels:
            candidates.append((100, a, href))
        elif text.lower() in _NEXT_TOC_TEXTS:
            candidates.append((90, a, href))
        elif "next" in cls_str and "chapter" not in cls_str and "chap" not in cls_str:
            candidates.append((70, a, href))

    if candidates:
        candidates.sort(key=lambda row: row[0], reverse=True)
        _, anchor, href = candidates[0]
        result.next_toc_url = href
        result.next_toc_rule = _stable_anchor_rule(anchor, href)
        result.paginated = True
        return

    # 优先级 2：<select> 目录分页下拉框（常见于移动端小说站）
    for sel_tag in page.soup.find_all("select"):
        if not isinstance(sel_tag, Tag):
            continue
        options = [opt for opt in sel_tag.find_all("option") if isinstance(opt, Tag) and opt.get("value")]
        if len(options) < 2:
            continue
        urls: list[str] = []
        for opt in options:
            val = page.absolute(str(opt.get("value", "")))
            if val.startswith(("http://", "https://")) and origin_of(val) == page_origin and val not in urls:
                urls.append(val)
        other_urls = [u for u in urls if url_key(u) != url_key(page.url)]
        if not other_urls:
            continue
        # 至少包含页码/章节区间文案
        opt_texts = " ".join(clean_text(opt.get_text()) for opt in options[:5])
        if re.search(r"(第\s*\d+\s*页|\d+\s*[-~]\s*\d+)", opt_texts):
            select_css = unique_selector(page.soup, sel_tag)
            if select_css:
                result.next_toc_url = other_urls[0]
                result.next_toc_rule = f"{select_css} option@value"
                result.paginated = True
                result.notes.append(f"检测到目录分页下拉框（共 {len(urls)} 页）")
                return


def _finalize_toc_order_and_pagination(page: Page, result: TocResult) -> None:
    _analyze_and_apply_order(page, result)
    _extract_next_toc(page, result)
    result.pagination_urls = [page.url]
    result.merged_pages = 1
    result.pagination_complete = not result.paginated


def extract_toc(page: Page) -> TocResult:
    groups = _candidate_groups(page)
    if not groups:
        return TocResult(url=page.url, notes=["未找到成组的章节链接"])

    scored = sorted(
        ((_score_group(page, container, anchors), key) for key, (container, anchors) in groups.items()),
        reverse=True,
    )
    candidates: list[tuple[bool, int, float, TocResult]] = []
    for score, key in scored[:8]:
        if score < 0:
            continue
        result = _extract_toc_group(page, *groups[key])
        if result.ok:
            _, stats = read_toc_chapters(page, toc_rule_dict(result))
            candidates.append((stats["invalid_count"] == 0, result.chapter_count, score, result))

    # 同步评估多卷区块聚合候选
    for mv in _multi_volume_candidates(page, groups):
        _, stats = read_toc_chapters(page, toc_rule_dict(mv))
        candidates.append((stats["invalid_count"] == 0, mv.chapter_count, 500.0 + mv.volume_count * 50, mv))

    if not candidates:
        return TocResult(url=page.url, notes=["目录候选规则未能提取至少两章有效内容"])
    return max(candidates, key=lambda candidate: candidate[:3])[3]


def _extract_toc_group(page: Page, container: Tag, anchors: list[Tag]) -> TocResult:
    result = TocResult(url=page.url)

    # 列表项模板：取第一个章节链接最近的重复祖先
    template = anchors[0]
    current: Tag = anchors[0]
    for _ in range(3):
        parent = current.parent
        if not isinstance(parent, Tag):
            break
        siblings = [s for s in parent.find_all(current.name, recursive=False)]
        if len([s for s in siblings if _signature(s) == _signature(current)]) >= 3:
            template = current
            break
        current = parent

    result.container = container
    result.container_selector = unique_selector(page.soup, container)
    classes = [c for c in (template.get("class") or []) if is_stable_class(c)]
    item_sel = template.name + ("." + css_escape(classes[0]) if classes else "")
    result.item_selector = item_sel
    result.chapter_list_rule = f"{result.container_selector} > {item_sel}"

    executor = RuleExecutor(page.html, page.url)
    items = executor.select_elements(result.chapter_list_rule)
    if len(items) < 3:
        # 某些站点章节链接直接是 li 的子元素，回退到后代选择器
        result.chapter_list_rule = f"{result.container_selector} {item_sel}"
        items = executor.select_elements(result.chapter_list_rule)
    if len(items) < 3:
        result.notes.append(
            f"chapterList 规则命中 {len(items)} 项，无法稳定定位目录（容器 {result.container_selector}）"
        )
        return result

    # 名称/链接规则：列表项本身就是 a，或内部包含 a
    first = items[0]
    is_anchor = first.name == "a"
    result.chapter_name_rule = "text" if is_anchor else "a@text"
    result.chapter_url_rule = "href" if is_anchor else "a@href"

    result.chapters, stats = read_toc_chapters(page, toc_rule_dict(result))

    # 在同一 executor DOM 树上对 items 分类，避免跨 BeautifulSoup 实例比较 id(tag)
    def _classify_items() -> tuple[list[Tag], list[Tag]]:
        valid_tags: list[Tag] = []
        invalid_tags: list[Tag] = []
        for item in items:
            try:
                names = executor.execute_on_element(item, result.chapter_name_rule)
                urls = executor.execute_on_element(item, result.chapter_url_rule)
            except Exception:
                invalid_tags.append(item)
                continue
            name = clean_text(names[0]) if names else ""
            url = page.absolute(urls[0]) if urls else ""
            if url.startswith(("http://", "https://")) and _looks_like_chapter(url, name):
                valid_tags.append(item)
            else:
                invalid_tags.append(item)
        return valid_tags, invalid_tags

    # 先检查同标签列表内是否混入卷名项（如 <li class="volume">第一卷</li>）
    if stats["invalid_count"] and not is_anchor:
        expected_urls = {url_key(ch.url) for ch in result.real_chapters}
        chapter_items, invalid_items = _classify_items()
        vol_items = [item for item in invalid_items if _is_volume_element(item)]
        noise_items = [item for item in invalid_items if id(item) not in {id(v) for v in vol_items}]
        if vol_items:
            keep_classes = {
                cls
                for item in (*chapter_items, *vol_items)
                for cls in (item.get("class") or [])
            }
            excluded_noise = sorted(
                {
                    cls
                    for item in noise_items
                    for cls in (item.get("class") or [])
                    if cls not in keep_classes and is_stable_class(cls)
                }
            )[:6]
            noise_suffix = "".join(f":not(.{css_escape(cls)})" for cls in excluded_noise)
            vol_rule, _ = _build_is_volume_rule_for_items(vol_items, chapter_items)
            trial_list = result.chapter_list_rule + noise_suffix
            trial_rules = {
                "chapterList": trial_list,
                "chapterName": "a@text||text",
                "chapterUrl": result.chapter_url_rule,
                "isVolume": vol_rule,
            }
            trial_chapters, trial_stats = read_toc_chapters(page, trial_rules)
            if (
                trial_stats["invalid_count"] == 0
                and trial_stats["volume_count"] == len(vol_items)
                and {url_key(c.url) for c in trial_chapters if not c.is_volume} == expected_urls
            ):
                result.chapter_list_rule = trial_list
                result.chapter_name_rule = "a@text||text"
                result.is_volume_rule = vol_rule
                result.chapters, stats = trial_chapters, trial_stats
                result.volume_count = stats["volume_count"]
                result.notes.append(f"已识别列表内分卷标题（{result.volume_count} 个分卷）并生成 isVolume 规则")

    # 剩余非卷名噪音项，仅在不丢失原有效章节时收窄 CSS
    if stats["invalid_count"]:
        expected_urls = {url_key(ch.url) for ch in result.real_chapters}
        chapter_items, invalid_items = _classify_items()
        valid_classes = {cls for item in chapter_items for cls in (item.get("class") or [])}
        excluded = sorted(
            {
                cls
                for item in invalid_items
                for cls in (item.get("class") or [])
                if cls not in valid_classes and is_stable_class(cls)
            }
        )[:6]
        suffix = "".join(f":not(.{css_escape(cls)})" for cls in excluded)
        if not is_anchor and not result.is_volume_rule:
            suffix += ":has(a[href])"
        if suffix:
            original = result.chapter_list_rule
            result.chapter_list_rule = original + suffix
            refined, refined_stats = read_toc_chapters(page, toc_rule_dict(result))
            if (
                refined_stats["invalid_count"] == 0
                and {url_key(ch.url) for ch in refined if not ch.is_volume} == expected_urls
            ):
                result.chapters, stats = refined, refined_stats
                result.notes.append("目录规则已排除非章节列表项，保留全部有效章节")
            else:
                result.chapter_list_rule = original

    # 针对 <dl> 容器识别 <dt> 卷名及剥离前置“最新章节”区块
    _try_dl_volume_and_latest_strip(page, container, result)

    result.duplicate_urls = stats["duplicate_count"]
    result.volume_count = sum(1 for c in result.chapters if c.is_volume)

    if result.chapter_count < 2:
        result.notes.append("去重后有效章节不足 2 个")
        return result

    matched_total = stats.get("matched_count", 0)
    if matched_total >= 20 and stats.get("invalid_count", 0) > 0:
        valid_ratio = (result.chapter_count + result.volume_count) / max(1, matched_total)
        if valid_ratio < 0.30:
            result.notes.append(
                f"目录候选信噪比过低（命中 {matched_total} 项仅 {result.chapter_count} 章有效，疑似标签云或推荐区），已过滤"
            )
            return result

    _finalize_toc_order_and_pagination(page, result)
    result.ok = True
    return result


def _extract_next_urls_from_page(page: Page, next_toc_rule: str, base_origin: str) -> list[str]:
    """按 nextTocUrl 规则从目录页提取一个或多个后续目录页 URL。"""
    if not next_toc_rule:
        return []
    result = RuleExecutor(page.html, page.url).execute(next_toc_rule)
    out: list[str] = []
    seen: set[str] = set()
    for raw in result.values:
        url = page.absolute(raw)
        if not url.startswith(("http://", "https://")):
            continue
        if origin_of(url) != base_origin:
            continue
        key = url_key(url)
        if key not in seen:
            seen.add(key)
            out.append(url)
    return out


async def merge_paginated_toc(
    first_page: Page,
    toc: TocResult,
    fetcher: Any,
    *,
    max_pages: int = 20,
) -> list[Page]:
    """跟随 nextTocUrl 抓取后续目录页并全量合并、去重与跨页顺序验证。

    安全与性能边界：
    - 仅抓取与第一页同源的地址；
    - 通过 visited 集合严格阻止分页循环/回指；
    - 受 max_pages 与 fetcher 剩余预算共同限制，不耗尽任务总请求预算。
    """
    if not toc.ok or not toc.paginated or not toc.next_toc_rule or max_pages <= 1:
        return []

    base_origin = origin_of(first_page.url)
    visited_keys: set[str] = {url_key(first_page.url)}
    pages: list[Page] = [first_page]
    extra_pages: list[Page] = []
    queue: list[str] = []
    truncated = False

    def _enqueue(urls: list[str]) -> None:
        for u in urls:
            k = url_key(u)
            if k not in visited_keys and all(url_key(q) != k for q in queue):
                queue.append(u)

    _enqueue(_extract_next_urls_from_page(first_page, toc.next_toc_rule, base_origin))
    if not queue and toc.next_toc_url:
        _enqueue([toc.next_toc_url])

    # 跟踪每页原始章节（用于跨页顺序判断与检测是否产生新章节）
    per_page_chapters: list[list[ChapterLink]] = [toc.real_chapters]
    seen_chapter_keys: set[str] = {url_key(c.url) for c in toc.real_chapters if c.url}

    while queue:
        if len(pages) >= max_pages:
            truncated = True
            break
        # 预留请求预算给后续详情/正文/发现分析，避免分页耗尽总预算
        policy = getattr(fetcher, "policy", None)
        req_count = getattr(fetcher, "request_count", 0)
        if policy is not None and req_count >= max(1, policy.max_requests - 6):
            truncated = True
            break

        next_url = queue.pop(0)
        key = url_key(next_url)
        if key in visited_keys:
            continue
        visited_keys.add(key)

        res = await fetcher.fetch(next_url)
        if not res.ok:
            toc.notes.append(f"目录第 {len(pages) + 1} 页访问失败，已保留已合并章节：{res.error or res.status}")
            truncated = True
            break

        page = Page(res.text, res.final_url or next_url, encoding=res.encoding)
        visited_keys.add(url_key(page.url))
        # 用当前规则（不含全局反序）检验该页是否提取到新章节
        rules = toc_rule_dict(toc)
        page_entries, page_stats = _read_single_page_items(page, rules, strip_leading_reverse=toc.reversed_order)
        page_real = [e for e in page_entries if not e.is_volume]
        new_chapters = [e for e in page_real if url_key(e.url) not in seen_chapter_keys]
        if not page_real or not new_chapters:
            # 已经没有新章节，停止翻页避免空转
            break

        pages.append(page)
        extra_pages.append(page)
        per_page_chapters.append(page_real)
        seen_chapter_keys.update(url_key(e.url) for e in new_chapters)

        # 继续寻找下一页；若原 nextTocUrl 规则在后续页失效（如带 nth-child），尝试用稳定规则自我修复
        more_urls = _extract_next_urls_from_page(page, toc.next_toc_rule, base_origin)
        unseen_more = [u for u in more_urls if url_key(u) not in visited_keys]
        if not unseen_more and not queue:
            fallback_toc = TocResult(url=page.url, chapters=page_entries)
            _extract_next_toc(page, fallback_toc)
            if (
                fallback_toc.next_toc_url
                and url_key(fallback_toc.next_toc_url) not in visited_keys
                and fallback_toc.next_toc_rule
            ):
                # 验证修正后的 nextTocUrl 规则在第 1 页同样有效
                first_check = _extract_next_urls_from_page(first_page, fallback_toc.next_toc_rule, base_origin)
                if first_check and url_key(first_check[0]) == url_key(extra_pages[0].url):
                    toc.next_toc_rule = fallback_toc.next_toc_rule
                    toc.notes.append("目录分页规则已在多页交叉验证中升级为跨页稳定选择器")
                unseen_more = [fallback_toc.next_toc_url]
        _enqueue(unseen_more)

    if not extra_pages:
        toc.merged_pages = 1
        toc.pagination_urls = [first_page.url]
        toc.pagination_complete = not truncated
        return []

    # 跨页顺序分析：区分“全局倒序（- 前缀）”与“页间正序、单页内倒序（page_local_reversed）”
    page_seqs = [(_chapter_order_sequence(chs)[0], chs) for chs in per_page_chapters]
    valid_page_seqs = [seq for seq, _ in page_seqs if seq]
    if len(valid_page_seqs) >= 2 and toc.volume_count == 0:
        first_pages_head = [seq[0] for seq in valid_page_seqs]
        page_medians = [sorted(seq)[len(seq) // 2] for seq in valid_page_seqs]
        p_asc, p_desc = _order_ratios(page_medians)
        inner_rev_pages = sum(
            1 for seq in valid_page_seqs if len(seq) >= 2 and seq[0] > seq[-1] and _order_ratios(seq)[1] >= 0.75
        )
        all_pages_inner_rev = inner_rev_pages >= max(1, int(len(valid_page_seqs) * 0.6))

        if p_asc >= 0.75 and all_pages_inner_rev:
            # 页间正序（P1 较早、P2 较晚），但每页内部倒序：
            # 不能使用 `-`（`-` 会在合并全部页后再整体反转，导致末页排到最前），改用单页受控反序模板
            base_rule = toc.chapter_list_rule.lstrip("-").strip()
            if "@js:" not in base_rule.lower():
                toc.chapter_list_rule = f"{base_rule}\n{build_toc_reorder_js('page_local_reversed')}"
            toc.reversed_order = False
            toc.order_mode = "page_local_reversed"
            toc.notes.append("检测到分页目录页间正序但单页内倒序，已改用单页受控重排规则避免跨页错序")
        elif p_desc >= 0.75 and first_pages_head[0] > first_pages_head[-1]:
            # 全局跨页倒序（P1 最新，末页最旧）：Legado 的 `-` 前缀会在合并全部页后整体反转成正序
            base_rule, _, _ = split_toc_reorder_js(toc.chapter_list_rule) if "@js:" in toc.chapter_list_rule.lower() else (toc.chapter_list_rule, "", "")
            toc.chapter_list_rule = base_rule.lstrip("-").strip()
            toc.reversed_order = True
            toc.order_mode = "reversed"
            if not any("倒序" in n for n in toc.notes):
                toc.notes.append("检测到跨页目录整体倒序，导出 chapterList 已启用全局反序选项")

    # 按最终导出规则在全部已抓目录页上执行合并去重
    merged, stats = read_toc_pages(pages, toc_rule_dict(toc))
    toc.chapters = merged
    toc._chapters_already_ordered = True
    toc.merged_pages = len(pages)
    toc.pagination_urls = [p.url for p in pages]
    toc.pagination_complete = not truncated and not queue
    toc.duplicate_urls = stats["duplicate_count"]
    toc.volume_count = stats["volume_count"]
    status_label = "已完整合并" if toc.pagination_complete else "已合并（受页数/请求预算上限截断）"
    toc.notes.append(
        f"目录分页{status_label} {toc.merged_pages} 页，共 {toc.chapter_count} 章"
        + (f"（含 {toc.volume_count} 个分卷）" if toc.volume_count else "")
        + (f"，跨页去重 {toc.duplicate_urls} 项" if toc.duplicate_urls else "")
    )
    return extra_pages


def toc_rule_dict(result: TocResult) -> dict[str, str]:
    """转换为 Legado ruleToc 字典。"""
    out: dict[str, str] = {}
    if result.chapter_list_rule:
        list_rule = result.chapter_list_rule
        if result.reversed_order and not list_rule.startswith("-") and "@js:" not in list_rule.lower():
            list_rule = "-" + list_rule
        out["chapterList"] = list_rule
    if result.chapter_name_rule:
        out["chapterName"] = result.chapter_name_rule
    if result.chapter_url_rule:
        out["chapterUrl"] = result.chapter_url_rule
    if result.is_volume_rule:
        out["isVolume"] = result.is_volume_rule
    if result.next_toc_rule:
        out["nextTocUrl"] = result.next_toc_rule
    return out
