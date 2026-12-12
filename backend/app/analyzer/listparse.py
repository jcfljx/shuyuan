"""从列表页（搜索结果 / 发现页）提取书籍列表及字段规则。

核心思路不是写死某网站的选择器，而是：
1. 先找“像书籍详情页”的链接；
2. 把链接按重复的兄弟容器分组，找出现次数最多、信息最丰富的列表结构；
3. 在列表项内部按中文标签/class 语义提取字段；
4. 为每个字段生成相对 CSS 规则，并用本地模拟器在全部列表项上验证命中率。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from bs4 import Tag

from app.analyzer.extract import (
    FIELD_LABELS,
    find_cover,
    find_intro,
    label_text_in,
    label_value,
)
from app.analyzer.page import Page, clean_text, is_chapter_title, link_density
from app.rule_engine.css_selectors import (
    class_selector,
    common_selector,
    css_escape,
    is_stable_class,
    relative_selector,
    selector_complexity,
    unique_selector,
)
from app.rule_engine.legado_parse import RuleExecutor
from app.models.schemas import FieldRule, RuleCandidate

_BAD_SEGMENTS = {
    "search",
    "s",
    "so",
    "category",
    "categories",
    "class",
    "fenlei",
    "sort",
    "top",
    "rank",
    "ranking",
    "login",
    "register",
    "user",
    "users",
    "bookcase",
    "history",
    "vote",
    "comment",
    "comments",
    "tag",
    "tags",
    "author",
    "authors",
    "chapter",
    "chapters",
    "toc",
    "catalog",
    "mulu",
    "read",
    "reader",
    "txt",
    "download",
    "api",
    "ajax",
    "images",
    "image",
    "static",
    "assets",
    "news",
    "help",
    "about",
    "privacy",
    "contact",
    "sitemap",
    "full",
    "finished",
    "all",
}
_NAV_WORDS = {
    "首页",
    "首　页",
    "排行榜",
    "排行榜单",
    "分类",
    "书架",
    "我的书架",
    "登录",
    "注册",
    "完本",
    "全本",
    "全本小说",
    "全部小说",
    "最新",
    "热门",
    "更多",
    "下一页",
    "上一页",
    "目录",
    "返回",
    "顶部",
    "底部",
    "加入书架",
    "投推荐票",
    "直达底部",
    "最新章节",
}
_BAD_SUFFIXES = (".php", ".asp", ".aspx", ".jsp", ".cgi")


def _path_segments(url: str) -> list[str]:
    parts = urlsplit(url)
    path = parts.fragment.lstrip('!') if parts.fragment.startswith(('/', '!/')) else parts.path
    return [s for s in urlsplit(path).path.lower().split("/") if s]


def looks_like_book_url(url: str, text: str = "") -> bool:
    """判断链接是否可能是“小说详情页”，而不是章节/分类/搜索。"""
    if not url.startswith(("http://", "https://")):
        return False
    if text in _NAV_WORDS or is_chapter_title(text):
        return False
    parts = urlsplit(url)
    if parts.fragment.startswith(('/', '!/')):
        parts = urlsplit(parts.fragment.lstrip('!'))
    path = parts.path.lower()
    segments = _path_segments(url)
    if not segments:
        return False
    if path.endswith(_BAD_SUFFIXES):
        return False
    if any(seg in _BAD_SEGMENTS for seg in segments):
        return False
    # 纯列表页常见关键词
    if any(word in path for word in ("bookcase", "authorarticle", "fullflag", "top/", "/top/", "fenlei")):
        return False
    # 章节链接常见形式：/book/1/123.html、/read/123/456.html
    if re.search(r"/\d+\.html?$", parts.path) and len(segments) >= 2:
        return False
    if re.search(r"(chapter|read|content|_)\d+", parts.path.lower()) and "book" not in parts.path.lower():
        return False
    has_id = any(re.search(r"\d", seg) for seg in segments)
    # 详情页通常有数字 id；没有数字时要求路径层次较浅且文本像书名
    if not has_id and len(segments) > 3:
        return False
    if len(text) < 2 or len(text) > 60:
        return False
    if any(bad in text for bad in ("登录", "注册", "下载", "APP", "app", "书架", "推荐票", "底部")):
        return False
    return True


def _signature(tag: Tag) -> tuple:
    return (tag.name, tuple(sorted(tag.get("class") or [])), tag.get("id"))


def structural_fingerprint(tag: Tag, *, max_depth: int = 2) -> str:
    """生成忽略易变原子类名的 DOM 浅层结构指纹，用于聚类 Tailwind / 无语义卡片列表。"""
    def _walk(node: Tag, depth: int) -> str:
        children = [c for c in node.find_all(recursive=False) if isinstance(c, Tag)]
        if depth <= 0 or not children:
            markers = []
            if node.find("a", href=True) is not None:
                markers.append("a")
            if node.find("img") is not None:
                markers.append("img")
            return f"{node.name}({','.join(markers)})" if markers else node.name
        child_parts = [_walk(c, depth - 1) for c in children[:6]]
        return f"{node.name}[{','.join(child_parts)}]"

    return _walk(tag, max_depth)


def _item_container_by_fingerprint(
    anchor: Tag,
    *,
    min_repeat: int = 2,
    fp_counts: dict[int, dict[tuple[str, str], int]] | None = None,
) -> Tag | None:
    """按 DOM 结构指纹（忽略原子类名差异）向上寻找重复列表项容器。"""
    current: Tag | None = anchor
    for _ in range(5):
        if current is None or current.parent is None or not isinstance(current.parent, Tag):
            return None
        parent = current.parent
        key_fp = (current.name, structural_fingerprint(current, max_depth=2))
        if fp_counts is None:
            count = sum(
                (s.name, structural_fingerprint(s, max_depth=2)) == key_fp
                for s in parent.find_all(current.name, recursive=False)
                if isinstance(s, Tag)
            )
        else:
            if id(parent) not in fp_counts:
                counts: dict[tuple[str, str], int] = {}
                for sibling in parent.find_all(recursive=False):
                    if not isinstance(sibling, Tag):
                        continue
                    fp = (sibling.name, structural_fingerprint(sibling, max_depth=2))
                    counts[fp] = counts.get(fp, 0) + 1
                fp_counts[id(parent)] = counts
            count = fp_counts[id(parent)].get(key_fp, 0)
        if min_repeat <= count <= 5000 and _is_rich_container(current):
            if len(current.find_all("img")) <= 3 and not is_navigation_container(current):
                return current
        current = parent
    return None


def _is_rich_container(tag: Tag) -> bool:
    text = clean_text(tag.get_text(" "))
    if len(text) < 20 or len(text) > 2000:
        return False
    has_img = tag.find("img") is not None
    has_meta = any(label in text for label in ("作者", "分类", "最新章节", "简介"))
    return has_img or has_meta or len(tag.find_all("a")) >= 2


def _item_container_for(anchor: Tag, *, min_repeat: int = 3, sibling_counts: dict | None = None) -> Tag | None:
    """向上寻找“重复的列表项容器”。"""
    current: Tag | None = anchor
    for _ in range(5):
        if current is None or current.parent is None or not isinstance(current.parent, Tag):
            return None
        parent = current.parent
        if sibling_counts is None:
            count = sum(_signature(s) == _signature(current) for s in parent.find_all(current.name, recursive=False))
        else:
            if id(parent) not in sibling_counts:
                counts: dict[tuple, int] = {}
                for sibling in parent.find_all(recursive=False):
                    signature = _signature(sibling)
                    counts[signature] = counts.get(signature, 0) + 1
                sibling_counts[id(parent)] = counts
            count = sibling_counts[id(parent)].get(_signature(current), 0)
        if min_repeat <= count <= 5000 and _is_rich_container(current):
            # 列表项内部不应再套一个同样大的列表项
            inner = current.find_all("img")
            if len(inner) <= 3:
                return current
        current = parent
    return None


@dataclass
class BookListItem:
    element: Tag
    name: str = ""
    url: str = ""
    author: str = ""
    cover: str = ""
    intro: str = ""
    kind: str = ""
    last_chapter: str = ""
    selectors: dict[str, str] = field(default_factory=dict)


@dataclass
class BookListResult:
    container: Tag | None = None
    container_selector: str = ""
    item_selector: str = ""
    items: list[BookListItem] = field(default_factory=list)
    fields: dict[str, FieldRule] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.items) >= 3 and bool(self.container_selector)


def _relative_with_getter(page: Page, item: Tag, element: Tag | None, getter: str) -> str:
    if element is None:
        return ""
    sel = relative_selector(item, element)
    if not sel:
        return ""
    return f"{sel}@{getter}" if getter else sel


def _pick_name_anchor(item: Tag, page: Page, anchors: list[Tag]) -> Tag | None:
    best: tuple[int, Tag | None] = (0, None)
    for a in anchors:
        text = clean_text(a.get_text())
        if not looks_like_book_url(page.absolute(str(a.get("href", ""))), text):
            continue
        score = len(text)
        if a.find("img") is not None:
            score -= 5
        if score > best[0]:
            best = (score, a)
    return best[1]


def _table_header_cells(table: Tag) -> tuple[Tag | None, list[str]]:
    rows = table.find_all("tr", recursive=False)
    if not rows and table.find("tbody") is not None:
        rows = table.find("tbody").find_all("tr", recursive=False)
    for row in rows:
        headers = row.find_all("th", recursive=False)
        if headers:
            return row, [clean_text(th.get_text(" ")) for th in headers]
    return None, []


def _table_field_index(headers: list[str], names: tuple[str, ...]) -> int:
    for index, header in enumerate(headers):
        if any(name in header for name in names):
            return index
    return -1


def _apply_table_columns(page: Page, parent: Tag, result: BookListResult) -> None:
    """表格型搜索结果：按表头列索引生成稳定的 td:nth-of-type 规则。"""
    table = parent if parent.name == "table" else parent.find_parent("table")
    if table is None:
        return
    header_row, headers = _table_header_cells(table)
    if not headers:
        return
    indexes = {
        "name": _table_field_index(headers, ("文章名称", "书名", "小说名", "作品名", "名称")),
        "bookUrl": _table_field_index(headers, ("文章名称", "书名", "小说名", "作品名", "名称")),
        "author": _table_field_index(headers, ("作者",)),
        "lastChapter": _table_field_index(headers, ("最新章节", "最新章")),
        "kind": _table_field_index(headers, ("状态", "分类", "类型")),
        "wordCount": _table_field_index(headers, ("字数",)),
        "coverUrl": _table_field_index(headers, ("封面", "图片")),
    }
    for item in result.items:
        cells = item.element.find_all("td", recursive=False)
        if not cells:
            continue
        for field, index in indexes.items():
            if index < 0 or index >= len(cells):
                continue
            cell = cells[index]
            position = index + 1
            if field in ("name", "bookUrl"):
                anchor = cell.find("a", href=True)
                if isinstance(anchor, Tag):
                    selector = f"td:nth-of-type({position}) a"
                    name = clean_text(anchor.get_text(" "))
                    url = page.absolute(str(anchor.get("href", "")))
                    if field == "name" and name:
                        item.name = name
                        item.selectors["name"] = selector + "@text"
                    if field == "bookUrl" and url:
                        item.url = url
                        item.selectors["bookUrl"] = selector + "@href"
                elif field == "name":
                    name = clean_text(cell.get_text(" "))
                    if name:
                        item.name = name
                        item.selectors["name"] = f"td:nth-of-type({position})@text"
            elif field == "lastChapter":
                anchor = cell.find("a", href=True)
                target = anchor if isinstance(anchor, Tag) else cell
                text = clean_text(target.get_text(" "))
                if text:
                    item.last_chapter = text
                    item.selectors["lastChapter"] = (
                        f"td:nth-of-type({position}) a@text"
                        if isinstance(anchor, Tag)
                        else f"td:nth-of-type({position})@text"
                    )
            else:
                text = clean_text(cell.get_text(" "))
                if not text:
                    continue
                if field == "author":
                    item.author = text
                elif field == "kind":
                    item.kind = text
                elif field == "wordCount":
                    continue
                item.selectors[field] = f"td:nth-of-type({position})@text"


def _extract_item(item: Tag, page: Page, anchors: list[Tag]) -> BookListItem:
    name_anchor = _pick_name_anchor(item, page, anchors)
    result = BookListItem(element=item)
    if name_anchor is not None:
        result.name = clean_text(name_anchor.get_text())
        result.url = page.absolute(str(name_anchor.get("href", "")))
        selector = _relative_with_getter(page, item, name_anchor, "text")
        if selector:
            result.selectors["name"] = selector
            result.selectors["bookUrl"] = selector.replace("@text", "@href")

    # 作者
    author, author_el = label_value(page, FIELD_LABELS["author"], root=item)
    if author and author_el is not None:
        result.author = author
        sel = _relative_with_getter(page, item, author_el, "text")
        if sel:
            result.selectors["author"] = sel + r"##作者\s*[:：]\s*"
    else:
        # 现代无中文“作者：”标签的原子类卡片兜底（如“林墨 · 奇幻 · 连载”）
        for el in item.find_all(["div", "span", "p"]):
            if not isinstance(el, Tag) or el.find("a") is not None:
                continue
            txt = clean_text(el.get_text(" "))
            if not (4 <= len(txt) <= 45) or (result.name and result.name in txt):
                continue
            m = re.match(r"^([\u4e00-\u9fa5A-Za-z0-9_·]{2,12})\s*[·•|/｜]\s*(.+)$", txt)
            if m:
                cand_author = clean_text(m.group(1))
                if cand_author and cand_author not in _NAV_WORDS:
                    sel = _relative_with_getter(page, item, el, "text")
                    if sel:
                        result.author = cand_author
                        result.selectors["author"] = sel + r"##\s*[·•|/｜].*$"
                        break

    # 分类
    kind, kind_el = label_value(page, FIELD_LABELS["kind"], root=item)
    if kind and kind_el is not None:
        result.kind = kind
        sel = _relative_with_getter(page, item, kind_el, "text")
        if sel:
            result.selectors["kind"] = sel + r"##(?:分类|类别|类型)\s*[:：]\s*"

    # 封面
    cover, cover_el = find_cover(page, root=item)
    if cover and cover_el is not None:
        result.cover = cover
        sel = _relative_with_getter(page, item, cover_el, "src")
        if sel:
            result.selectors["coverUrl"] = sel

    # 简介
    intro, intro_el = find_intro(page, root=item)
    if intro and intro_el is not None:
        result.intro = intro
        sel = _relative_with_getter(page, item, intro_el, "text")
        if sel:
            result.selectors["intro"] = sel

    # 最新章节
    for label in FIELD_LABELS["last_chapter"]:
        for el in item.find_all(["p", "div", "span", "li", "a"]):
            text = clean_text(el.get_text(" "))
            if label in text and len(text) < 80:
                a = el.find("a")
                target = a if isinstance(a, Tag) else el
                result.last_chapter = clean_text(target.get_text(" "))
                sel = _relative_with_getter(page, item, target, "text")
                if sel:
                    result.selectors["lastChapter"] = sel
                break
        if result.last_chapter:
            break

    # 简介：只在有语义容器时使用；不要把整行文本当简介
    if not result.intro:
        result.selectors.pop("intro", None)
    return result


def _build_field_rule(
    field: str,
    items: list[BookListItem],
    selector_candidates: list[str],
    executor: RuleExecutor,
) -> FieldRule:
    best = FieldRule(field=field)
    for selector in dict.fromkeys(selector_candidates):
        if not selector:
            continue
        values: list[str] = []
        for item in items:
            try:
                got = executor.execute_on_element(item.element, selector)
            except Exception:  # noqa: BLE001
                got = []
            if got:
                values.append(got[0])
        if not values:
            continue
        coverage = len(values) / max(1, len(items))
        sample = values[:3]
        if field == "name" and any(len(v) > 60 for v in values):
            coverage *= 0.5
        if field == "coverUrl" and any(not v.startswith(("http", "/")) for v in values):
            coverage *= 0.5
        score = coverage * 100 - selector_complexity(selector)
        candidate = RuleCandidate(
            field=field,
            rule=selector,
            kind="css",
            score=round(score, 2),
            match_count=len(values),
            sample_values=sample,
            reasons=[f"列表项命中 {len(values)}/{len(items)}"],
        )
        if not best.candidates or score > best.candidates[0].score:
            best.rule = selector
            best.confidence = round(min(0.99, coverage), 2)
            best.verified_pages = 1 if coverage >= 0.8 else 0
            best.total_pages = 1
        best.candidates.append(candidate)
        best.candidates.sort(key=lambda c: c.score, reverse=True)
    return best


def extract_book_list(page: Page, *, min_items: int = 3) -> BookListResult:
    """从页面提取书籍列表。

    min_items=1 用于搜索结果页（只返回 1 本书也是有效结果）。
    """
    result = BookListResult()
    anchors: list[Tag] = []
    for a in page.soup.find_all("a", href=True):
        if not isinstance(a, Tag) or is_navigation_link(a):
            continue
        href = page.absolute(str(a.get("href", "")))
        text = clean_text(a.get_text())
        if looks_like_book_url(href, text):
            anchors.append(a)
    if not anchors:
        result.notes.append("未找到像小说详情页的链接（已排除页头与导航栏）")
        return result

    min_repeat = 2 if min_items <= 2 else 3
    groups: dict[int, tuple[Tag, list[Tag]]] = {}
    container_for_group: dict[int, Tag] = {}
    sibling_counts: dict = {}
    for a in anchors:
        container = _item_container_for(a, min_repeat=min_repeat, sibling_counts=sibling_counts)
        if container is None or container.parent is None:
            continue
        if is_navigation_container(container) or is_navigation_container(container.parent):
            continue
        key = id(container.parent)
        if key not in groups:
            groups[key] = (container.parent, [])
            container_for_group[key] = container
        groups[key][1].append(a)

    # P3-1：结构指纹聚类（对抗 Tailwind / 原子类跨卡片差异）
    fp_counts: dict = {}
    fp_groups: dict[tuple[int, str], tuple[Tag, Tag, list[Tag]]] = {}
    for a in anchors:
        container = _item_container_by_fingerprint(a, min_repeat=min_repeat, fp_counts=fp_counts)
        if container is None or container.parent is None:
            continue
        if is_navigation_container(container) or is_navigation_container(container.parent):
            continue
        fp_key = (id(container.parent), structural_fingerprint(container, max_depth=2))
        if fp_key not in fp_groups:
            fp_groups[fp_key] = (container.parent, container, [])
        fp_groups[fp_key][2].append(a)
    for (p_id, _), (parent_tag, tmpl_tag, fp_anchors) in fp_groups.items():
        if p_id not in groups or len(fp_anchors) > len(groups[p_id][1]):
            groups[p_id] = (parent_tag, fp_anchors)
            container_for_group[p_id] = tmpl_tag

    if not groups:
        # 只有 1-2 个结果时，回退：找每个书籍链接最近的信息容器（严禁选中页头/导航菜单块）
        fallback: dict[int, tuple[Tag, list[Tag], list[Tag]]] = {}
        for a in anchors:
            current: Tag | None = a
            for _ in range(5):
                if current is None or current.parent is None or not isinstance(current.parent, Tag):
                    break
                if (
                    current.name in ("div", "li", "article", "section", "tr")
                    and _is_rich_container(current)
                    and not is_navigation_container(current)
                    and not is_navigation_container(current.parent)
                    and not _looks_like_nav_block(current)
                ):
                    parent = current.parent
                    key = id(parent)
                    if key not in fallback:
                        fallback[key] = (parent, [], [])
                    fallback[key][1].append(current)
                    fallback[key][2].append(a)
                    break
                current = current.parent
        if fallback:
            key = max(fallback, key=lambda k: len(fallback[k][1]))
            parent, templates, group_anchors = fallback[key]
            groups[key] = (parent, group_anchors)
            container_for_group[key] = templates[0]

    scored: list[tuple[float, int]] = []
    for key, (parent, group_anchors) in groups.items():
        template = container_for_group[key]
        item_count = len(parent.find_all(template.name, recursive=False)) if parent else 0
        rich = sum(1 for a in group_anchors if clean_text(a.get_text()))
        text_len = sum(len(clean_text(a.get_text())) for a in group_anchors)
        if item_count < max(1, min_items):
            continue
        score = item_count * 10 + rich * 2 + min(text_len / 10, 30)
        scored.append((score, key))
    if not scored:
        result.notes.append("链接未形成重复的列表结构")
        return result

    scored.sort(reverse=True)
    _, best_key = scored[0]
    parent = groups[best_key][0]
    template_item = container_for_group[best_key]

    # 容器选择器
    result.container = parent
    result.container_selector = unique_selector(page.soup, parent)
    # 仅保留所有同构兄弟共有的第一个稳定（非原子）class，避免卡片间差异 class 或原子类漏匹配
    siblings_same_tag = [s for s in parent.find_all(template_item.name, recursive=False) if isinstance(s, Tag)]
    stable_classes = [c for c in (template_item.get("class") or []) if is_stable_class(c)]
    shared_stable = [
        c
        for c in stable_classes
        if siblings_same_tag and all(c in (s.get("class") or []) for s in siblings_same_tag)
    ]
    item_sel = template_item.name + ("." + css_escape(shared_stable[0]) if shared_stable else "")
    if not result.container_selector:
        parent_stable = [c for c in (parent.get("class") or []) if is_stable_class(c)]
        result.container_selector = parent.name + (
            "." + css_escape(parent_stable[0]) if parent_stable else ""
        )
    # 表格型搜索结果通常第一行是表头，用相邻兄弟选择器排除表头（caption 也可能是 first-child）
    if parent.name == "table" and parent.find("th") is not None and item_sel == "tr":
        item_sel = "tr + tr"
        result.notes.append("表格列表检测到表头，bookList 已排除表头行")
    result.item_selector = f"{result.container_selector} > {item_sel}"
    try:
        n = len(page.soup.select(result.item_selector))
    except Exception:  # noqa: BLE001
        n = 0
    if n == 0:
        result.item_selector = f"{result.container_selector} {item_sel}"
        try:
            n = len(page.soup.select(result.item_selector))
        except Exception:  # noqa: BLE001
            n = 0

    # 提取每个列表项
    seen_urls: set[str] = set()
    for item_el in parent.select(item_sel):
        if not isinstance(item_el, Tag):
            continue
        item_anchors = [
            a
            for a in item_el.find_all("a", href=True)
            if isinstance(a, Tag)
            and not is_navigation_link(a)
            and looks_like_book_url(page.absolute(str(a.get("href", ""))), clean_text(a.get_text()))
        ]
        info = _extract_item(item_el, page, item_anchors)
        if not info.name or not info.url:
            continue
        if info.url in seen_urls:
            continue
        seen_urls.add(info.url)
        result.items.append(info)

    # 表格列映射（文章名称/作者/最新章节等）
    _apply_table_columns(page, parent, result)

    executor = RuleExecutor(page.html, page.url)
    for field_name in ("name", "author", "intro", "kind", "coverUrl", "lastChapter", "bookUrl"):
        selectors = [item.selectors.get(field_name, "") for item in result.items]
        rule = _build_field_rule(field_name, result.items, selectors, executor)
        # 用列表项的通用选择器兜底：取出现次数最多的相对选择器
        if not rule.rule and selectors:
            common = common_selector(s for s in selectors if s)
            if common:
                rule.rule = common
                rule.confidence = 0.3
                rule.note = "仅在部分列表项命中，置信度较低"
        result.fields[field_name] = rule

    if len(result.items) < 3:
        result.notes.append("列表项识别不足 3 个，规则可靠性低")
    return result


_CHROME_ROLES = {"navigation", "banner", "contentinfo"}
_NAV_ATTR_RE = re.compile(
    r"(?:^|[\s_-])(nav|navbar|topnav|subnav|mainnav|sitenav|navigation|menu|menubar|topbar|breadcrumb|crumb|pagination|pager|copyright)(?:$|[\s_-])",
    re.I,
)
_SITE_HEADER_FOOTER_RE = re.compile(r"(?:^|[\s_-])(header|footer)(?:$|[\s_-])", re.I)
_CARD_HEADER_FOOTER_RE = re.compile(
    r"(?:^|[\s_-])(card|item|book|novel|post|entry|article|panel|box|media|product|result)[-_](header|footer)(?:$|[\s_-])",
    re.I,
)


def _is_chrome_element(tag: Tag) -> bool:
    """判断节点本身是否为全站页头、导航栏、面包屑、分页条或页脚。"""
    if tag.name in ("html", "body", "[document]"):
        return False
    if tag.name == "nav":
        return True
    role = str(tag.get("role") or "").strip().lower()
    if role in _CHROME_ROLES:
        return True
    in_card_container = any(
        isinstance(p, Tag) and p.name in ("article", "li")
        for p in tag.parents
    )
    if tag.name in ("header", "footer"):
        return not in_card_container
    tokens = [str(c) for c in (tag.get("class") or []) if c]
    tag_id = str(tag.get("id") or "").strip()
    if tag_id:
        tokens.append(tag_id)
    if not tokens:
        return False
    for token in tokens:
        if _NAV_ATTR_RE.search(token):
            return True
    for token in tokens:
        if _SITE_HEADER_FOOTER_RE.search(token) and not _CARD_HEADER_FOOTER_RE.search(token):
            if not in_card_container and tag.find("main") is None:
                return True
    return False


def is_navigation_container(tag: Tag) -> bool:
    if _is_chrome_element(tag):
        return True
    for parent in tag.parents:
        if isinstance(parent, Tag) and _is_chrome_element(parent):
            return True
    return False


def is_navigation_link(anchor: Tag) -> bool:
    return is_navigation_container(anchor)


def _looks_like_nav_block(tag: Tag) -> bool:
    """兜底识别无导航类名但实际只包含一排菜单链接的块，防止单条回退误选。"""
    if is_navigation_container(tag):
        return True
    if tag.find("img") is not None:
        return False
    text = clean_text(tag.get_text(" "))
    if any(label in text for label in ("作者", "分类", "最新章节", "简介", "字数", "状态", "连载", "完结", "完本")):
        return False
    links = tag.find_all("a", href=True)
    if len(links) >= 4 and link_density(tag) >= 0.7:
        return True
    lis = [li for li in tag.find_all("li") if li.find("a", href=True) is not None]
    if len(lis) >= 3 and link_density(tag) >= 0.7:
        return True
    return False


def extract_simple_book_links(page: Page) -> list[tuple[str, str]]:
    """不依赖列表结构，提取书名 -> URL（用于详情页样本发现）。"""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for a in page.soup.find_all("a", href=True):
        if not isinstance(a, Tag) or is_navigation_link(a):
            continue
        url = page.absolute(str(a.get("href", "")))
        text = clean_text(a.get_text())
        if not looks_like_book_url(url, text) or url in seen:
            continue
        seen.add(url)
        out.append((text, url))
    return out
