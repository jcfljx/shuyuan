"""HTML 页面包装：统一的链接、文本、结构访问接口。

分析器不直接依赖 BeautifulSoup 的细节，方便以后替换解析器。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString

_WS_RE = re.compile(r"[\s\u3000]+")
_CHAPTER_HINT_RE = re.compile(
    r"第\s*[0-9一二三四五六七八九十百千万零两]+\s*[章节回卷集部篇]|序章|楔子|番外|尾声|后记"
)


def clean_text(value: str, *, keep_newlines: bool = False) -> str:
    value = (value or "").replace("\u3000", " ").replace("\xa0", " ")
    if keep_newlines:
        lines = [_WS_RE.sub(" ", line).strip() for line in value.splitlines()]
        return "\n".join(line for line in lines if line)
    return _WS_RE.sub(" ", value).strip()


def is_chapter_title(text: str) -> bool:
    return bool(_CHAPTER_HINT_RE.search(text or ""))


def chapter_titles_match(expected: str, actual: str) -> bool:
    def normalize(value):
        value = re.sub(r'[（(\[]\s*\d+\s*/\s*\d+\s*[）)\]]\s*$', '', value or '')
        return re.sub(r'[\W_]+', '', value, flags=re.UNICODE)
    expected, actual = normalize(expected), normalize(actual)
    if expected == actual:
        return bool(expected)
    prefix = r'^第[0-9一二三四五六七八九十百千万零两]+[章节回卷]'
    short_expected, short_actual = re.sub(prefix, '', expected), re.sub(prefix, '', actual)
    return len(short_expected) >= 2 and short_expected == short_actual


def link_density(tag: Tag) -> float:
    text_len = len(clean_text(tag.get_text()))
    if text_len == 0:
        return 1.0
    link_len = sum(len(clean_text(a.get_text())) for a in tag.find_all("a"))
    return link_len / text_len


@dataclass
class LinkInfo:
    text: str
    href: str
    absolute: str
    tag: Tag

    @property
    def is_http(self) -> bool:
        return self.absolute.startswith(("http://", "https://"))


class Page:
    """一个已解码的 HTML 页面。"""

    def __init__(self, html: str, url: str, *, encoding: str = "utf-8"):
        self.url = url
        self.encoding = encoding
        self.html = html or ""
        self.soup = BeautifulSoup(self.html, "lxml")
        self.title = clean_text(self.soup.title.get_text()) if self.soup.title else ""

    # ------------------------------------------------------------------
    def select(self, selector: str) -> list[Tag]:
        try:
            return [t for t in self.soup.select(selector) if isinstance(t, Tag)]
        except Exception:  # noqa: BLE001 - 非法选择器不应崩溃
            return []

    def text_of(self, tag: Tag | None) -> str:
        return clean_text(tag.get_text(" ")) if isinstance(tag, Tag) else ""

    def absolute(self, href: str) -> str:
        if not href:
            return ""
        href = href.strip()
        if href.startswith(("javascript:", "mailto:", "tel:")) or (href.startswith('#') and not href.startswith(('#/', '#!/'))):
            return ""
        try:
            return urljoin(self.url, href)
        except ValueError:
            return ""

    def links(self, *, same_host: bool = True) -> list[LinkInfo]:
        host = urlsplit(self.url).netloc.lower()
        out: list[LinkInfo] = []
        seen: set[str] = set()
        for a in self.soup.find_all("a", href=True):
            if not isinstance(a, Tag):
                continue
            text = clean_text(a.get_text())
            absolute = self.absolute(str(a.get("href", "")))
            if not absolute or absolute in seen:
                continue
            if same_host and urlsplit(absolute).netloc.lower() != host:
                continue
            seen.add(absolute)
            out.append(LinkInfo(text=text, href=str(a.get("href", "")), absolute=absolute, tag=a))
        return out

    def meta(self, *, property_name: str = "", name: str = "") -> str:
        attrs = {}
        if property_name:
            attrs["property"] = property_name
        if name:
            attrs["name"] = name
        tag = self.soup.find("meta", attrs=attrs)
        if isinstance(tag, Tag):
            return clean_text(str(tag.get("content", "")))
        return ""

    def title_candidates(self) -> list[str]:
        """返回页面标题候选（h1、og:title、title），已去重。"""
        candidates: list[str] = []
        for h1 in self.soup.find_all("h1")[:3]:
            text = self.text_of(h1)
            if text:
                candidates.append(text)
        og = self.meta(property_name="og:title")
        if og:
            candidates.append(og)
        if self.title:
            candidates.append(self.title)
            # 去掉 “_最新章节_网站名” 之类后缀
            for sep in ("_", " - ", "—", "|", "–"):
                if sep in self.title:
                    candidates.append(clean_text(self.title.split(sep)[0]))
        seen: set[str] = set()
        result = []
        for c in candidates:
            if c and c not in seen:
                seen.add(c)
                result.append(c)
        return result

    def body_text(self) -> str:
        for bad in self.soup(["script", "style", "noscript", "template"]):
            bad.decompose()
        return clean_text(self.soup.get_text("\n"), keep_newlines=True)

    def json_ld(self) -> list[dict]:
        import json

        out: list[dict] = []
        for script in self.soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
            raw = script.string or script.get_text()
            try:
                data = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                continue
            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict):
                    continue
                out.append(item)
                graph = item.get("@graph")
                if isinstance(graph, list):
                    out.extend(node for node in graph if isinstance(node, dict))
        return out

    def visible_text_len(self) -> int:
        return len(clean_text(self.soup.get_text()))

    def paragraph_count(self) -> int:
        return len([p for p in self.soup.find_all("p") if len(clean_text(p.get_text())) > 10])

    def text_node(self) -> str:
        return self.soup.get_text("\n")

    def is_empty_shell(self) -> bool:
        body = self.soup.body
        if body is None:
            return True
        text = clean_text(body.get_text())
        if len(text) > 120:
            return False
        return len(body.find_all("script")) >= 2 or body.find(id="app") is not None


def iter_text_nodes(tag: Tag, min_len: int = 1):
    """遍历直接文本节点（用于标签定位）。"""
    for child in tag.children:
        if isinstance(child, NavigableString):
            text = clean_text(str(child))
            if len(text) >= min_len:
                yield text
