"""页面类型自动识别：首页 / 分类 / 搜索 / 详情 / 目录 / 正文。

不是根据 URL 猜，而是综合：URL 特征 + 搜索表单 + 书籍链接数量 + 章节链接数量
+ 正文文本密度 + 中文标签（作者/简介/目录）。
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

from bs4 import Tag

from app.analyzer.listparse import looks_like_book_url
from app.analyzer.page import Page, clean_text, is_chapter_title
from app.models.schemas import PageType, PageTypeGuess

_SEARCH_KEYS = {"q", "key", "keyword", "searchkey", "wd", "query", "searchword", "k", "word"}
_NAV_TEXTS = {"首页", "排行榜", "分类", "书架", "登录", "注册", "完本", "全本"}


def search_forms(page: Page) -> list[Tag]:
    """页面中的搜索表单候选。"""
    forms: list[Tag] = []
    for form in page.soup.find_all("form"):
        if not isinstance(form, Tag):
            continue
        inputs = form.find_all("input")
        text_inputs = [
            i
            for i in inputs
            if str(i.get("type", "text")).lower() in ("text", "search", "")
        ]
        if not text_inputs:
            continue
        if any(
            str(i.get("name", "")).lower() in _SEARCH_KEYS
            or "search" in str(i.get("name", "")).lower()
            or "关键词" in str(i.get("placeholder", ""))
            for i in text_inputs
        ) or len(forms) == 0:
            forms.append(form)
    return forms


def _count_book_links(page: Page) -> int:
    count = 0
    for a in page.soup.find_all("a", href=True):
        if not isinstance(a, Tag):
            continue
        url = page.absolute(str(a.get("href", "")))
        text = clean_text(a.get_text())
        if looks_like_book_url(url, text):
            count += 1
    return count


def _count_chapter_links(page: Page) -> int:
    count = 0
    for a in page.soup.find_all("a", href=True):
        if not isinstance(a, Tag):
            continue
        text = clean_text(a.get_text())
        if is_chapter_title(text):
            count += 1
    return count


def _has_detail_markers(page: Page) -> bool:
    text = clean_text(page.soup.get_text(" "))[:3000]
    has_author = bool(re.search(r"作\s*者\s*[:：]", text))
    has_intro = any(k in text for k in ("简介", "内容介绍", "作品介绍"))
    return has_author or has_intro


def _content_like_score(page: Page) -> float:
    best = 0.0
    for el in page.soup.find_all(["div", "article", "section"]):
        text = clean_text(el.get_text(" "))
        if len(text) < 300:
            continue
        links = sum(len(clean_text(a.get_text())) for a in el.find_all("a"))
        link_ratio = links / max(1, len(text))
        if link_ratio > 0.4:
            continue
        paras = len([p for p in el.find_all("p") if len(clean_text(p.get_text())) > 10])
        score = len(text) * (1 - link_ratio) + paras * 30
        best = max(best, score)
    return best


def guess_page_type(page: Page, url: str | None = None) -> PageTypeGuess:
    url = url or page.url
    parts = urlsplit(url)
    path = parts.path.lower()
    query = parse_qs(parts.query)
    text = clean_text(page.soup.get_text(" "))[:4000]
    book_links = _count_book_links(page)
    chapter_links = _count_chapter_links(page)
    forms = search_forms(page)
    detail_markers = _has_detail_markers(page)
    content_score = _content_like_score(page)

    scores: dict[PageType, float] = {
        "homepage": 0.0,
        "category": 0.0,
        "search": 0.0,
        "book_detail": 0.0,
        "toc": 0.0,
        "chapter": 0.0,
        "ranking": 0.0,
        "unknown": 0.0,
    }
    reasons: list[str] = []

    # 搜索页
    if forms:
        scores["search"] += 15
    if any(k.lower() in _SEARCH_KEYS for k in query):
        scores["search"] += 35
        reasons.append("URL 带有搜索参数")
    if any(k in path for k in ("/search", "/so/", "/s/", "search.php")):
        scores["search"] += 30
    if query and ("搜索" in text[:200] or "的结果" in text[:500]):
        scores["search"] += 20

    # 首页 / 分类 / 排行榜
    if path in ("", "/", "/index.html", "/index.htm"):
        scores["homepage"] += 45
        reasons.append("URL 是站点根路径")
    if book_links >= 3:
        scores["homepage"] += min(30, book_links * 2)
        scores["category"] += min(35, book_links * 2)
        scores["ranking"] += min(25, book_links)
    # 一个页面同时出现很多书籍链接时，更像首页/列表页而不是详情页
    if book_links >= 5:
        scores["homepage"] += 35
        scores["book_detail"] -= 25
    if any(k in path for k in ("category", "class", "sort", "fenlei")):
        scores["category"] += 45
        reasons.append("URL 含分类路径")
    if any(k in path for k in ("rank", "top", "paihang", "hot")):
        scores["ranking"] += 45
        reasons.append("URL 含排行榜路径")
    if any(word in text[:500] for word in ("排行榜", "热门小说", "最近更新")):
        scores["ranking"] += 15
    for nav in page.soup.find_all("a"):
        if isinstance(nav, Tag) and clean_text(nav.get_text()) in _NAV_TEXTS:
            scores["homepage"] += 8
            break

    # 目录页
    if chapter_links >= 3:
        scores["toc"] += min(80, chapter_links * 8)
        reasons.append(f"检测到 {chapter_links} 个章节链接")
    if any(k in path for k in ("/toc", "catalog", "mulu", "/list")):
        scores["toc"] += 55
        scores["book_detail"] -= 25
    if "目录" in text[:1000] or "章节列表" in text[:1000]:
        scores["toc"] += 20

    # 详情页
    if detail_markers:
        scores["book_detail"] += 40
        reasons.append("页面包含作者/简介等详情字段")
    for h1 in page.soup.find_all("h1")[:2]:
        title = clean_text(h1.get_text())
        if title and not is_chapter_title(title):
            scores["book_detail"] += 20
    if 2 <= book_links <= 15 and chapter_links <= 3:
        scores["book_detail"] += 15
    if any(k in path for k in ("/book/", "/novel/", "/xiaoshuo/")):
        scores["book_detail"] += 15

    # 正文页
    if content_score >= 600:
        scores["chapter"] += min(60, content_score / 40)
        reasons.append("检测到高文本密度正文区域")
    if content_score >= 1200 and chapter_links <= 3:
        scores["chapter"] += 20
    if any(k in path for k in ("/chapter", "/read", "content")):
        scores["chapter"] += 15
    if chapter_links and chapter_links <= 3:
        scores["chapter"] += 5

    # 冲突消解
    if forms and book_links >= 3:
        scores["search"] += 10
    if detail_markers and content_score > 1500 and chapter_links >= 5:
        # 详情+目录同页
        scores["toc"] += 10

    page_type: PageType = max(scores, key=lambda k: scores[k])
    best = scores[page_type]
    if best <= 0:
        return PageTypeGuess(url=url, page_type="unknown", confidence=0.0, reasons=["没有足够特征"])
    total = sum(v for v in scores.values() if v > 0) or 1
    confidence = round(min(0.95, best / max(total, 1) + 0.2), 2)
    if not reasons:
        reasons.append(f"综合特征得分最高: {page_type}")
    return PageTypeGuess(
        url=url, page_type=page_type, confidence=confidence, reasons=reasons[:5]
    )
