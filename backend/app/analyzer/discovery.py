"""有界页面探索：类型只是提示，实际提取及阅读链才决定页面用途。"""
from __future__ import annotations

from dataclasses import dataclass
import heapq
import re
from urllib.parse import urldefrag, urlsplit

from app.analyzer.content import ContentResult, extract_content
from app.analyzer.extract import DetailFields, extract_detail_fields
from app.analyzer.listparse import extract_simple_book_links
from app.analyzer.page import Page, clean_text, is_chapter_title, chapter_titles_match
from app.analyzer.toc import TocResult, extract_toc
from app.crawler.http_client import FetchResult
from app.security.url_guard import normalize_url, origin_of
from app.crawler.url_options import url_key, split_url_options, WEBVIEW_SUFFIX

_NAV_NAMES = {"首页", "目录", "章节目录", "章节列表", "全部章节", "正文", "小说分类", "排行榜", "登录", "注册", "书架", "搜索",
              "全部作品", "作品列表", "小说列表", "书库", "全部小说", "最近更新", "热门小说"}
_SKIP = re.compile(r"\.(?:png|jpe?g|gif|webp|svg|ico|css|js|zip|rar|pdf|epub|woff2?|ttf|mp[34])$", re.I)


@dataclass
class PageEvidence:
    page: Page
    response: FetchResult
    fields: DetailFields
    toc: TocResult
    content: ContentResult
    detail_score: float
    roles: list[str]
    links: set[str]
    title_rule: str = ""


def _key(url: str) -> str:
    return url_key(url)


def _book_name(value: str) -> str:
    value = re.split(r"_|\s+-\s+|\|", value)[0]
    value = re.sub(r"\s*(?:最新|全部|作品)?(?:章节)?(?:目录|列表)$", "", value)
    return re.sub(r"\s+", "", value).strip('《》 ')


def _is_site_root_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.path.lower() in ("", "/", "/index.html", "/index.htm", "/default.html") and not parts.query


def inspect_page(page: Page, response: FetchResult) -> PageEvidence:
    fields = extract_detail_fields(page)
    toc = extract_toc(page)
    content = extract_content(page)
    is_root_home = _is_site_root_url(page.url)
    has_book_meta = bool(
        page.meta(property_name="og:novel:book_name")
        or page.meta(property_name="og:novel:author")
        or page.meta(property_name="og:novel:read_url")
    )
    if is_root_home and not has_book_meta:
        toc.ok = False
        toc.notes.append("站点根首页不作为单本小说目录")
    if toc.ok and toc.container is not None:
        catalog_books = extract_simple_book_links(Page(str(toc.container), page.url))
        authors = re.findall(r"作\s*者\s*[:：]", toc.container.get_text(' '))
        if len(catalog_books) >= 2 or len(authors) >= 2:
            # 首页各本书的“最新章节”不能拼成一本书的目录。
            toc.ok = False
            toc.notes.append("候选列表包含多本书的详情/作者信息，未作为单本书目录")
    title_rule = ""
    if not fields.name and toc.ok and page.title:
        name = re.split(r"_|\s+-\s+|\|", page.title)[0].strip()
        if name and name not in _NAV_NAMES and not is_chapter_title(name):
            fields.name = name
            title_rule = r"title@text##(?:_.*|\s+-\s+.*|\|.*)"
    valid_name = bool(fields.name and fields.name not in _NAV_NAMES and not is_chapter_title(fields.name))
    score = (40 + 35 * bool(fields.author) + 25 * (len(fields.intro) >= 30)
             + 25 * bool(fields.toc_url) + 45 * toc.ok) if valid_name else 0
    if len(extract_simple_book_links(page)) >= 5 and not toc.ok:
        score -= 45
    if valid_name and not (fields.author or fields.toc_url or toc.ok or len(fields.intro) >= 30):
        score = 0
    if _SKIP.search(urlsplit(page.url).path) or (is_root_home and not has_book_meta):
        score = 0
    chapter_title = is_chapter_title(fields.name) or is_chapter_title(content.title)
    same_as_intro = bool(fields.intro and content.text and (
        fields.intro[:30] in content.text or content.text[:30] in fields.intro
    ))
    # find_intro 的兜底可能把章节本身当作简介；章节标题证据应优先于该兜底。
    body_ok = content.ok and (chapter_title or (not same_as_intro and score < 60))
    roles = []
    if score >= 60:
        roles.append("book_detail")
    if toc.ok:
        roles.append("toc")
    if body_ok:
        roles.append("chapter")
    return PageEvidence(page, response, fields, toc, content, score, roles,
                        {_key(link.absolute) for link in page.links()}, title_rule)


class SampleDiscovery:
    def __init__(self, fetcher, settings, root_url: str, *, detail_url="", toc_url="", content_url="", on_progress=None, search_samples=None):
        self.fetcher, self.settings, self.root_url = fetcher, settings, root_url
        self.hints = {"book_detail": detail_url, "toc": toc_url, "chapter": content_url}
        self.on_progress = on_progress
        self.pages: dict[str, PageEvidence] = {}
        self.notes: list[str] = []
        self.queue = []
        self.queued: dict[str, float] = {}
        self.visited: set[str] = set()
        self.serial = 0
        self.chapter_titles: dict[str, str] = {}
        self.chapter_books: dict[str, str] = {}
        self.trusted_details = {_key(url): name for url, name in (search_samples or {}).items()}
        self.name_rules: dict[int, str] = {}
        self.cross_name_values: dict[tuple[str, int], str] = {}
        self.allowed_origins = {root_url, *(origin_of(url) for url in self.trusted_details)}
        self.limit = min(24, max(4, settings.max_sample_pages))

    def add(self, url, priority=50, depth=0):
        try:
            raw, options = split_url_options(url)
            url = normalize_url(raw, keep_fragment=True) + (WEBVIEW_SUFFIX if options.get('webView') else '')
            origin = origin_of(raw)
            if origin not in self.allowed_origins:
                return
            if origin != self.root_url and _key(url) not in self.trusted_details and _key(url) not in self.chapter_titles:
                return
        except ValueError:
            return
        key = _key(url)
        if key in self.visited or self.queued.get(key, -1) >= priority or depth > 3:
            return
        if _SKIP.search(urlsplit(url).path):
            return
        self.serial += 1
        self.queued[key] = priority
        heapq.heappush(self.queue, (-priority, self.serial, url, depth))

    def seed(self, page, response):
        key = _key(page.url)
        if key not in self.pages:
            evidence = inspect_page(page, response)
            self.pages[key] = evidence
            self.visited.add(key)
            self.expand(evidence, 0)

    def expand(self, evidence, depth):
        if evidence.toc.ok:
            chapters = evidence.toc.ordered_real_chapters()
            for chapter in chapters[:3]:
                self.chapter_titles[_key(chapter.url)] = chapter.title
                self.chapter_books[_key(chapter.url)] = evidence.fields.name
                self.add(chapter.url + (WEBVIEW_SUFFIX if evidence.response.used_browser else ''), 120, 1)
        if evidence.fields.toc_url:
            self.add(evidence.fields.toc_url, 130 if evidence.detail_score >= 60 else 65, 1 if evidence.detail_score >= 60 else depth + 1)
        for _, url in extract_simple_book_links(evidence.page)[:4]:
            self.add(url, 90, depth + 1)
        for link in evidence.page.links()[:150]:
            text = link.text
            if text in {"登录", "注册", "下载", "加入书架", "上一页", "下一页"}:
                continue
            priority = 35
            if any(word in text for word in ("书籍详情", "作品介绍", "返回书页", "本书信息", "书籍介绍")):
                priority = 140
            elif "目录" in text or "全部章节" in text or "章节列表" in text:
                priority = 115
            elif is_chapter_title(text):
                priority = 65
            elif text in {"首页", "网站首页", "返回首页", "分类", "排行榜", "进入书库", "全部作品"}:
                priority = 45
            elif not text or len(text) > 80:
                priority = 5
            self.add(link.absolute, priority, depth + 1)

    def details(self):
        return sorted((e for e in self.pages.values() if "book_detail" in e.roles),
                      key=lambda e: (1000 if _key(e.page.url) == _key(self.hints["book_detail"]) else 0) + e.detail_score,
                      reverse=True)

    def toc_for(self, detail):
        candidates = []
        for evidence in self.pages.values():
            if not evidence.toc.ok:
                continue
            book_name = _book_name(detail.fields.name)
            toc_name = _book_name(evidence.fields.name)
            if toc_name and toc_name not in _NAV_NAMES and toc_name != book_name:
                continue
            direct = _key(evidence.page.url) in detail.links
            same = _key(evidence.page.url) == _key(detail.page.url)
            reverse = _key(detail.page.url) in evidence.links
            if same or direct or reverse:
                score = 100 * same + 90 * direct + 60 * reverse
                if _key(evidence.page.url) == _key(detail.fields.toc_url):
                    score += 80
                candidates.append((score, evidence))
            elif self.hints["toc"] and _key(evidence.page.url) == _key(self.hints["toc"]):
                # 用户样本也需与这本书的名称或阅读链接关联，不能混入别的书。
                if detail.fields.name in evidence.page.soup.get_text() or any(
                    _key(c.url) in detail.links for c in evidence.toc.real_chapters if c.url
                ):
                    candidates.append((50, evidence))
        return max(candidates, key=lambda pair: pair[0])[1] if candidates else None

    def contents_for(self, detail, toc):
        allowed = {_key(c.url) for c in toc.toc.real_chapters if c.url} if toc else set()
        found = []
        seen = set()
        for evidence in self.pages.values():
            if "chapter" not in evidence.roles:
                continue
            key = _key(evidence.page.url)
            back_to_toc = toc and any(
                _key(link.absolute) == _key(toc.page.url)
                and any(word in link.text for word in ('目录', '章节列表', '全部章节'))
                for link in evidence.page.links())
            linked = key in allowed or _key(evidence.response.url) in allowed or (back_to_toc and is_chapter_title(evidence.content.title))
            if not toc:
                linked = key in detail.links or _key(detail.page.url) in evidence.links
            if linked:
                identity = _key(evidence.response.url or evidence.page.url)
                if identity in seen:
                    continue
                seen.add(identity)
                found.append(evidence)
        ordered = toc.toc.ordered_real_chapters() if toc else []
        chapter_order = {_key(c.url): i for i, c in enumerate(ordered) if c.url}
        return sorted(found, key=lambda e: (
            0 if self.hints["chapter"] and _key(e.page.url) == _key(self.hints["chapter"]) else 1,
            chapter_order.get(_key(e.response.url), chapter_order.get(_key(e.page.url), 10000))))

    def select(self):
        best = None
        best_score = (-1, -1, -1)
        for detail in self.details():
            toc = self.toc_for(detail)
            contents = self.contents_for(detail, toc)
            score = detail.detail_score + 200 * bool(toc) + 300 * bool(contents)
            if _key(detail.page.url) in self.trusted_details:
                score += 800
            if _key(detail.page.url) == _key(self.hints["book_detail"]):
                score += 1000
            if _key(detail.page.url) == _key(self.entry_url) and not _is_site_root_url(detail.page.url) and (
                len(detail.fields.intro) >= 30 or detail.fields.cover_url
            ):
                score += 150
            # 入口本身是章节时，优先选择包含该章节的书，不误选首页推荐。
            if toc and _key(self.entry_url) in {_key(c.url) for c in toc.toc.real_chapters if c.url}:
                score += 400
            rank = (int(_key(detail.page.url) == _key(self.hints['book_detail'])),
                    int(bool(toc)) + int(bool(contents)), score)
            if rank > best_score:
                best, best_score = (detail, toc, contents), rank
        return best

    def recover_chapters(self, detail, toc, contents):
        if not toc or len(contents) >= 2:
            return
        if not contents and getattr(self.fetcher, "browser_circuit_open", False):
            note = "浏览器渲染已连续失败并熔断，停止继续尝试同目录的后续动态章节"
            if note not in self.notes:
                self.notes.append(note)
            return
        ordered = toc.toc.ordered_real_chapters()
        if any(_key(ch.url) not in self.visited and _key(ch.url) in self.queued
               and _key(ch.url) in self.chapter_titles for ch in ordered):
            return
        remaining = [ch for ch in ordered if _key(ch.url) not in self.visited]
        if not remaining:
            return
        for chapter in remaining[:2]:
            self.chapter_titles[_key(chapter.url)] = chapter.title
            self.chapter_books[_key(chapter.url)] = detail.fields.name
            self.add(chapter.url + (WEBVIEW_SUFFIX if toc.response.used_browser else ''), 180, 1)
        self.notes.append('正文样本不足，已在请求预算内继续尝试同一目录的后续章节')

    def other_details(self, detail, toc):
        from app.analyzer.detail import build_detail_rules
        from app.rule_engine.legado_parse import RuleExecutor
        if id(detail) not in self.name_rules:
            self.name_rules[id(detail)] = next((r.rule for r in build_detail_rules(detail.page, detail.fields) if r.field == 'name'), '')
        rule = self.name_rules[id(detail)]
        selected_chapters = {_key(c.url) for c in toc.toc.chapters} if toc else set()
        detail_url_key = _key(detail.page.url)
        others = []
        for evidence in self.details():
            if _key(evidence.page.url) == detail_url_key:
                continue
            other_toc = self.toc_for(evidence)
            other_chapters = {_key(c.url) for c in other_toc.toc.chapters} if other_toc else set()
            disjoint_toc = bool(other_toc and other_chapters and not selected_chapters.intersection(other_chapters))
            distinct_intro = bool(
                detail.fields.intro
                and evidence.fields.intro
                and detail.fields.intro[:24] != evidence.fields.intro[:24]
            )
            if _book_name(evidence.fields.name) == _book_name(detail.fields.name):
                # 仅当目录重合或简介一致时才视为同一本书；若目录互不相交或简介不同，很可能是两页 h1 都误命中了站名
                if not (disjoint_toc or distinct_intro):
                    continue
            genuine = bool(evidence.fields.author and (evidence.fields.cover_url or len(evidence.fields.intro) >= 30))
            cache_key = (rule, id(evidence))
            if cache_key not in self.cross_name_values:
                self.cross_name_values[cache_key] = (
                    RuleExecutor(evidence.page.html, evidence.page.url).execute(rule).first if rule else ""
                )
            same_rule = bool(rule) and self.cross_name_values[cache_key] == evidence.fields.name
            if (same_rule or disjoint_toc) and (genuine or disjoint_toc):
                others.append(evidence)
        return others

    async def run(self, seeds, entry_url):
        self.entry_url = entry_url
        for page, response in seeds:
            self.seed(page, response)
        for role, url in self.hints.items():
            if url:
                self.add(url, 1000)
        while len(self.visited) < self.limit:
            choice = self.select()
            if choice:
                detail, toc, contents = choice
                other = self.other_details(detail, toc)
                hints_done = all(not u or _key(u) in self.visited for u in self.hints.values())
                if toc and len(contents) >= 2 and other and hints_done:
                    break
                self.recover_chapters(detail, toc, contents)
                if toc and len(contents) >= 2 and not other:
                    for candidate in self.trusted_details:
                        if candidate not in self.visited:
                            self.add(candidate + WEBVIEW_SUFFIX, 200)
                            break
            if not self.queue:
                break
            _, _, url, depth = heapq.heappop(self.queue)
            key = _key(url)
            if key in self.visited:
                continue
            self.visited.add(key)
            if self.on_progress:
                self.on_progress("detail", .45 + .30 * len(self.visited) / self.limit,
                                 f"按页面内容探索样本 {len(self.visited)}/{self.limit}：{url}")
            response = await self.fetcher.fetch(url)
            if response.reloaded:
                self.notes.append(f'候选页已按网站指示正常刷新一次：{url}')
            if not response.ok:
                self.notes.append(f"候选页访问失败：{url}（{response.error or response.status}）")
                continue
            foreign = origin_of(response.final_url or url) != self.root_url
            if foreign and not (response.used_browser and (key in self.chapter_titles or key in self.trusted_details)):
                self.notes.append(f"候选页跳转到其他站点，未作为样本：{url}")
                continue
            page = Page(response.text, response.final_url or url, encoding=response.encoding)
            evidence = inspect_page(page, response)
            if key in self.chapter_titles and evidence.content.ok:
                title = evidence.content.title
                if title and title == self.chapter_books.get(key):
                    evidence.content.title = evidence.content.title_selector = ''
                elif title and not chapter_titles_match(self.chapter_titles[key], title):
                    self.notes.append(f'章节标题与目录不一致，继续尝试其他章节：{url}')
                    continue
            if key in self.chapter_titles and evidence.content.ok and not evidence.fields.author and not evidence.toc.ok:
                if 'chapter' not in evidence.roles:
                    evidence.roles.append('chapter')
            if foreign:
                if key in self.trusted_details:
                    if 'book_detail' not in evidence.roles or evidence.fields.name != self.trusted_details[key]:
                        self.notes.append(f'搜索结果详情与返回书名不一致，未采用：{url}')
                        continue
                    self.pages[key] = evidence
                    self.pages[_key(page.url)] = evidence
                    self.expand(evidence, depth)
                    continue
                title = re.sub(r'\s+', '', evidence.content.title)
                expected = re.sub(r'\s+', '', self.chapter_titles[key])
                if 'chapter' not in evidence.roles or title != expected:
                    self.notes.append(f'跨站阅读页标题与所请求的目录章节不一致，未采用：{url}')
                    continue
                self.notes.append(f'已通过普通浏览器跳转取得对应章节：{url} → {page.url}')
            self.pages[key] = evidence
            self.pages[_key(page.url)] = evidence
            self.expand(evidence, depth)
        return self.select()
