"""通用字段定位工具：按中文标签、class 语义、文本特征寻找元素。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from bs4 import Tag

from app.analyzer.page import Page, clean_text

_LABEL_RE = re.compile(
    r"^\s*(作者|作\s*者|分类|类\s*别|类型|状态|字数|最新章节|最新章|更新时间|简介|内容简介|"
    r"书名|小说名|来源|进度)\s*[:：]\s*(.*)$"
)

NOISE_PATTERNS = (
    "首页",
    "排行榜",
    "分类",
    "登录",
    "注册",
    "书架",
    "加入书签",
    "上一章",
    "下一章",
    "返回目录",
    "目录",
    "下载APP",
    "请记住本站",
    "广告",
    "友情链接",
    "版权所有",
    "举报",
    "手机版",
    "电脑版",
)

FIELD_LABELS = {
    "name": ("书名", "小说名", "作品名"),
    "author": ("作者",),
    "kind": ("分类", "类别", "类型"),
    "status": ("状态", "进度"),
    "word_count": ("字数", "总字数"),
    "last_chapter": ("最新章节", "最新章", "最近更新"),
    "update_time": ("更新时间", "更新日期", "最后更新"),
    "intro": ("简介", "内容简介", "作品简介"),
}


def is_noise_text(text: str) -> bool:
    text = clean_text(text)
    if not text:
        return True
    if len(text) > 400:
        return False
    return any(p == text or p in text for p in NOISE_PATTERNS) and len(text) <= 30


def _flex_label(label: str) -> str:
    """允许“作    者”这种中间带空格/全角空格的标签写法。"""
    return r"\s*".join(re.escape(ch) for ch in label)


def _label_pattern(labels: tuple[str, ...]) -> str:
    return r"(?:" + "|".join(_flex_label(label) for label in labels) + r")"


def label_value(page: Page, labels: tuple[str, ...], *, root: Tag | None = None) -> tuple[str, Tag | None]:
    """在页面（或 root 内）查找“作者：xxx”这类标签值。

    返回 (值, 包含该标签的最内层元素)。找不到返回 ("", None)。
    优先返回标签后面的 <a> 元素（例如“作者：<a>张三</a>”），
    这样生成的规则可以精确定位作者链接而不是整个信息块。
    """
    scope = root if root is not None else page.soup
    pattern = re.compile(r"^\s*" + _label_pattern(labels) + r"\s*[:：]\s*(.+)$")
    best: tuple[int, str, Tag | None] = (10**9, "", None)
    for el in scope.find_all(["p", "div", "span", "li", "td", "dd", "em", "strong", "a", "h3"]):
        if not isinstance(el, Tag):
            continue
        full = clean_text(el.get_text(" "))
        if len(full) > 160:
            continue
        m = pattern.match(full)
        if not m:
            continue
        value = clean_text(m.group(1))
        anchor = el.find("a", href=True)
        if isinstance(anchor, Tag):
            anchor_text = clean_text(anchor.get_text())
            if anchor_text and anchor_text in value and not is_noise_text(anchor_text):
                value = anchor_text
                el = anchor
        if len(full) < best[0]:
            best = (len(full), value, el)
    if best[1]:
        return best[1], best[2]

    # 兜底：标签与值分在不同文本节点（“作者：”后面直接跟文本）
    for el in scope.find_all(["p", "div", "li", "td", "dd"]):
        text = clean_text(el.get_text(" "))
        if len(text) > 120:
            continue
        m = pattern.match(text)
        if m:
            return clean_text(m.group(1)), el
    return "", None


def label_text_in(el: Tag, labels: tuple[str, ...]) -> tuple[str, str]:
    """在元素文本里查找标签，返回 (值, 带标签的原始文本)。

    例如 ``作者：林墨`` -> ``("林墨", "作者：林墨")``。
    用于生成 ``##作者[:：]`` 这样的替换规则。
    """
    text = clean_text(el.get_text(" "))
    pattern = re.compile(r"(?:" + "|".join(labels) + r")\s*[:：]\s*([^\s|/·]+(?:[^\s|/·]{0,20}))")
    m = pattern.search(text)
    if m:
        return clean_text(m.group(1)), clean_text(m.group(0))
    return "", ""


def text_blocks(page: Page, *, root: Tag | None = None) -> list[Tag]:
    """所有可能承载正文/简介的块级元素。"""
    tags: list[Tag] = []
    scope = root if root is not None else page.soup
    if root is not None and root.name in {'div', 'article', 'section', 'td', 'main'}:
        tags.append(root)
    for el in scope.find_all(["div", "article", "section", "td", "main"]):
        if isinstance(el, Tag):
            tags.append(el)
    return tags


def find_intro(page: Page, *, root: Tag | None = None) -> tuple[str, Tag | None]:
    """寻找小说简介：优先语义 class，其次“简介：”标签，最后最长文本块。"""
    scope = root if root is not None else page.soup
    semantic = scope.select(
        ".intro, .book-intro, .bookintro, #intro, #book-intro, .description, .desc, "
        ".book-desc, .summary, .book-summary, .abstract"
    )
    best: tuple[int, str, Tag | None] = (0, "", None)
    for el in semantic:
        text = clean_text(el.get_text(" "))
        text = re.sub(r"^(?:内容)?简介\s*[:：]\s*", "", text)
        if len(text) > best[0]:
            best = (len(text), text, el)
    if best[0] >= 20:
        return best[1], best[2]

    value, el = label_value(page, FIELD_LABELS["intro"], root=root)
    if len(value) >= 20:
        return value, el

    # 最长且链接密度低的块
    for el in text_blocks(page, root=root):
        text = clean_text(el.get_text(" "))
        if 30 <= len(text) <= 1200:
            link_len = sum(len(clean_text(a.get_text())) for a in el.find_all("a"))
            if link_len / max(1, len(text)) < 0.1 and len(text) > best[0] and el is not page.soup:
                best = (len(text), text, el)
    if best[0] >= 30:
        text = re.sub(r"^(?:内容)?简介\s*[:：]\s*", "", best[1])
        return text, best[2]
    return "", None


def find_cover(page: Page, *, root: Tag | None = None) -> tuple[str, Tag | None]:
    """寻找封面图：语义 class、og:image、详情区域内 img。"""
    og = page.meta(property_name="og:image") if root is None else ''
    scope = root if root is not None else page.soup
    imgs = [img for img in scope.find_all("img") if isinstance(img, Tag)]
    best: tuple[int, str, Tag | None] = (0, "", None)
    for img in imgs:
        src = str(img.get("src") or img.get("data-src") or img.get("data-original") or "").strip()
        if not src or src.startswith("data:"):
            continue
        alt = str(img.get("alt") or "")
        classes = " ".join(img.get("class") or [])
        score = 0
        if any(k in classes.lower() for k in ("cover", "book", "pic", "poster")):
            score += 5
        if alt:
            score += 2
        if any(k in src.lower() for k in ("cover", "book", "jpg", "jpeg", "png", "webp")):
            score += 2
        if img.find_parent(["a", "div"]) is not None:
            score += 1
        width = str(img.get("width") or "")
        if width.isdigit() and int(width) < 60:
            score -= 3
        if score > best[0]:
            best = (score, page.absolute(src), img)
    if og and best[0] < 5:
        return og, None
    return best[1], best[2]


_META_FIELD_SPECS: dict[str, tuple[str, ...]] = {
    "name": ("og:novel:book_name", "og:novel:title", "og:title"),
    "author": ("og:novel:author", "book:author", "author"),
    "kind": ("og:novel:category", "og:novel:type"),
    "status": ("og:novel:status",),
    "toc_url": ("og:novel:read_url",),
    "last_chapter": ("og:novel:latest_chapter_name", "og:novel:lastest_chapter_name"),
    "update_time": ("og:novel:update_time",),
    "intro": ("og:description", "description"),
    "cover_url": ("og:image",),
}
_LOGO_CHROME_RE = re.compile(
    r"(?:^|[\s_-])(logo|brand|site-name|sitename|topbar|top-bar|navbar|header)(?:$|[\s_-])",
    re.I,
)
_WS_NORM_RE = re.compile(r"[\s\u3000]+")


def _norm_cmp(value: str) -> str:
    return _WS_NORM_RE.sub("", value or "").strip().lower()


def _is_logo_or_site_heading(tag: Tag, page: Page) -> bool:
    """判断标题节点是否明显是页头/站名 LOGO（例如 <h1 class='logo'><a href='/'>站名</a></h1>）。"""
    for node in (tag, *list(tag.parents)[:3]):
        if not isinstance(node, Tag) or node.name in ("html", "body", "[document]"):
            continue
        if node.name in ("header", "nav"):
            return True
        attrs = " ".join(node.get("class") or []) + " " + str(node.get("id") or "")
        if _LOGO_CHROME_RE.search(attrs):
            return True
    anchor = tag.find("a", href=True)
    if isinstance(anchor, Tag):
        href = str(anchor.get("href", "")).strip()
        abs_url = page.absolute(href)
        if href in ("/", "/index.html", "/index.htm", "./") or (
            abs_url and urlsplit(abs_url).path in ("", "/", "/index.html", "/index.htm")
        ):
            return True
    return False


def _find_meta_with_rule(page: Page, keys: tuple[str, ...]) -> tuple[str, str]:
    """按优先级查找 <meta> 标签，返回 (值, 可导出的 Legado CSS 规则)。"""
    for key in keys:
        for attr in ("property", "name"):
            tag = page.soup.find("meta", attrs={attr: key})
            if not isinstance(tag, Tag):
                continue
            val = clean_text(str(tag.get("content", "")))
            if val:
                return val, f'meta[{attr}="{key}"]@content'
    return "", ""


def extract_structured_metadata(
    page: Page,
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """提取页面结构化元数据：
    - meta_values / meta_rules：可直接导出为 Legado 原生 meta[...]@content 规则；
    - json_ld_anchors：仅作分析期高置信真值锚点，不直接导出为 @js 规则。
    """
    meta_values: dict[str, str] = {}
    meta_rules: dict[str, str] = {}
    for field_name, keys in _META_FIELD_SPECS.items():
        val, rule = _find_meta_with_rule(page, keys)
        if not val:
            continue
        if field_name in ("cover_url", "toc_url"):
            val = page.absolute(val) or val
        meta_values[field_name] = val
        meta_rules[field_name] = rule

    json_ld_anchors: dict[str, str] = {}
    for data in page.json_ld():
        if not isinstance(data, dict):
            continue
        dtype = str(data.get("@type") or "").lower()
        if dtype and not any(k in dtype for k in ("book", "creativework", "novel", "article")):
            continue
        if not json_ld_anchors.get("name") and isinstance(data.get("name"), str):
            json_ld_anchors["name"] = clean_text(data["name"])
        author = data.get("author")
        if not json_ld_anchors.get("author"):
            if isinstance(author, dict) and isinstance(author.get("name"), str):
                json_ld_anchors["author"] = clean_text(author["name"])
            elif isinstance(author, str) and author.strip():
                json_ld_anchors["author"] = clean_text(author)
            elif isinstance(author, list) and author:
                first_author = author[0]
                if isinstance(first_author, dict) and isinstance(first_author.get("name"), str):
                    json_ld_anchors["author"] = clean_text(first_author["name"])
        if not json_ld_anchors.get("intro") and isinstance(data.get("description"), str):
            json_ld_anchors["intro"] = clean_text(data["description"])
        if not json_ld_anchors.get("cover_url"):
            image = data.get("image")
            if isinstance(image, str) and image.strip():
                json_ld_anchors["cover_url"] = page.absolute(image)
            elif isinstance(image, dict) and isinstance(image.get("url"), str):
                json_ld_anchors["cover_url"] = page.absolute(image["url"])
        if not json_ld_anchors.get("kind") and isinstance(data.get("genre"), str):
            json_ld_anchors["kind"] = clean_text(data["genre"])
    return meta_values, meta_rules, json_ld_anchors


def _find_dom_by_anchor(page: Page, anchor_value: str) -> Tag | None:
    """用真值锚点反查页面可见 DOM 中文本精确匹配的最内层元素，便于导出原生 CSS 规则。"""
    target = _norm_cmp(anchor_value)
    if not target or len(target) < 2:
        return None
    best: tuple[int, Tag | None] = (10**9, None)
    for el in page.soup.find_all(["h1", "h2", "h3", "span", "p", "div", "a", "em", "strong", "dd", "li"]):
        if not isinstance(el, Tag):
            continue
        if any(isinstance(p, Tag) and p.name in ("head", "script", "style", "nav", "header", "footer") for p in el.parents):
            continue
        text = clean_text(el.get_text(" "))
        if not text or len(text) > max(120, len(anchor_value) + 20):
            continue
        if _norm_cmp(text) == target:
            depth_cost = len(el.find_all(True)) * 10 + len(text)
            if depth_cost < best[0]:
                best = (depth_cost, el)
    return best[1]


def find_title(page: Page, *, root: Tag | None = None) -> tuple[str, Tag | None]:
    scope = root if root is not None else page.soup
    fallback_logo: tuple[str, Tag | None] = ("", None)
    for selector in ("h1", ".book-name", ".book-title", "#bookname", ".bookname", "h2"):
        for el in scope.select(selector):
            text = clean_text(el.get_text(" "))
            if not (1 <= len(text) <= 80):
                continue
            if root is None and _is_logo_or_site_heading(el, page):
                if not fallback_logo[0]:
                    fallback_logo = (text, el)
                continue
            return text, el
    if root is None:
        for key in ("og:novel:book_name", "og:novel:title", "og:title"):
            og = page.meta(property_name=key) or page.meta(name=key)
            if og and 1 <= len(og) <= 80:
                return og, None
    if fallback_logo[0]:
        return fallback_logo
    return "", None


def find_toc_link(page: Page, *, root: Tag | None = None) -> tuple[str, Tag | None]:
    """寻找“查看完整目录/章节目录”链接。"""
    scope = root if root is not None else page.soup
    preferred = ("目录", "章节目录", "查看目录", "全部章节", "章节列表", "开始阅读")
    for a in scope.find_all("a", href=True):
        text = clean_text(a.get_text())
        href = str(a.get("href", ""))
        classes = " ".join(a.get("class") or []).lower()
        if any(p in text for p in preferred) or "toc" in href.lower() or "catalog" in classes:
            url = page.absolute(href)
            if url:
                return url, a
    return "", None


def find_labeled_anchor(page: Page, labels: tuple[str, ...], *, root: Tag | None = None) -> tuple[str, Tag | None]:
    """找到“最新章节：<a>”里的 a 元素与文本。"""
    scope = root if root is not None else page.soup
    pattern = re.compile(_label_pattern(labels))
    best: tuple[int, str, Tag | None] = (10**9, "", None)
    for el in scope.find_all(["p", "div", "li", "span", "dd", "td"]):
        if not isinstance(el, Tag):
            continue
        text = clean_text(el.get_text(" "))
        if len(text) > 150 or not pattern.search(text):
            continue
        anchor = el.find("a", href=True)
        if isinstance(anchor, Tag):
            anchor_text = clean_text(anchor.get_text())
            if anchor_text and not is_noise_text(anchor_text):
                if len(text) < best[0]:
                    best = (len(text), anchor_text, anchor)
                continue
        value, _ = label_value(page, labels, root=el)
        if value and len(text) < best[0]:
            best = (len(text), value, el)
    return best[1], best[2]


@dataclass
class DetailFields:
    name: str = ""
    author: str = ""
    intro: str = ""
    kind: str = ""
    status: str = ""
    word_count: str = ""
    last_chapter: str = ""
    update_time: str = ""
    cover_url: str = ""
    toc_url: str = ""
    name_el: Tag | None = None
    author_el: Tag | None = None
    intro_el: Tag | None = None
    kind_el: Tag | None = None
    word_count_el: Tag | None = None
    last_chapter_el: Tag | None = None
    cover_el: Tag | None = None
    toc_el: Tag | None = None
    meta_values: dict[str, str] = field(default_factory=dict)
    meta_rules: dict[str, str] = field(default_factory=dict)
    anchor_values: dict[str, str] = field(default_factory=dict)
    meta_conflicts: list[str] = field(default_factory=list)


def extract_detail_fields(page: Page) -> DetailFields:
    fields = DetailFields()
    fields.name, fields.name_el = find_title(page)
    fields.author, fields.author_el = label_value(page, FIELD_LABELS["author"])
    fields.kind, fields.kind_el = label_value(page, FIELD_LABELS["kind"])
    fields.status, _ = label_value(page, FIELD_LABELS["status"])
    fields.word_count, fields.word_count_el = label_value(page, FIELD_LABELS["word_count"])
    fields.intro, fields.intro_el = find_intro(page)
    fields.cover_url, fields.cover_el = find_cover(page)
    fields.toc_url, fields.toc_el = find_toc_link(page)
    last_text, last_el = find_labeled_anchor(page, FIELD_LABELS["last_chapter"])
    fields.last_chapter = last_text
    fields.last_chapter_el = last_el
    fields.update_time, _ = label_value(page, FIELD_LABELS["update_time"])

    meta_values, meta_rules, json_ld_anchors = extract_structured_metadata(page)
    fields.meta_values = meta_values
    fields.meta_rules = meta_rules

    # 真值锚点汇总：og:novel 专用标签优先，其次 JSON-LD（JSON-LD 不直接导出 @js，仅做锚点与 DOM 映射）
    anchors: dict[str, str] = dict(json_ld_anchors)
    for k, v in meta_values.items():
        if k in ("name", "author", "kind", "status", "toc_url", "last_chapter", "intro", "cover_url"):
            rule = meta_rules.get(k, "")
            if "og:novel:" in rule or not anchors.get(k):
                anchors[k] = v
    fields.anchor_values = anchors

    # 1. DOM 与可导出 Meta 冲突记录（不盲目覆盖，交给后续跨页验证与双书 Diff 裁决）
    for attr_name in ("name", "author", "kind"):
        dom_val = getattr(fields, attr_name)
        meta_val = meta_values.get(attr_name, "")
        if dom_val and meta_val:
            dn, mn = _norm_cmp(dom_val), _norm_cmp(meta_val)
            if dn and mn and dn != mn and dn not in mn and mn not in dn:
                fields.meta_conflicts.append(
                    f"META_CONFLICT:{attr_name}(dom={dom_val[:30]}, meta={meta_val[:30]})"
                )

    # 2. 缺失字段用结构化元数据补全，并尝试用真值锚点反查可见 DOM 元素（保持纯 CSS/Meta 规则）
    el_map = {
        "name": "name_el",
        "author": "author_el",
        "kind": "kind_el",
        "intro": "intro_el",
        "last_chapter": "last_chapter_el",
    }
    for attr_name in ("name", "author", "kind", "status", "intro", "cover_url", "toc_url", "last_chapter", "update_time"):
        current_val = getattr(fields, attr_name)
        if not current_val:
            fill_val = meta_values.get(attr_name) or json_ld_anchors.get(attr_name) or ""
            if fill_val:
                setattr(fields, attr_name, fill_val)
        el_attr = el_map.get(attr_name)
        if el_attr and getattr(fields, el_attr) is None:
            anchor_val = getattr(fields, attr_name) or anchors.get(attr_name, "")
            if anchor_val:
                matched_el = _find_dom_by_anchor(page, anchor_val)
                if matched_el is not None:
                    setattr(fields, el_attr, matched_el)
    return fields
