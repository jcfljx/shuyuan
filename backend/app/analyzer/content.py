"""正文智能提取与净化。

算法结合：文本密度、链接密度、段落数、标点数量、语义 class、DOM 位置。
输出：正文容器选择器、标题选择器、段落列表、噪音选择器、下一页 URL。
无法提取时明确失败，绝不使用简介/导航文字冒充正文。
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlsplit

from bs4 import Tag

from app.analyzer.page import Page, clean_text, is_chapter_title, link_density
from app.analyzer.body_quality import listing_reason, page_listing_reason, navigation_shell
from app.rule_engine.css_selectors import css_escape, selector_complexity, unique_selector

_SEMANTIC_CONTAINER_RE = re.compile(
    r"(content|chapter|read|article|novel|text|bookcontent|book-content|reader|main)", re.I
)
_NOISE_CONTAINER_RE = re.compile(
    r"(^|[\s_-])(nav|menu|footer|header|sidebar|comment|comments|recommend|related|"
    r"advert|ads?|banner|toolbar|breadcrumb|pagination|page-nav|rank|copyright)([\s_-]|$)",
    re.I,
)
_NOISE_CLASS_RE = re.compile(
    r"(^|[-_])(ad|ads|advert|banner|recommend|related|tip|tips|notice|download|app|"
    r"toolbar|page-nav|nav|footer|header|copyright|watermark)([-_]|$)",
    re.I,
)
_NOISE_TEXT_PATTERNS = (
    re.compile(r"请记住本站[^\n]{0,40}"),
    re.compile(r"(本站|本书)域名[^\n]{0,40}"),
    re.compile(r"[^\n]{0,60}(?:最新域名|牢记[^\n]{0,10}域名|启用[^\n]{0,10}域名)[^\n]{0,100}"),
    re.compile(r"[^\n]{0,30}(?:最新|永久|本站|牢记)[^\n]{0,10}(?:域名|网址)[^\n]{0,60}"),
    re.compile(r"广告位[^\n]{0,60}"),
    re.compile(r"（?本章未完[，,]?\s*请?点击?下一页继续阅读）?"),
    re.compile(r"加入书签[^\n]{0,30}"),
    re.compile(r"求(推荐|收藏|月票)[^\n]{0,30}"),
    re.compile(r"手机(用户)?请(浏览|访问)[^\n]{0,30}"),
)

_DOMAIN_LINE_RE = re.compile(
    r"^\s*(?:https?://)?(?:www\.)?(?:[a-z0-9\-]+\.)+(?:com|net|org|cc|info|la|vip|top)\s*$",
    re.I,
)
_PROMO_LINE_RE = re.compile(r"(?i)(?:域名|网址|永久地址|最新地址)")

# 形如 document.writeln(decoder('PHA+...')) 的常见“防采集”正文
_WRITELN_BASE64_RE = re.compile(
    r"document\.writeln\([^;]*?'([A-Za-z0-9+/=]{16,})'\)"
)
# 受限制的 JS 规则模板：只做“提取并 Base64 解码”，不执行网页中其他脚本
JS_WRITELN_DECODER_RULE = (
    "@js:var h=result;"
    "var p=/document\\.writeln\\([^;]*?'([A-Za-z0-9+/=]+)'\\)/g;"
    "var m='';var o='';"
    "while((m=p.exec(h))!==null){o+=java.base64Decode(m[1]);}o"
)


def decode_writeln_base64(html: str) -> tuple[str, str, int]:
    """解码页面内嵌的 document.writeln(base64) 正文。

    只做 Base64 解码，不执行脚本，不访问网络。返回 (解码 HTML, 纯文本, 片段数)。
    """
    values = _WRITELN_BASE64_RE.findall(html or "")
    chunks: list[str] = []
    for value in values:
        try:
            chunks.append(base64.b64decode(value).decode("utf-8", "replace"))
        except (ValueError, TypeError):
            continue
    decoded_html = "".join(chunks)
    if not decoded_html:
        return "", "", 0
    from bs4 import BeautifulSoup

    plain = BeautifulSoup(decoded_html, "lxml").get_text("\n")
    lines = [clean_text(line) for line in plain.splitlines()]
    text = "\n".join(line for line in lines if line and not _is_promo_paragraph(line))
    return decoded_html, text, len(chunks)


def _is_promo_paragraph(text: str) -> bool:
    text = clean_text(text)
    if not text:
        return True
    if len(text) <= 140 and (
        _DOMAIN_LINE_RE.match(text)
        or ("域名" in text and any(k in text for k in ("最新", "牢记", "本站", "永久", "启用")))
        or ("网址" in text and any(k in text for k in ("最新", "牢记", "本站", "永久")))
    ):
        return True
    return False


def _strip_stray_tags(text: str) -> str:
    """正文里有时会出现被转义的 ``&lt;font&gt;`` 之类残留标签文本。"""
    return re.sub(r"<\s*/?\s*[a-zA-Z][^>]{0,80}>", "", text or "")
_NEXT_PAGE_TEXTS = ("下一页", "下页", "下一頁", "继续阅读", "下一节", "下一章")
_CHAPTER_LINK_RE = re.compile(r"第\s*[0-9一二三四五六七八九十百千万零两]+\s*[章节回卷集部篇]")


@dataclass
class NoiseBlock:
    selector: str
    reason: str
    sample: str


_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?(?:\s*;|\s*$)|"
    r"font-size\s*:\s*0(?:px|em|rem|pt|%)?(?:\s*;|\s*$)|text-indent\s*:\s*-\d{3,})",
    re.I,
)
_HIDDEN_CLASS_RE = re.compile(
    r"(?:^|[\s_-])(hidden|hide|invisible|d-none|sr-only|watermark|ghost|ghost-tip|anti-?copy)(?:$|[\s_-])",
    re.I,
)
_DIFF_PROMO_HINT_RE = re.compile(
    r"(书签|域名|网址|手打|校对|校勘|收藏|月票|推荐票|最新章节|回访|阅读|手机版|无错|防走失|请记住|本站|首发|同步)"
)
_WS_STRIP_RE = re.compile(r"[\s\u3000]+")
_EDGE_PUNCT = "，。！？；：、“”‘’·.,!?;:()（）[]【】"


def _is_hidden_noise_element(el: Tag) -> bool:
    """识别正文内部常见的隐藏干扰节点（display:none / font-size:0 / hidden 属性 / 水印隐藏类）。"""
    if el.name in ("script", "style", "noscript", "template"):
        return False
    if el.has_attr("hidden"):
        return True
    if str(el.get("aria-hidden") or "").strip().lower() == "true":
        return True
    style = str(el.get("style") or "")
    if style and _HIDDEN_STYLE_RE.search(style):
        return True
    attrs = _class_attr(el)
    if attrs.strip() and _HIDDEN_CLASS_RE.search(attrs):
        return True
    return False


def collect_hidden_noise(block: Tag) -> list[tuple[str, Tag]]:
    """提取正文容器内的隐藏干扰节点及其文本（去重，最多 8 条）。"""
    found: list[tuple[str, Tag]] = []
    seen_texts: set[str] = set()
    for el in block.find_all(["span", "div", "p", "i", "b", "em", "font", "small", "strong"]):
        if not isinstance(el, Tag) or el is block:
            continue
        if not _is_hidden_noise_element(el):
            continue
        text = clean_text(el.get_text(" "))
        if not (2 <= len(text) <= 200):
            continue
        if text in seen_texts:
            continue
        seen_texts.add(text)
        found.append((text, el))
        if len(found) >= 8:
            break
    return found


def _norm_diff_line(text: str) -> str:
    return _WS_STRIP_RE.sub("", text or "").strip(_EDGE_PUNCT)


def _window_and_frequent_lines(paragraphs: list[str]) -> list[str]:
    """只抽取首尾窗口 + 高频整行，避免对整篇正文做集合差造成误杀。"""
    cleaned = [clean_text(p) for p in paragraphs if clean_text(p)]
    if not cleaned:
        return []
    win = 1 if len(cleaned) <= 3 else 2
    selected: list[str] = []
    selected.extend(cleaned[:win])
    selected.extend(cleaned[-win:])
    freq: dict[str, int] = {}
    for line in cleaned:
        key = _norm_diff_line(line)
        if key:
            freq[key] = freq.get(key, 0) + 1
    for line in cleaned:
        if freq.get(_norm_diff_line(line), 0) >= 2:
            selected.append(line)
    # 保序去重
    out: list[str] = []
    seen: set[str] = set()
    for line in selected:
        key = _norm_diff_line(line)
        if key and key not in seen:
            seen.add(key)
            out.append(line)
    return out


def diff_content_ad_noise(
    first: "ContentResult",
    second: "ContentResult",
    *,
    third: "ContentResult | None" = None,
    min_chars: int = 12,
    max_rules: int = 6,
) -> list[str]:
    """双章正文首尾窗口 Diff：识别跨章重复的固定站点广告模板句并生成转义正则。

    保护措施：
    1. 仅比对首尾窗口与高频整行，不做全篇集合差；
    2. 最短长度门槛（默认 >= 12 字），避免误杀“嗯。”“他知道。”等短对话；
    3. 纯引号对话默认跳过（除非显含站点推广词）；
    4. 使用前两章（及可选第三章）校验保留率 >= 75% 且残余字数 >= 120 字。
    """
    if not first.ok or not second.ok:
        return []
    lines1 = _window_and_frequent_lines(first.paragraphs)
    lines2 = _window_and_frequent_lines(second.paragraphs)
    if not lines1 or not lines2:
        return []
    map2 = {_norm_diff_line(line): line for line in lines2 if _norm_diff_line(line)}
    matched: list[str] = []
    for line in lines1:
        key = _norm_diff_line(line)
        if not key or key not in map2:
            continue
        if not (min_chars <= len(key) <= 160):
            continue
        if is_chapter_title(line):
            continue
        # 跳过纯人物对白行（除非明确含站点推广词）
        stripped = line.strip()
        is_dialogue = (
            (stripped.startswith("“") and stripped.endswith("”"))
            or (stripped.startswith("「") and stripped.endswith("」"))
            or (stripped.startswith('"') and stripped.endswith('"'))
        )
        if is_dialogue and not _DIFF_PROMO_HINT_RE.search(line):
            continue
        matched.append(line)
        if len(matched) >= max_rules:
            break
    if not matched:
        return []

    # 保留率与最小字数校验（防过度清洗）
    samples_to_check = [s for s in (first, second, third) if s is not None and s.ok and s.text]
    accepted_patterns: list[str] = []
    for line in matched:
        pattern = re.escape(line)
        safe = True
        for sample in samples_to_check:
            orig_chars = len(_WS_STRIP_RE.sub("", sample.text))
            if orig_chars == 0:
                continue
            trial = sample.text
            for existing in (*accepted_patterns, pattern):
                trial = re.sub(existing, "", trial)
            kept_chars = len(_WS_STRIP_RE.sub("", trial))
            if kept_chars < 120 or (kept_chars / orig_chars) < 0.75:
                safe = False
                break
        if safe:
            accepted_patterns.append(pattern)
    return accepted_patterns


def _chapter_base_stem(url: str) -> tuple[str, str, int]:
    """拆分章节 URL 的(目录前缀, 基础章节ID, 页码)。例如 /book/1/12_2.html -> ('/book/1', '12', 2)。"""
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if not path:
        return "", "", 1
    parent, _, leaf = path.rpartition("/")
    stem = re.sub(r"\.(?:html?|php|aspx?|jsp)$", "", leaf, flags=re.I)
    m = re.match(r"^(.+?)[_-](\d+)$", stem)
    if m:
        return parent, m.group(1), int(m.group(2))
    # 支持 /book/1/12/2 形式
    if stem.isdigit() and parent:
        gp, _, p_leaf = parent.rpartition("/")
        if p_leaf and re.search(r"\d", p_leaf):
            # 区分 /book/101/2（第2章）和 /book/101/1/2（第1章第2页）：
            # 只有当 query 或更深一层时作为分页，这里先返回标准 stem 交由调用方比较
            pass
    q = dict(parse_qsl(parts.query))
    for k in ("page", "p", "pn", "pageIndex"):
        if k in q and q[k].isdigit():
            return parent, stem, int(q[k])
    return parent, stem, 1


def is_same_chapter_next_page(
    current_url: str,
    candidate_url: str,
    toc_chapter_urls: set[str] | None = None,
) -> bool:
    """严格判断 candidate_url 是否为 current_url 同一章节的下一页（而非下一章）。"""
    if not current_url or not candidate_url:
        return False
    cur_norm = current_url.rstrip("/")
    cand_norm = candidate_url.rstrip("/")
    if cur_norm == cand_norm:
        return False
    if toc_chapter_urls:
        normalized_toc = {u.rstrip("/") for u in toc_chapter_urls if u}
        if cand_norm in normalized_toc:
            return False
    c_parts, n_parts = urlsplit(current_url), urlsplit(candidate_url)
    if c_parts.netloc.lower() != n_parts.netloc.lower():
        return False
    # 情况 1：路径相同，query 分页参数递增
    if c_parts.path.rstrip("/") == n_parts.path.rstrip("/"):
        cq = dict(parse_qsl(c_parts.query))
        nq = dict(parse_qsl(n_parts.query))
        for k in ("page", "p", "pn", "pageIndex"):
            if k in nq and nq[k].isdigit():
                cur_p = int(cq[k]) if (k in cq and cq[k].isdigit()) else 1
                if int(nq[k]) == cur_p + 1:
                    return True
        return False
    # 情况 2：同目录下基础章节 ID 相同且页码后缀递增（1.html -> 1_2.html -> 1_3.html）
    c_dir, c_stem, c_page = _chapter_base_stem(current_url)
    n_dir, n_stem, n_page = _chapter_base_stem(candidate_url)
    if c_dir == n_dir and c_stem == n_stem and n_page == c_page + 1:
        return True
    # 情况 3：/book/1/10.html -> /book/1/10/2.html
    c_path_stem = re.sub(r"\.(?:html?|php|aspx?|jsp)$", "", c_parts.path.rstrip("/"), flags=re.I)
    n_path_stem = re.sub(r"\.(?:html?|php|aspx?|jsp)$", "", n_parts.path.rstrip("/"), flags=re.I)
    if n_path_stem.startswith(c_path_stem + "/"):
        tail = n_path_stem[len(c_path_stem) + 1 :]
        if tail.isdigit() and int(tail) == 2:
            return True
    return False


def content_block_candidates(page: Page, *, limit: int = 4) -> list[str]:
    """返回多个按文本密度/语义排序的正文容器 CSS 候选，供自动修复器切换。"""
    scored: list[tuple[float, Tag]] = []
    for el in page.soup.find_all(["div", "article", "section", "td", "main"]):
        if not isinstance(el, Tag):
            continue
        score, _ = _score_block(el)
        if score > 0:
            scored.append((score, el))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    out: list[str] = []
    seen: set[str] = set()
    for _, el in scored:
        sel = unique_selector(page.soup, el)
        if not sel or sel in seen:
            continue
        seen.add(sel)
        out.append(sel)
        if len(out) >= limit:
            break
    return out


@dataclass
class ContentResult:
    ok: bool = False
    url: str = ""
    title: str = ""
    title_selector: str = ""
    block: Tag | None = None
    selector: str = ""
    content_rule: str = ""
    paragraphs: list[str] = field(default_factory=list)
    text: str = ""
    cleaned_text: str = ""
    noise: list[NoiseBlock] = field(default_factory=list)
    replace_regex: list[str] = field(default_factory=list)
    hidden_noise_texts: list[str] = field(default_factory=list)
    ad_diff_regex: list[str] = field(default_factory=list)
    next_page_url: str = ""
    next_page_text: str = ""
    next_chapter_url: str = ""
    prev_chapter_url: str = ""
    paginated: bool = False
    notes: list[str] = field(default_factory=list)
    is_js: bool = False
    js_rule: str = ""

    @property
    def char_count(self) -> int:
        return len(re.sub(r"\s", "", self.text))

    @property
    def paragraph_count(self) -> int:
        return len(self.paragraphs)


def _class_attr(tag: Tag) -> str:
    return " ".join(tag.get("class") or []) + " " + str(tag.get("id") or "")


def _punct_count(text: str) -> int:
    return sum(text.count(ch) for ch in "，。！？；：、“”‘’")


def _paragraphs_in(block: Tag) -> list[str]:
    paras = [clean_text(p.get_text(" ")) for p in block.find_all("p")]
    paras = [p for p in paras if len(p) >= 8]
    if len(paras) < 2:
        raw = block.get_text("\n")
        lines = [clean_text(line) for line in raw.splitlines()]
        lines = [line for line in lines if len(line) >= 8]
        paras = lines or paras
    # br 换行场景：用 <br> 切分
    if len(paras) < 2:
        text = block.get_text("\n")
        parts = [clean_text(p) for p in re.split(r"\n+", text)]
        paras = [p for p in parts if len(p) >= 8]
    cleaned: list[str] = []
    for para in paras:
        para = _strip_stray_tags(para)
        if len(para) < 4 or _is_promo_paragraph(para):
            continue
        cleaned.append(para)
    return cleaned


def _score_block(block: Tag) -> tuple[float, dict]:
    if listing_reason(block):
        return 0.0, {}
    text = clean_text(block.get_text(" "))
    text_len = len(text)
    if text_len < 120:
        return 0.0, {}
    if text_len > 80_000:
        text_len_score = 20_000
    else:
        text_len_score = text_len
    link_ratio = link_density(block)
    if link_ratio > 0.5:
        return 0.0, {}
    paras = _paragraphs_in(block)
    para_count = len(paras)
    punctuations = _punct_count(text)
    attrs = _class_attr(block)
    score = text_len_score * (1 - link_ratio)
    score += para_count * 35
    score += min(punctuations * 2, 400)
    if _SEMANTIC_CONTAINER_RE.search(attrs):
        score += 250
    if re.search(
        r"(content|chapter-?content|read-?content|article-?content|book-?content)",
        attrs,
        re.I,
    ):
        score += 450
    if _NOISE_CONTAINER_RE.search(attrs):
        score -= 500
    if len(block.find_all("input")) > 0:
        score -= 400
    if block.find(["nav", "header", "footer"]) is not None:
        score -= 300
    if para_count == 0:
        score -= 300
    return score, {
        "text_len": text_len,
        "link_ratio": round(link_ratio, 3),
        "paragraphs": para_count,
        "punct": punctuations,
    }


def find_content_block(page: Page) -> tuple[Tag | None, float, dict]:
    best: tuple[float, Tag | None, dict] = (0.0, None, {})
    candidates = page.soup.find_all(["div", "article", "section", "td", "main"])
    scored: list[tuple[float, Tag, dict]] = []
    for el in candidates:
        if not isinstance(el, Tag):
            continue
        score, detail = _score_block(el)
        scored.append((score, el, detail))
        if score > best[0]:
            best = (score, el, detail)
    block = best[1]
    if block is None:
        return None, 0.0, {}
    # 下钻：若某个后代容器贡献了绝大部分文本且得分接近，选择更内层的容器，
    # 避免把标题、导航、版权声明一起当成正文。
    total_len = len(clean_text(block.get_text(" ")))
    improved = True
    while improved:
        improved = False
        best_child: tuple[float, Tag, dict] | None = None
        for score, el, detail in scored:
            if el is block or not _is_descendant(el, block):
                continue
            if detail.get("text_len", 0) < total_len * 0.55:
                continue
            if score >= best[0] * 0.85 and (best_child is None or score > best_child[0]):
                best_child = (score, el, detail)
        if best_child is not None:
            best = best_child
            block = best[1]
            total_len = len(clean_text(block.get_text(" ")))
            improved = True
    return best[1], best[0], best[2]


def _is_descendant(el: Tag, ancestor: Tag) -> bool:
    parent = el.parent
    while parent is not None:
        if parent is ancestor:
            return True
        parent = parent.parent if isinstance(parent, Tag) else None
    return False


def _detect_title(page: Page, block: Tag | None) -> tuple[str, Tag | None]:
    candidates: list[tuple[int, str, Tag | None]] = []
    nearest_heading = block.find_previous(['h1', 'h2', 'h3']) if block is not None else None
    for selector in (
        "h1",
        "h2",
        "h3",
        ".chapter-title",
        ".read-title",
        ".article-title",
        "#chapter-title",
        "#chaptername",
        ".chaptername",
    ):
        for el in page.select(selector):
            if any(parent.name in {'header', 'nav', 'footer'} or re.search(
                r'(^|[\s_-])(head|header|nav|menu|breadcrumb|footer|recommend|related)([\s_-]|$)',
                _class_attr(parent), re.I) for parent in el.parents if isinstance(parent, Tag)):
                continue
            text = clean_text(el.get_text(" "))
            if 1 <= len(text) <= 100:
                score = 40 if is_chapter_title(text) else 5
                if selector not in ('h1', 'h2', 'h3'):
                    score += 10
                if el is nearest_heading:
                    score += 20
                if block is not None and (el.parent is block.parent or el.parent is block):
                    score += 12
                if ">" in text or "»" in text or el.find("a") is not None:
                    score -= 30
                candidates.append((score, text, el))
    if candidates:
        best = max(candidates, key=lambda candidate: candidate[0])
        return best[1], best[2]
    return '', None


def classify_next_link(page: Page, anchor: Tag) -> str:
    """区分“章节下一页”和“下一章”。返回 page / chapter / ""。"""
    text = clean_text(anchor.get_text())
    href = page.absolute(str(anchor.get("href", "")))
    if not href or href == page.url or href.startswith("javascript:"):
        return ""
    if "下一章" in text or "下一节" in text or "下一篇" in text:
        return "chapter"
    if "下一页" in text or "下页" in text or "下一頁" in text or "继续阅读" in text:
        return "page"
    if "下一章" in (anchor.get("title") or ""):
        return "chapter"
    return ""


def _find_pagination(page: Page, block: Tag | None) -> tuple[Tag | None, Tag | None, Tag | None, Tag | None]:
    next_page = next_chapter = prev_chapter = None
    scopes = [block] if block is not None else []
    scopes.append(page.soup)
    for scope in scopes:
        if scope is None:
            continue
        for a in scope.find_all("a", href=True):
            kind = classify_next_link(page, a)
            if kind == "page" and next_page is None:
                next_page = a
            elif kind == "chapter":
                if next_chapter is None:
                    next_chapter = a
        for a in scope.find_all("a", href=True):
            text = clean_text(a.get_text())
            if ("上一章" in text or "上一節" in text or "上一节" in text) and prev_chapter is None:
                prev_chapter = a
        if next_page or next_chapter:
            break
    return next_page, next_chapter, prev_chapter, None


def _collect_noise(page: Page, block: Tag) -> list[NoiseBlock]:
    out: list[NoiseBlock] = []
    seen: set[str] = set()
    for el in [block, *block.find_all(["div", "p", "span", "section", "a", "small"])]:
        if not isinstance(el, Tag) or el is block:
            continue
        attrs = _class_attr(el)
        text = clean_text(el.get_text(" "))
        reason = ""
        if _NOISE_CONTAINER_RE.search(attrs) or _NOISE_CLASS_RE.search(attrs):
            reason = f"噪音容器特征: {attrs.strip()[:40]}"
        elif any(p.search(text) for p in _NOISE_TEXT_PATTERNS) and len(text) < 120:
            reason = "广告/站点提示文本"
        elif text in ("上一章", "下一章", "目录", "返回目录", "加入书签") and len(text) < 20:
            reason = "导航按钮"
        if not reason:
            continue
        sel = unique_selector(page.soup, el)
        if not sel or sel in seen or selector_complexity(sel) > 8:
            continue
        seen.add(sel)
        out.append(NoiseBlock(selector=sel, reason=reason, sample=text[:80]))
        if len(out) >= 12:
            break
    return out


def _apply_noise_removal(block: Tag, noise: list[NoiseBlock], page: Page) -> Tag:
    """返回去除噪音后的容器副本（仅用于预览对比，不改变原页面）。"""
    from bs4 import BeautifulSoup

    clone = BeautifulSoup(str(block), "lxml")
    container = clone.find(block.name) or clone
    for el in list(container.find_all(True)):
        if el.parent is None:  # 已被父节点 decompose
            continue
        attrs = _class_attr(el)
        text = clean_text(el.get_text(" "))
        remove = bool(
            _is_hidden_noise_element(el)
            or _NOISE_CONTAINER_RE.search(attrs)
            or _NOISE_CLASS_RE.search(attrs)
        )
        if not remove and len(text) < 160:
            remove = any(p.search(text) for p in _NOISE_TEXT_PATTERNS)
        if not remove and text in ("上一章", "下一章", "目录", "返回目录", "加入书签"):
            remove = True
        if remove:
            el.decompose()
    return container


def extract_content(page: Page) -> ContentResult:
    result = ContentResult(url=page.url)
    rejection = ('章节请求返回验证/中转页，未获得正文' if navigation_shell(page.html, page.url)
                 else page_listing_reason(page))
    if rejection:
        result.notes.append(rejection)
        return result
    block, score, detail = find_content_block(page)
    if block is None:
        # 常见“防采集”写法：正文由 document.writeln(base64) 动态写入。
        # 静态 HTML 里没有正文节点，但可以安全地 Base64 解码后用受限 JS 规则读取。
        decoded_html, decoded_text, count = decode_writeln_base64(page.html)
        if count >= 3 and len(decoded_text) >= 30:
            title, title_el = _detect_title(page, None)
            result.ok = True
            result.is_js = True
            result.js_rule = JS_WRITELN_DECODER_RULE
            result.title = title
            if title_el is not None:
                selector = unique_selector(page.soup, title_el)
                result.title_selector = f"{selector}@text" if selector else ""
            elif page.soup.find(id="chaptername") is not None:
                result.title_selector = "#chaptername@text"
            result.paragraphs = [line for line in decoded_text.splitlines() if line]
            result.text = decoded_text
            result.cleaned_text = decoded_text
            result.selector = "#txt"
            result.notes.append(
                f"正文由 JavaScript document.writeln + Base64 动态写入（{count} 段），"
                "已生成受限 JS 解码规则；该规则未在阅读 APP 内实测"
            )
            return result
        result.notes.append("没有找到满足文本密度/段落条件的正文容器")
        return result
    result.block = block
    result.selector = unique_selector(page.soup, block)
    if not result.selector:
        result.notes.append("无法生成稳定的正文 CSS 选择器")
        return result

    title, title_el = _detect_title(page, block)
    result.title = title
    if title_el is not None:
        selector = unique_selector(page.soup, title_el)
        result.title_selector = f"{selector}@text" if selector else ""
    elif title:
        result.title_selector = ""

    result.paragraphs = _paragraphs_in(block)
    result.text = "\n".join(result.paragraphs) if result.paragraphs else clean_text(block.get_text(" "))
    if result.char_count < 50:
        result.notes.append(f"正文过短（{result.char_count} 字），可能未正确识别")
        return result
    if len(result.paragraphs) < 2:
        result.notes.append("只识别到一个段落，规则可靠性较低")

    # 噪音：用未过滤的原始文本判断，保证导出的 Legado 规则能覆盖已过滤的广告与隐藏干扰节点
    raw_text = clean_text(block.get_text(" "), keep_newlines=True)
    result.noise = _collect_noise(page, block)
    hidden_items = collect_hidden_noise(block)
    for hidden_text, hidden_el in hidden_items:
        result.hidden_noise_texts.append(hidden_text)
        escaped = re.escape(hidden_text)
        if escaped not in result.replace_regex:
            result.replace_regex.append(escaped)
        sel = unique_selector(page.soup, hidden_el)
        if sel and len(result.noise) < 16:
            result.noise.append(
                NoiseBlock(selector=sel, reason="隐藏干扰节点", sample=hidden_text[:80])
            )
    for pattern in _NOISE_TEXT_PATTERNS:
        if pattern.search(raw_text) and pattern.pattern not in result.replace_regex:
            result.replace_regex.append(pattern.pattern)
    if "www." in raw_text.lower() and _DOMAIN_LINE_RE.pattern not in result.replace_regex:
        result.replace_regex.append(r"(?:https?://)?(?:www\.)?(?:[a-z0-9\-]+\.)+(?:com|net|org|cc|info|la|vip|top)")
    cleaned_block = _apply_noise_removal(block, result.noise, page)
    cleaned_paras = _paragraphs_in(cleaned_block) if cleaned_block else []
    cleaned_text = "\n".join(cleaned_paras) if cleaned_paras else ""
    for pattern in _NOISE_TEXT_PATTERNS:
        cleaned_text = pattern.sub("", cleaned_text)
    for hidden_text in result.hidden_noise_texts:
        cleaned_text = cleaned_text.replace(hidden_text, "")
    result.cleaned_text = clean_text(cleaned_text, keep_newlines=True) if cleaned_text else result.text

    # 分页（先基于 URL 与文本初筛，后续在 site.py 结合目录章节集合和真实第 2 页完成闭环校验）
    next_page, next_chapter, prev_chapter, _ = _find_pagination(page, block)
    if next_page is not None:
        candidate_next = page.absolute(str(next_page.get("href", "")))
        if candidate_next and candidate_next != page.url:
            result.next_page_url = candidate_next
            result.next_page_text = clean_text(next_page.get_text())
            result.paginated = True
    if next_chapter is not None:
        result.next_chapter_url = page.absolute(str(next_chapter.get("href", "")))
    if prev_chapter is not None:
        result.prev_chapter_url = page.absolute(str(prev_chapter.get("href", "")))

    result.ok = True
    return result
