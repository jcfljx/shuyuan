"""网站自动探索与分析编排。

输入任意页面 URL，按需访问最少量样本页面，建立网站结构图：
首页 → 搜索 → 详情 → 目录 → 正文 → 发现页。

所有访问都经过 HttpFetcher（SSRF 防护、限速、请求预算、缓存）。
单个可选模块失败不会丢弃整体结果，而是记录 limitation 并继续。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import Tag

from app.analyzer.content import (
    ContentResult,
    diff_content_ad_noise,
    extract_content,
    is_same_chapter_next_page,
)
from app.analyzer.detail import build_content_rules, build_detail_rules, build_search_rules
from app.analyzer.discovery import SampleDiscovery
from app.analyzer.extract import DetailFields, extract_detail_fields
from app.analyzer.listparse import extract_book_list, extract_simple_book_links
from app.analyzer.page import Page, clean_text
from app.analyzer.page_type import guess_page_type, search_forms
from app.analyzer.search import (
    SearchDiscovery,
    discover_search,
    sample_keywords,
    build_json_search_rules,
)
from app.analyzer.toc import (
    TocResult,
    extract_toc,
    merge_paginated_toc,
    read_toc_pages,
    toc_rule_dict,
)
from app.core.config import Settings
from app.core.logging import get_logger
from app.crawler.http_client import FetchResult, HttpFetcher
from app.models.schemas import (
    ChapterSample,
    ContentAnalysis,
    DetailAnalysis,
    ExploreAnalysis,
    ExploreKind,
    FieldRule,
    PageTypeGuess,
    SamplePage,
    SearchAnalysis,
    SiteAnalysis,
    StructureEdge,
    TocAnalysis,
)
from app.security.url_guard import normalize_url, origin_of

logger = get_logger(__name__)

_SITE_NAME_META = "og:site_name"
_CATEGORY_WORDS = (
    "玄幻",
    "修真",
    "仙侠",
    "都市",
    "历史",
    "科幻",
    "游戏",
    "悬疑",
    "言情",
    "武侠",
    "灵异",
    "完本",
    "排行榜",
    "最新",
    "热门",
    "分类",
)


class AnalysisError(RuntimeError):
    """分析无法继续（带明确原因）。"""


@dataclass
class AnalysisBundle:
    input_url: str = ""
    root_url: str = ""
    site_name: str = ""
    homepage_url: str = ""
    homepage: Page | None = None
    input_page: Page | None = None
    page_type: PageTypeGuess = field(default_factory=PageTypeGuess)
    search: SearchDiscovery = field(default_factory=SearchDiscovery)
    detail_page: Page | None = None
    detail_fields: DetailFields = field(default_factory=DetailFields)
    detail_rules: list[FieldRule] = field(default_factory=list)
    toc_url: str = ""
    toc_page: Page | None = None
    toc_extra_pages: list[Page] = field(default_factory=list)
    toc: TocResult = field(default_factory=TocResult)
    content_page: Page | None = None
    content: ContentResult = field(default_factory=ContentResult)
    second_detail_page: Page | None = None
    second_detail_fields: DetailFields = field(default_factory=DetailFields)
    second_content_page: Page | None = None
    second_content: ContentResult | None = None
    content_next_page: Page | None = None
    explore_kinds: list[ExploreKind] = field(default_factory=list)
    explore_page: Page | None = None
    explore_rules: dict[str, str] = field(default_factory=dict)
    samples: list[SamplePage] = field(default_factory=list)
    structure: list[StructureEdge] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    started_at: float = field(default_factory=time.monotonic)
    request_count: int = 0
    content_uses_browser: bool = False

    @property
    def toc_pages(self) -> list[Page]:
        if self.toc_page is None:
            return []
        return [self.toc_page, *self.toc_extra_pages]

    def expected_chapter_title(self, page: Page) -> str:
        from app.crawler.url_options import url_key

        if self.detail_page is not None and page.url == self.detail_page.url:
            return ''
        return next(
            (ch.title for ch in self.toc.chapters if not ch.is_volume and ch.url and url_key(ch.url) == url_key(page.url)),
            '',
        )

    # ------------------------------------------------------------------
    @property
    def search_rules(self) -> dict[str, str]:
        if self.search.json_books is not None:
            return build_search_rules(build_json_search_rules(self.search))
        if self.search.list_result is None:
            return {}
        raw: dict[str, str] = {"bookList": self.search.list_result.item_selector}
        for field_name, field_rule in self.search.list_result.fields.items():
            if field_rule.rule:
                raw[field_name] = field_rule.rule
        return build_search_rules(raw)

    def search_url(self) -> str:
        d = self.search
        if not d.analysis.supported:
            return ""
        if d.method == "POST":
            options = {"method": "POST", "body": d.body_template}
            if d.charset != 'utf-8':
                options['charset'] = d.charset
            body = json.dumps(options, ensure_ascii=False)
            return f"{d.template},{body}"
        if d.charset != 'utf-8':
            return f'{d.template},' + json.dumps({'charset': d.charset})
        return d.template

    def toc_rule_dict(self) -> dict[str, str]:
        rules = toc_rule_dict(self.toc)
        if self.content_uses_browser and rules.get('chapterUrl'):
            from app.crawler.url_options import WEBVIEW_SUFFIX
            rules['chapterUrl'] += '##$##' + WEBVIEW_SUFFIX
        return rules

    def content_rule_dict(self) -> dict[str, str]:
        if self.content_page is None:
            return {}
        return build_content_rules(self.content_page, self.content)

    def to_site_analysis(self, source: dict | None = None) -> SiteAnalysis:
        analysis = SiteAnalysis(
            site_name=self.site_name,
            root_url=self.root_url,
            homepage_url=self.homepage_url,
            reachable=True,
            http_status=200,
            encoding=self.input_page.encoding if self.input_page else "",
            page_type=self.page_type.page_type,
            search=self.search.analysis,
            samples=self.samples,
            structure=self.structure,
            notes=self.notes + self.limitations,
        )
        analysis.detail = DetailAnalysis(
            url=self.detail_page.url if self.detail_page else "",
            name=self.detail_fields.name,
            author=self.detail_fields.author,
            intro=self.detail_fields.intro,
            cover_url=self.detail_fields.cover_url,
            kind=self.detail_fields.kind,
            serial_status=self.detail_fields.status,
            last_chapter=self.detail_fields.last_chapter,
            word_count=self.detail_fields.word_count,
            toc_url=self.toc_url,
            fields=self.detail_rules,
        )
        analysis.toc = TocAnalysis(
            url=self.toc_page.url if self.toc_page else "",
            chapter_count=self.toc.chapter_count,
            volume_count=self.toc.volume_count,
            first_chapters=[
                ChapterSample(title=c.title, url=c.url, is_volume=c.is_volume) for c in self.toc.chapters[:4]
            ],
            last_chapters=[
                ChapterSample(title=c.title, url=c.url, is_volume=c.is_volume) for c in self.toc.chapters[-2:]
            ],
            paginated=self.toc.paginated,
            merged_pages=self.toc.merged_pages,
            pagination_complete=self.toc.pagination_complete,
            order_mode=self.toc.order_mode,
            is_volume_rule=self.toc.is_volume_rule,
            next_page_url=self.toc.next_toc_url,
            fields=self._toc_field_rules(),
            notes=self.toc.notes,
        )
        analysis.content = ContentAnalysis(
            validated=self.content.ok,
            notes=self.content.notes,
            url=self.content_page.url if self.content_page else "",
            title=self.content.title,
            char_count=self.content.char_count,
            paragraph_count=self.content.paragraph_count,
            preview=self.content.text[:800],
            cleaned_preview=self.content.cleaned_text[:800],
            removed_blocks=[f"{n.reason}: {n.sample[:60]}" for n in self.content.noise],
            next_page_url=self.content.next_page_url,
            paginated=self.content.paginated,
            fields=self._content_field_rules(),
            noise_rules=self.content.replace_regex,
            uses_js=self.content.is_js,
        )
        if source is not None:
            if self.toc_page is not None:
                chapters, stats = read_toc_pages(self.toc_pages, source.get('ruleToc') or {})
                analysis.toc.chapter_count = stats['chapter_count']
                analysis.toc.volume_count = stats['volume_count']
                analysis.toc.merged_pages = stats['pages_merged']
                analysis.toc.first_chapters = [
                    ChapterSample(title=c.title, url=c.url, is_volume=c.is_volume) for c in chapters[:4]
                ]
                analysis.toc.last_chapters = [
                    ChapterSample(title=c.title, url=c.url, is_volume=c.is_volume) for c in chapters[-2:]
                ]
            from app.analyzer.body_quality import evaluate_content_rule
            if self.content_page is not None:
                c_rules = source.get('ruleContent') or {}
                rule = c_rules.get('content', '')
                replace_regex = c_rules.get('replaceRegex', '')
                body = evaluate_content_rule(self.content_page, rule, self.detail_fields.intro,
                                             self.expected_chapter_title(self.content_page),
                                             replace_regex=replace_regex)
                analysis.content.validated = body.ok
                analysis.content.char_count = body.char_count
                analysis.content.paragraph_count = body.paragraph_count
                analysis.content.preview = body.text[:800]
                analysis.content.cleaned_preview = body.text[:800]
                if body.reason:
                    analysis.content.notes = [*self.content.notes, body.reason]
            else:
                analysis.content.validated = False
        if self.explore_kinds:
            analysis.explore = ExploreAnalysis(
                supported=bool(self.explore_rules),
                kinds=self.explore_kinds,
                rules=self._explore_field_rules(),
                notes=[] if self.explore_rules else ["发现页解析规则生成失败"],
            )
        return analysis

    def _toc_field_rules(self) -> list[FieldRule]:
        if not self.toc.chapter_list_rule:
            return []
        rules = [
            FieldRule(
                field="chapterList",
                rule=self.toc_rule_dict().get('chapterList', self.toc.chapter_list_rule),
                confidence=0.95 if self.toc.chapter_count >= 3 else 0.6,
                verified_pages=self.toc.merged_pages,
                total_pages=self.toc.merged_pages,
            ),
            FieldRule(field="chapterName", rule=self.toc.chapter_name_rule, confidence=0.95),
            FieldRule(field="chapterUrl", rule=self.toc_rule_dict().get('chapterUrl', self.toc.chapter_url_rule), confidence=0.95),
        ]
        if self.toc.is_volume_rule:
            rules.append(
                FieldRule(field="isVolume", rule=self.toc.is_volume_rule, confidence=0.9)
            )
        rules.append(
            FieldRule(
                field="nextTocUrl",
                rule=self.toc.next_toc_rule,
                confidence=0.85 if self.toc.next_toc_rule and self.toc.merged_pages > 1 else (0.7 if self.toc.next_toc_rule else 0.0),
            )
        )
        return rules

    def _content_field_rules(self) -> list[FieldRule]:
        if not self.content.ok:
            return []
        from app.rule_engine.css_selectors import unique_selector

        out = [
            FieldRule(
                field="content",
                rule=f"{self.content.selector}@html",
                confidence=0.9 if self.content.char_count > 200 else 0.6,
                verified_pages=1,
                total_pages=1,
            )
        ]
        if self.content.title_selector:
            out.append(
                FieldRule(field="title", rule=self.content.title_selector, confidence=0.8)
            )
        if self.content.next_page_url:
            out.append(
                FieldRule(
                    field="nextContentUrl",
                    rule=self.content_rule_dict().get("nextContentUrl", ""),
                    confidence=0.7,
                )
            )
        return out

    def _explore_field_rules(self) -> list[FieldRule]:
        return [
            FieldRule(field=k, rule=v, confidence=0.8)
            for k, v in self.explore_rules.items()
        ]


def _clean_brand_name(text: str) -> str:
    text = clean_text(text)
    text = re.sub(r"^最新", "", text)
    text = re.sub(
        r"(最新章节列表|最新章节|无弹窗广告|无弹窗|全文免费阅读|全文阅读|免费阅读|"
        r"官网地址|官方网站|官方网站入口网址|官网|网站|手机版|首页|小说阅读网|小说网)$",
        "",
        text,
    )
    return text.strip(" _-|·,，.。\u3000")


def site_name_of(homepage: Page, input_page: Page | None = None) -> str:
    og = homepage.meta(property_name=_SITE_NAME_META)
    if og:
        return og
    for selector in (".logo a", ".logo", ".site-name", "#logo", ".header-logo", ".brand"):
        for el in homepage.select(selector):
            text = clean_text(el.get_text())
            if 2 <= len(text) <= 30 and text not in {"换肤", "切换主题", "深色模式", "浅色模式", "登录", "注册"}:
                return text
    title = homepage.title
    if title:
        # “笔趣阁网站,最新笔趣阁官网地址,...” 这类 SEO 标题取第一段品牌名
        if any(sep in title for sep in (",", "，", "、")):
            for part in re.split(r"[,，、]", title):
                brand = _clean_brand_name(part)
                if 2 <= len(brand) <= 12:
                    return brand
        # “小说分类_选书网_书友最值得收藏的网络小说阅读网” 取中间较短品牌段
        for sep in (" - ", "—", "–", "_", "|"):
            if sep in title:
                parts = [_clean_brand_name(p) for p in title.split(sep) if p.strip()]
                candidates = [
                    p
                    for p in parts
                    if 2 <= len(p) <= 12
                    and p not in {"首页", "小说分类", "分类", "最新章节", "排行榜"}
                ]
                if candidates:
                    return min(candidates, key=len)
        brand = _clean_brand_name(title)
        if 2 <= len(brand) <= 30:
            return brand
    host = urlsplit(homepage.url).netloc
    return host.removeprefix("www.").split(".")[0] or host


def _record_sample(
    samples: list[SamplePage],
    page: Page,
    page_type: str,
    result: FetchResult | None,
    used_browser: bool = False,
) -> None:
    samples.append(
        SamplePage(
            url=page.url,
            page_type=page_type,  # type: ignore[arg-type]
            status=result.status if result else 200,
            encoding=page.encoding,
            title=page.title,
            size=len(page.html),
            used_browser=used_browser or (result.used_browser if result else False),
        )
    )


async def _fetch_page(
    fetcher: HttpFetcher, url: str, *, purpose: str = ""
) -> tuple[Page, FetchResult]:
    res = await fetcher.fetch(url)
    if not res.ok:
        raise AnalysisError(
            f"{purpose or '页面'}访问失败: {res.error or f'HTTP {res.status}'} ({url})"
        )
    try:
        page = Page(res.text, res.final_url or url, encoding=res.encoding)
    except Exception as exc:  # noqa: BLE001
        raise AnalysisError(f"{purpose or '页面'} HTML 解析失败: {exc}") from exc
    return page, res


def _find_homepage_link(page: Page) -> str:
    for a in page.soup.find_all("a", href=True):
        if clean_text(a.get_text()) in ("首页", "网站首页", "返回首页", "主页"):
            url = page.absolute(str(a.get("href", "")))
            if url and urlsplit(url).netloc == urlsplit(page.url).netloc:
                return url
    return ""


def _collect_explore_kinds(homepage: Page) -> list[ExploreKind]:
    base_origin = origin_of(homepage.url)
    kinds: list[ExploreKind] = []
    seen: set[str] = set()
    seen_names: set[str] = set()
    for a in homepage.soup.find_all("a", href=True):
        text = clean_text(a.get_text())
        if not (1 < len(text) <= 16):
            continue
        if text in {'分类', '小说分类', '全部分类', '网站分类'} or text in seen_names:
            continue
        if not any(word in text for word in _CATEGORY_WORDS):
            continue
        url = homepage.absolute(str(a.get("href", "")))
        if not url or url in seen or origin_of(url) != base_origin:
            continue
        if urlsplit(url).path in ("", "/"):
            continue
        seen.add(url)
        seen_names.add(text)
        kinds.append(ExploreKind(name=text, url=url))
        if len(kinds) >= 6:
            break
    return kinds


async def analyze_site(
    url: str,
    fetcher: HttpFetcher,
    settings: Settings,
    *,
    test_keyword: str = "",
    enable_explore: bool = True,
    on_progress: Any = None,
    input_page_override: Page | None = None,
    detail_sample_url: str = "",
    toc_sample_url: str = "",
    content_sample_url: str = "",
) -> AnalysisBundle:
    """执行完整的网站分析。失败时抛 AnalysisError（带中文原因）。"""

    def notify(stage: str, progress: float, message: str) -> None:
        if on_progress is not None:
            try:
                on_progress(stage, progress, message)
            except Exception:  # noqa: BLE001 - 进度回调不应影响分析
                pass

    bundle = AnalysisBundle(input_url=url)
    hints = [detail_sample_url, toc_sample_url, content_sample_url]
    for hint in hints:
        if hint and origin_of(normalize_url(hint)) != origin_of(url):
            raise AnalysisError("手动样本地址必须与输入网址使用同一协议、域名和端口")
    notify("fetch", 0.05, "正在访问输入页面…")
    if input_page_override is not None:
        input_page = input_page_override
        input_res = FetchResult(
            url=input_page.url,
            final_url=input_page.url,
            status=200,
            text=input_page.html,
            content=input_page.html.encode("utf-8", "replace"),
        )
    else:
        try:
            input_page, input_res = await _fetch_page(fetcher, url, purpose="输入页面")
        except AnalysisError as exc:
            if not any(hints):
                raise
            bundle.notes.append(f"输入页面访问失败，改从手动样本继续：{exc}")
            input_page = None
            for hint in hints:
                if hint:
                    try:
                        input_page, input_res = await _fetch_page(fetcher, hint, purpose="手动样本")
                        break
                    except AnalysisError as sample_error:
                        bundle.notes.append(str(sample_error))
            if input_page is None:
                raise AnalysisError("输入页面与手动样本均访问失败，请检查网址或网络") from exc
    bundle.input_page = input_page
    if input_res.reloaded:
        bundle.notes.append('输入页曾返回同地址刷新提示；已按网站指示正常刷新一次，并重新检查响应内容')
    bundle.root_url = origin_of(input_page.url)
    guess = guess_page_type(input_page)
    bundle.page_type = guess
    _record_sample(bundle.samples, input_page, guess.page_type, input_res)
    notify("page_type", 0.12, f"输入页初步判断：{guess.page_type}，后续按实际内容继续验证，不据此停止分析")
    parts = urlsplit(input_page.url)
    if parts.path in ("", "/", "/index.html", "/index.htm") and not parts.query:
        bundle.homepage = input_page
        bundle.homepage_url = input_page.url
    else:
        home_link = _find_homepage_link(input_page)
        if home_link and home_link != input_page.url:
            try:
                homepage, res = await _fetch_page(fetcher, home_link, purpose="网站首页")
                bundle.homepage = homepage
                bundle.homepage_url = homepage.url
                _record_sample(bundle.samples, homepage, "homepage", res)
            except AnalysisError as exc:
                bundle.limitations.append(str(exc))
        if bundle.homepage is None:
            root_url = bundle.root_url + "/"
            if root_url != input_page.url:
                try:
                    homepage, res = await _fetch_page(fetcher, root_url, purpose="网站首页")
                    bundle.homepage = homepage
                    bundle.homepage_url = homepage.url
                    _record_sample(bundle.samples, homepage, "homepage", res)
                except AnalysisError as exc:
                    bundle.limitations.append(str(exc))
        if bundle.homepage is None:
            bundle.homepage = input_page
            bundle.homepage_url = input_page.url

    homepage = bundle.homepage
    assert homepage is not None
    bundle.site_name = site_name_of(homepage, input_page)
    notify("homepage", 0.2, f"网站名称：{bundle.site_name}")
    bundle.structure.append(
        StructureEdge(from_url=bundle.homepage_url, to_url=input_page.url, relation="homepage")
    )

    # 1. 搜索接口
    keywords = ([test_keyword] if test_keyword.strip() else []) + sample_keywords(
        input_page, homepage
    )
    notify("search", 0.3, "正在发现并验证搜索接口…")
    search_entry = input_page if search_forms(input_page) else homepage
    bundle.search = await discover_search(fetcher, search_entry, test_keywords=keywords)
    if not bundle.search.supported and input_page.url != homepage.url:
        # 首页没有搜索时，输入页可能本身就是搜索页/接口页，再试一次
        notify("search", 0.36, "当前页未发现可用搜索，改从其他入口继续探测…")
        alternate = homepage if search_entry is input_page else input_page
        alt = await discover_search(fetcher, alternate, test_keywords=keywords)
        if alt.supported:
            bundle.search = alt
    if not bundle.search.supported:
        bundle.limitations.append(
            f"搜索功能不可用：{bundle.search.analysis.error or '未发现可用搜索接口'}"
        )
        notify("search", 0.38, f"搜索不可用：{bundle.search.analysis.error or '未发现接口'}")
    else:
        notify(
            "search",
            0.4,
            f"搜索接口可用（{bundle.search.analysis.method}，命中 {bundle.search.analysis.result_count} 本）",
        )
        bundle.structure.append(
            StructureEdge(
                from_url=bundle.homepage_url,
                to_url=bundle.search.result_url,
                relation="search",
            )
        )

    # 2. 样本小说
    candidate_urls: list[str] = []
    if bundle.search.supported:
        candidate_urls.extend(item.url for item in bundle.search.items if item.url)
        if bundle.search.json_books is not None:
            jb = bundle.search.json_books
            from app.rule_engine.legado_parse import RuleExecutor
            for item in jb.items[:4]:
                if bundle.search.book_url_rule:
                    value = RuleExecutor(json.dumps(item, ensure_ascii=False), bundle.search.result_url).execute(bundle.search.book_url_rule).first
                    if value:
                        candidate_urls.append(urljoin(bundle.search.result_url or homepage.url, value))
                    continue
                if jb.url_key and isinstance(item.get(jb.url_key), str):
                    candidate_urls.append(urljoin(homepage.url, item[jb.url_key]))
    candidate_urls.extend(url for _, url in extract_simple_book_links(homepage))
    # 页面分类不再筛掉候选，也不限制只尝试前两个地址。
    notify("detail", 0.45, "正在按内容证据探索详情、目录和正文…")
    discovery = SampleDiscovery(
        fetcher, settings, bundle.root_url,
        detail_url=detail_sample_url, toc_url=toc_sample_url, content_url=content_sample_url,
        on_progress=on_progress,
        search_samples=bundle.search.browser_book_names,
    )
    for candidate in candidate_urls:
        discovery.add(candidate, 95)
    home_response = input_res if homepage.url == input_page.url else FetchResult(
        url=homepage.url, final_url=homepage.url, status=200, text=homepage.html
    )
    choice = await discovery.run([(input_page, input_res), (homepage, home_response)], input_page.url)
    bundle.notes.extend(discovery.notes)
    if choice is None:
        # P2-1 / P3-2：HAR 抓包模式或显式开启实时浏览器 XHR 嗅探时，使用双样本差分挖掘公开 JSON 接口
        from app.crawler.har_fetcher import HarFetcher
        json_pool = None
        pool_label = ""
        if isinstance(fetcher, HarFetcher) and getattr(fetcher, "pages", None):
            json_pool = fetcher.pages
            pool_label = "HAR 双样本 JSON 接口"
        elif settings.enable_browser_sniffing and getattr(fetcher, "sniffed_har_pages", None):
            json_pool = fetcher.sniffed_har_pages
            pool_label = "浏览器实时嗅探双样本 JSON 接口"
        if json_pool:
            from app.analyzer.har_xhr import mine_har_xhr_apis
            mined = mine_har_xhr_apis(json_pool, bundle.root_url)
            bundle.notes.extend(mined.notes)
            if mined.ok and mined.detail_page is not None and mined.toc_page is not None and mined.content_page is not None:
                if mined.search is not None and not bundle.search.supported:
                    bundle.search = mined.search
                    bundle.limitations = [x for x in bundle.limitations if not x.startswith("搜索功能不可用")]
                    bundle.structure.append(
                        StructureEdge(from_url=bundle.homepage_url, to_url=mined.search.result_url, relation="search")
                    )
                bundle.detail_page = mined.detail_page
                bundle.second_detail_page = mined.second_detail_page
                bundle.detail_fields = mined.detail_fields
                bundle.second_detail_fields = mined.second_detail_fields
                bundle.detail_rules = mined.detail_rules
                bundle.toc_url = mined.toc_url
                bundle.toc_page = mined.toc_page
                bundle.toc = mined.toc
                bundle.content_page = mined.content_page
                bundle.second_content_page = mined.second_content_page
                bundle.content = mined.content
                bundle.second_content = mined.second_content
                for sample_page, role in (
                    (mined.detail_page, "book_detail"),
                    (mined.toc_page, "toc"),
                    (mined.content_page, "chapter"),
                ):
                    _record_sample(bundle.samples, sample_page, role, None)
                    bundle.samples[-1].roles = [role]
                bundle.structure.append(StructureEdge(from_url=homepage.url, to_url=mined.detail_page.url, relation="detail"))
                bundle.structure.append(StructureEdge(from_url=mined.detail_page.url, to_url=mined.toc_page.url, relation="toc"))
                bundle.structure.append(StructureEdge(from_url=mined.toc_page.url, to_url=mined.content_page.url, relation="chapter"))
                bundle.request_count = fetcher.request_count
                notify("rules", 0.95, f"已通过{pool_label}生成 Legado 解析规则…")
                return bundle
        found_content = any("chapter" in item.roles for item in discovery.pages.values())
        reason = "已找到正文，但尚未找到可关联的书籍详情" if found_content else "已访问候选页，但未找到足够的书籍详情证据"
        raise AnalysisError(
            reason + f"（探索 {len(discovery.visited)} 个地址）。请在高级选项中填写同一本书的详情、目录或正文样本地址；"
            "若页面只有动态加载外壳，可使用浏览器渲染或辅助 HTML。"
        )
    detail, toc_evidence, contents = choice
    for role, hint in discovery.hints.items():
        if hint:
            evidence = next((e for e in discovery.pages.values() if e.page.url.rstrip('/') == hint.rstrip('/')), None)
            if evidence is None or role not in evidence.roles:
                bundle.notes.append(f"手动样本未获得预期的 {role} 内容证据，未强制采用：{hint}")
            elif role == "chapter" and evidence not in contents:
                bundle.notes.append("手动正文样本与所选书籍目录缺少关联，已避免混用不同书籍的页面")
    bundle.detail_page, bundle.detail_fields = detail.page, detail.fields
    if toc_evidence:
        bundle.toc_page, bundle.toc = toc_evidence.page, toc_evidence.toc
        bundle.toc_url = "" if toc_evidence.page.url == detail.page.url else toc_evidence.page.url
        if not bundle.toc_url:
            bundle.notes.append("同一页面已同时确认详情与目录，不要求只能归属一种类型")
        elif not detail.fields.toc_url or detail.fields.toc_url.rstrip('/') != bundle.toc_url.rstrip('/'):
            # 从实际目录链接生成入口规则，避免把“开始阅读”误当成目录。
            from app.analyzer.detail import _find_anchor_by_href
            anchor = _find_anchor_by_href(detail.page, bundle.toc_url)
            if anchor is not None:
                detail.fields.toc_url, detail.fields.toc_el = bundle.toc_url, anchor
        bundle.structure.append(StructureEdge(from_url=detail.page.url, to_url=toc_evidence.page.url, relation="toc"))
        if bundle.toc.paginated and bundle.toc.next_toc_rule:
            notify("toc", 0.78, "正在抓取并合并目录分页…")
            extra_pages = await merge_paginated_toc(bundle.toc_page, bundle.toc, fetcher, max_pages=20)
            bundle.toc_extra_pages = extra_pages
            for extra_page in extra_pages:
                _record_sample(bundle.samples, extra_page, "toc", None)
                bundle.samples[-1].roles = ["toc"]
    else:
        bundle.limitations.append("详情已找到，但未确认同一本书的目录；请补充目录样本地址")
    if contents:
        bundle.content_page, bundle.content = contents[0].page, contents[0].content
        bundle.content_uses_browser = contents[0].response.used_browser
        if bundle.content_uses_browser:
            bundle.notes.append('正文通过浏览器动态加载；导出章节地址已加入 WebView 选项，阅读 APP 内仍需实测')
        if len(contents) >= 2:
            bundle.second_content_page, bundle.second_content = contents[1].page, contents[1].content
            # P1-3a/b：合并两章隐藏噪声并执行首尾窗口双章 Diff（若有第三章样本则纳入保留率验证）
            third_content = contents[2].content if len(contents) >= 3 else None
            if bundle.second_content and bundle.second_content.ok:
                for hidden_text in bundle.second_content.hidden_noise_texts:
                    if hidden_text and hidden_text not in bundle.content.hidden_noise_texts:
                        bundle.content.hidden_noise_texts.append(hidden_text)
                        escaped = re.escape(hidden_text)
                        if escaped not in bundle.content.replace_regex:
                            bundle.content.replace_regex.append(escaped)
                diff_patterns = diff_content_ad_noise(
                    bundle.content, bundle.second_content, third=third_content
                )
                for pat in diff_patterns:
                    if pat not in bundle.content.ad_diff_regex:
                        bundle.content.ad_diff_regex.append(pat)
                    if pat not in bundle.content.replace_regex:
                        bundle.content.replace_regex.append(pat)
                if diff_patterns:
                    from app.analyzer.body_quality import apply_replace_regex
                    bundle.content.cleaned_text = apply_replace_regex(
                        bundle.content.cleaned_text or bundle.content.text,
                        "\n".join(f"##{p}##" for p in diff_patterns),
                    )
                    bundle.notes.append(f"跨章节正文 Diff 自动识别 {len(diff_patterns)} 条重复模板广告句")
        # P1-3c：正文分页同章 ID 校验 + 实抓第 2 页闭环验证，防止将下一章误判为本章续页
        if bundle.content.paginated and bundle.content.next_page_url:
            toc_chapter_urls = {c.url for c in bundle.toc.real_chapters if c.url}
            if not is_same_chapter_next_page(
                bundle.content_page.url, bundle.content.next_page_url, toc_chapter_urls
            ):
                bundle.content.paginated = False
                bundle.content.next_page_url = ""
                bundle.content.notes.append("候选下一页链接不属于同一章节（疑似下一章），已取消正文分页规则")
            else:
                next_res = await fetcher.fetch(
                    bundle.content.next_page_url, allow_browser_fallback=False
                )
                if next_res.ok:
                    next_p = Page(next_res.text, next_res.final_url or bundle.content.next_page_url, encoding=next_res.encoding)
                    next_c = extract_content(next_p)
                    # 用同一正文选择器在第 2 页回放（兼容章节续页字数短于 120 字的真实场景）
                    from app.analyzer.body_quality import html_text as _body_html_text
                    from app.rule_engine.legado_parse import RuleExecutor as _PagExec
                    p2_vals = _PagExec(next_p.html, next_p.url).execute(f"{bundle.content.selector}@html").values
                    p2_text = _body_html_text("\n".join(p2_vals)) if p2_vals else (next_c.text if next_c.ok else "")
                    p2_chars = len(re.sub(r"\s+", "", p2_text))
                    p2_title = next_c.title or (
                        _PagExec(next_p.html, next_p.url).execute(bundle.content.title_selector).first
                        if bundle.content.title_selector
                        else ""
                    )
                    # 校验第 2 页不是下一章标题，且确实包含新的续页正文
                    next_ch_title = ""
                    if bundle.toc.real_chapters:
                        cur_norm = bundle.content_page.url.rstrip("/")
                        for idx_c, ch_item in enumerate(bundle.toc.real_chapters):
                            if ch_item.url.rstrip("/") == cur_norm and idx_c + 1 < len(bundle.toc.real_chapters):
                                next_ch_title = bundle.toc.real_chapters[idx_c + 1].title
                                break
                    is_next_chapter = bool(
                        next_ch_title and p2_title and re.sub(r"\s+", "", next_ch_title) == re.sub(r"\s+", "", p2_title)
                    )
                    if p2_chars >= 30 and not is_next_chapter and p2_text[:40] != bundle.content.text[:40]:
                        bundle.content_next_page = next_p
                        bundle.notes.append(f"正文分页闭环验证通过：已确认同章续页 {next_p.url}（{p2_chars} 字）")
                    else:
                        bundle.content.paginated = False
                        bundle.content.next_page_url = ""
                        bundle.content.notes.append("候选续页未通过同章正文闭环验证，已取消正文分页规则")
                else:
                    bundle.content.paginated = False
                    bundle.content.next_page_url = ""
                    bundle.content.notes.append("候选正文续页无法访问，已取消正文分页规则")
        bundle.structure.append(StructureEdge(
            from_url=bundle.toc_page.url if bundle.toc_page else detail.page.url,
            to_url=bundle.content_page.url, relation="chapter"))
    else:
        bundle.limitations.append("详情已找到，但未确认相关章节正文；请补充正文样本地址。已抓取的 HTML 可能未包含动态加载内容")
        bundle.content.notes.extend(note for note in discovery.notes if '中转' in note)
    for other in discovery.other_details(detail, toc_evidence):
        bundle.second_detail_page, bundle.second_detail_fields = other.page, other.fields
        break
    bundle.structure.append(StructureEdge(from_url=homepage.url, to_url=detail.page.url, relation="detail"))
    recorded = {s.url for s in bundle.samples}
    for evidence in discovery.pages.values():
        existing = next((s for s in bundle.samples if s.url == evidence.page.url), None)
        if existing:
            existing.roles = evidence.roles
            if evidence.roles:
                existing.page_type = evidence.roles[0]
        elif evidence.page.url not in recorded:
            _record_sample(bundle.samples, evidence.page, evidence.roles[0] if evidence.roles else "unknown", evidence.response)
            bundle.samples[-1].roles = evidence.roles
            recorded.add(evidence.page.url)
    bundle.notes.append(f"页面类型仅作提示；按真实提取与链接关系探索 {len(discovery.visited)} 个地址")
    entry_evidence = next((e for e in discovery.pages.values() if e.page.url == input_page.url), None)
    if entry_evidence and entry_evidence.roles:
        bundle.page_type.page_type = entry_evidence.roles[0]
        bundle.page_type.reasons.append("已根据实际提取确认页面用途，可同时承担详情和目录")
    if bundle.content.is_js:
        bundle.limitations.append("正文使用受限 JS 解码，本地等价模拟通过不代表 APP 实测，仍作为草稿")

    # 8. 发现页（可选）
    if enable_explore:
        notify("explore", 0.86, "正在识别分类/发现页…")
        kinds = _collect_explore_kinds(homepage)
        bundle.explore_kinds = kinds
        if kinds:
            try:
                page, res = await _fetch_page(fetcher, kinds[0].url, purpose="分类/发现页")
                list_result = extract_book_list(page)
                if list_result.items:
                    bundle.explore_page = page
                    raw = {"bookList": list_result.item_selector}
                    for key, field_rule in list_result.fields.items():
                        if field_rule.rule:
                            raw[key] = field_rule.rule
                    bundle.explore_rules = build_search_rules(raw)
                    _record_sample(bundle.samples, page, "category", res)
                else:
                    bundle.notes.append("发现页未解析到书籍列表，已跳过发现规则")
            except AnalysisError as exc:
                bundle.notes.append(f"发现页访问失败: {exc}")
        else:
            bundle.notes.append("网站没有发现分类/排行榜链接，跳过发现规则")
    if not bundle.explore_rules:
        bundle.limitations.append("发现功能未生成（不影响搜索与阅读）")

    # 9. 生成详情规则（结合结构化元数据与详情双书 Diff 裁决）
    if bundle.detail_page is not None:
        if getattr(bundle.detail_fields, "meta_conflicts", None):
            bundle.notes.extend(bundle.detail_fields.meta_conflicts)
        bundle.detail_rules = build_detail_rules(
            bundle.detail_page,
            bundle.detail_fields,
            second_page=bundle.second_detail_page,
            second_fields=bundle.second_detail_fields,
            site_name=bundle.site_name,
        )
        if detail.title_rule and not any(r.field == "name" and r.rule for r in bundle.detail_rules):
            from app.models.schemas import RuleCandidate
            bundle.detail_rules = [r for r in bundle.detail_rules if r.field != "name"]
            bundle.detail_rules.append(FieldRule(field="name", rule=detail.title_rule, confidence=.75,
                candidates=[RuleCandidate(field="name", rule=detail.title_rule, score=75)]))
        # 若经双书 Diff / 元数据裁决后纠正了书名/作者，同步刷新分析摘要字段
        from app.rule_engine.legado_parse import RuleExecutor as _RuleExecutor
        _exec = _RuleExecutor(bundle.detail_page.html, bundle.detail_page.url)
        for _fr in bundle.detail_rules:
            if not _fr.rule:
                continue
            _val = _exec.execute(_fr.rule).first
            if not _val:
                continue
            if _fr.field == "name":
                bundle.detail_fields.name = _val
            elif _fr.field == "author" and not bundle.detail_fields.author:
                bundle.detail_fields.author = _val
            elif _fr.field == "coverUrl" and not bundle.detail_fields.cover_url:
                bundle.detail_fields.cover_url = _val


    bundle.request_count = fetcher.request_count
    notify("rules", 0.95, "正在生成 Legado 解析规则…")
    bundle.notes.append(
        f"共访问 {fetcher.request_count} 次，分析耗时 {int((time.monotonic() - bundle.started_at) * 1000)} ms"
    )
    return bundle
