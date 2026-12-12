"""回归测试：卷名（isVolume）识别、目录倒序复杂重排与全量目录分页合并。"""

from __future__ import annotations

import pytest

from app.analyzer.content import extract_content
from app.analyzer.detail import build_detail_rules
from app.analyzer.extract import extract_detail_fields
from app.analyzer.page import Page
from app.analyzer.site import AnalysisBundle, analyze_site
from app.analyzer.toc import (
    extract_toc,
    merge_paginated_toc,
    read_toc_chapters,
    read_toc_pages,
    toc_rule_dict,
)
from app.core.config import Settings
from app.core.verification import is_source_verified
from app.crawler.http_client import FetchPolicy, FetchResult
from app.rule_engine.builder import build_book_source
from app.rule_engine.legado_parse import RuleExecutor, RuleNotSupported, split_toc_reorder_js
from app.services.source_service import test_source as run_test_source
from app.validator.rules_validator import RuleValidator

ROOT = "https://toc-advanced.example"
BODY_TEXT = "海风拂过安静的港湾，灯塔在暮色中依次亮起，旅人收拾行囊准备继续前行。" * 25


class FakeFetcher:
    """基于内存映射的异步测试抓取器，不触碰外部网络。"""

    def __init__(self, pages: dict[str, str], *, max_requests: int = 60):
        self.pages = pages
        self.policy = FetchPolicy(max_requests=max_requests)
        self.request_count = 0
        self.requested_urls: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def fetch(self, url: str, **kwargs) -> FetchResult:
        self.request_count += 1
        self.requested_urls.append(url)
        html = self.pages.get(url)
        if html is None:
            return FetchResult(url=url, final_url=url, status=404, error="HTTP 404")
        return FetchResult(
            url=url,
            final_url=url,
            status=200,
            text=html,
            content=html.encode("utf-8"),
            encoding="utf-8",
        )


def _make_validated_bundle(toc_page: Page, toc_extra_pages: list[Page] | None = None, toc=None) -> AnalysisBundle:
    detail_html = f"""
    <html><head><title>星海航志</title></head><body>
      <h1 class="book-name">星海航志</h1>
      <p class="book-author">作者：林舟</p>
      <div class="book-intro">少年乘船穿越风暴海域，绘制未知群岛海图的故事。</div>
      <a class="toc-link" href="{toc_page.url}">查看目录</a>
    </body></html>
    """
    detail = Page(detail_html, ROOT + "/book/1/")
    fields = extract_detail_fields(detail)
    toc = toc or extract_toc(toc_page)
    real = toc.ordered_real_chapters()
    ch1_url = real[0].url if real else ROOT + "/book/1/1.html"
    ch1_title = real[0].title if real else "第1章 出发"
    ch_html = f"<html><body><h1>{ch1_title}</h1><div id='content'><p>{BODY_TEXT}</p></div></body></html>"
    chapter = Page(ch_html, ch1_url)
    return AnalysisBundle(
        root_url=ROOT,
        input_url=ROOT + "/book/1/",
        site_name="星海测试站",
        detail_page=detail,
        detail_fields=fields,
        detail_rules=build_detail_rules(detail, fields),
        toc_url=toc_page.url,
        toc_page=toc_page,
        toc_extra_pages=toc_extra_pages or [],
        toc=toc,
        content_page=chapter,
        content=extract_content(chapter),
    )


# --------------------------------------------------------------------------
# 1. 规则模拟器基础增强（|| 回退、JSoup 自匹配、:contains、受控重排安全边界）
# --------------------------------------------------------------------------
def test_executor_supports_or_fallback_self_match_and_contains():
    html = """
    <dl id="list">
      <dt>第一卷 序幕</dt>
      <dd><a href="/book/1/1.html">第1章 开始</a></dd>
    </dl>
    <div class="pager"><a href="/book/1/toc?page=1">上一页</a><a href="/book/1/toc?page=2">下一页</a></div>
    """
    ex = RuleExecutor(html, ROOT + "/book/1/toc")
    items = ex.select_elements("#list > dt, #list > dd")
    assert len(items) == 2
    assert ex.execute_on_element(items[0], "a@text||text") == ["第一卷 序幕"]
    assert ex.execute_on_element(items[1], "a@text||text") == ["第1章 开始"]
    assert ex.execute_on_element(items[0], "dt@text") == ["第一卷 序幕"]
    assert ex.execute_on_element(items[1], "dt@text") == []
    assert ex.execute("div.pager a:contains(下一页)@href").first == ROOT + "/book/1/toc?page=2"


def test_dangerous_or_unknown_js_reorder_is_rejected():
    with pytest.raises(RuleNotSupported):
        split_toc_reorder_js("ul > li\n@js:/* legado-toc-reorder:page_local_reversed */\neval('1+1')")
    with pytest.raises(RuleNotSupported):
        split_toc_reorder_js("ul > li\n@js:/* unknown */\nresult")
    ex = RuleExecutor("<ul><li><a href='/1.html'>第1章</a></li></ul>", ROOT)
    assert ex.select_elements("ul > li\n@js:java.lang.Runtime.getRuntime()") == []


# --------------------------------------------------------------------------
# 2. 卷名（isVolume）识别与验证
# --------------------------------------------------------------------------
def test_dl_dt_dd_volumes_generate_is_volume_and_pass_validation():
    html = """
    <div id="list"><dl>
      <dt>第一卷 初入港湾</dt>
      <dd><a href="/book/1/1.html">第1章 启航</a></dd>
      <dd><a href="/book/1/2.html">第2章 迷雾</a></dd>
      <dt>第二卷 深海回响</dt>
      <dd><a href="/book/1/3.html">第3章 灯塔</a></dd>
      <dd><a href="/book/1/4.html">第4章 归途</a></dd>
    </dl></div>
    """
    page = Page(html, ROOT + "/book/1/toc")
    toc = extract_toc(page)
    assert toc.ok
    assert toc.volume_count == 2
    assert toc.chapter_count == 4
    rules = toc_rule_dict(toc)
    assert rules["isVolume"] == "dt@text"
    assert rules["chapterName"] == "a@text||text"

    entries, stats = read_toc_chapters(page, rules)
    assert stats["invalid_count"] == 0
    assert stats["volume_count"] == 2
    assert stats["chapter_count"] == 4
    assert [(e.title, e.is_volume) for e in entries] == [
        ("第一卷 初入港湾", True),
        ("第1章 启航", False),
        ("第2章 迷雾", False),
        ("第二卷 深海回响", True),
        ("第3章 灯塔", False),
        ("第4章 归途", False),
    ]

    bundle = _make_validated_bundle(page, toc=toc)
    source = build_book_source(bundle, Settings()).book_source
    report = RuleValidator(bundle).validate(source)
    toc_check = next(c for c in report.checks if c.name == "toc_list")
    assert toc_check.status == "passed"
    assert "2 个分卷" in toc_check.message
    assert is_source_verified(source, report)


def test_ul_inline_volume_items_keep_volumes_and_exclude_noise():
    html = """
    <ul class="chapters">
      <li class="vol-title">第一卷 序章</li>
      <li><a href="/book/1/1.html">第1章 海港</a></li>
      <li><a href="/book/1/2.html">第2章 船票</a></li>
      <li class="ad-row">广告位招租</li>
      <li class="vol-title">第二卷 远航</li>
      <li><a href="/book/1/3.html">第3章 风暴</a></li>
      <li><a href="/book/1/4.html">第4章 岛屿</a></li>
    </ul>
    """
    page = Page(html, ROOT + "/book/1/toc")
    toc = extract_toc(page)
    rules = toc_rule_dict(toc)
    assert toc.ok and toc.volume_count == 2 and toc.chapter_count == 4
    assert rules["isVolume"] == ".vol-title@text"
    assert ":not(.ad-row)" in rules["chapterList"]
    entries, stats = read_toc_chapters(page, rules)
    assert stats["invalid_count"] == 0
    assert [e.title for e in entries if e.is_volume] == ["第一卷 序章", "第二卷 远航"]


def test_ul_plain_li_volumes_without_class_use_regex_is_volume():
    html = """
    <ul class="chapters">
      <li>第一卷 起点</li>
      <li><a href="/book/1/1.html">第1章 初遇</a></li>
      <li><a href="/book/1/2.html">第2章 同行</a></li>
      <li>第二卷 终章</li>
      <li><a href="/book/1/3.html">第3章 抉择</a></li>
    </ul>
    """
    page = Page(html, ROOT + "/book/1/toc")
    toc = extract_toc(page)
    rules = toc_rule_dict(toc)
    assert toc.ok and toc.volume_count == 2 and toc.chapter_count == 3
    assert rules["isVolume"].startswith("text##")
    entries, stats = read_toc_chapters(page, rules)
    assert stats["invalid_count"] == 0
    assert [(e.title, e.is_volume) for e in entries] == [
        ("第一卷 起点", True),
        ("第1章 初遇", False),
        ("第2章 同行", False),
        ("第二卷 终章", True),
        ("第3章 抉择", False),
    ]


def test_multi_volume_nested_sections_merge_all_volumes():
    html = """
    <div id="catalog">
      <div class="volume-box">
        <h3 class="vol-name">第一卷 海风</h3>
        <ul class="vol-list">
          <li><a href="/book/1/1.html">第1章 出港</a></li>
          <li><a href="/book/1/2.html">第2章 暗礁</a></li>
          <li><a href="/book/1/3.html">第3章 补给</a></li>
        </ul>
      </div>
      <div class="volume-box">
        <h3 class="vol-name">第二卷 群星</h3>
        <ul class="vol-list">
          <li><a href="/book/1/4.html">第4章 夜航</a></li>
          <li><a href="/book/1/5.html">第5章 星图</a></li>
          <li><a href="/book/1/6.html">第6章 黎明</a></li>
        </ul>
      </div>
    </div>
    """
    page = Page(html, ROOT + "/book/1/toc")
    toc = extract_toc(page)
    rules = toc_rule_dict(toc)
    assert toc.ok
    assert toc.volume_count == 2
    assert toc.chapter_count == 6
    assert rules["isVolume"] == "h3.vol-name@text"
    entries, stats = read_toc_chapters(page, rules)
    assert stats["invalid_count"] == 0
    assert [e.title for e in entries] == [
        "第一卷 海风",
        "第1章 出港",
        "第2章 暗礁",
        "第3章 补给",
        "第二卷 群星",
        "第4章 夜航",
        "第5章 星图",
        "第6章 黎明",
    ]


# --------------------------------------------------------------------------
# 3. 目录倒序复杂重排
# --------------------------------------------------------------------------
def test_dl_leading_latest_section_stripped_with_pure_css_and_keeps_volumes():
    html = """
    <div id="list"><dl>
      <dt>《星海航志》最新章节</dt>
      <dd><a href="/book/1/4.html">第4章 终局</a></dd>
      <dd><a href="/book/1/3.html">第3章 决战</a></dd>
      <dt>第一卷 正文卷</dt>
      <dd><a href="/book/1/1.html">第1章 开始</a></dd>
      <dd><a href="/book/1/2.html">第2章 启程</a></dd>
      <dt>第二卷 尾声卷</dt>
      <dd><a href="/book/1/3.html">第3章 决战</a></dd>
      <dd><a href="/book/1/4.html">第4章 终局</a></dd>
    </dl></div>
    """
    page = Page(html, ROOT + "/book/1/toc")
    toc = extract_toc(page)
    rules = toc_rule_dict(toc)
    assert toc.ok and toc.order_mode == "leading_latest"
    assert "@js:" not in rules["chapterList"]
    assert rules["isVolume"] == "dt@text"
    entries, stats = read_toc_chapters(page, rules)
    assert stats["invalid_count"] == 0
    assert [(e.title, e.is_volume) for e in entries] == [
        ("第一卷 正文卷", True),
        ("第1章 开始", False),
        ("第2章 启程", False),
        ("第二卷 尾声卷", True),
        ("第3章 决战", False),
        ("第4章 终局", False),
    ]


def test_ul_leading_latest_duplicate_chapters_stripped_with_nth_css():
    items = [
        '<li><a href="/book/1/6.html">第6章 尾声</a></li>',
        '<li><a href="/book/1/5.html">第5章 高潮</a></li>',
        '<li><a href="/book/1/4.html">第4章 转折</a></li>',
    ] + [f'<li><a href="/book/1/{i}.html">第{i}章 正文{i}</a></li>' for i in range(1, 7)]
    page = Page('<ul class="chapters">' + "".join(items) + "</ul>", ROOT + "/book/1/toc")
    toc = extract_toc(page)
    rules = toc_rule_dict(toc)
    assert toc.ok and toc.order_mode == "leading_latest"
    assert "@js:" not in rules["chapterList"]
    entries, stats = read_toc_chapters(page, rules)
    assert stats["invalid_count"] == 0
    assert [e.title for e in entries] == [f"第{i}章 正文{i}" for i in range(1, 7)]


def test_url_numeric_id_descending_detects_reversed_toc_without_chapter_numbers():
    html = "<ul class='toc'>" + "".join(
        f'<li><a href="/book/1/{n}.html">海港纪事{chr(65 + idx)}</a></li>'
        for idx, n in enumerate((1005, 1004, 1003, 1002, 1001))
    ) + "</ul>"
    page = Page(html, ROOT + "/book/1/toc")
    toc = extract_toc(page)
    assert toc.ok and toc.reversed_order and toc.order_mode == "reversed"
    rules = toc_rule_dict(toc)
    assert rules["chapterList"].startswith("-")
    entries, _ = read_toc_chapters(page, rules)
    assert entries[0].url.endswith("/1001.html")
    assert entries[-1].url.endswith("/1005.html")


@pytest.mark.parametrize(
    "html_items,expected_mode",
    [
        (
            """
            <dt>第二卷 深海</dt>
            <dd><a href="/book/1/4.html">第4章 归航</a></dd>
            <dd><a href="/book/1/3.html">第3章 潮汐</a></dd>
            <dt>第一卷 浅湾</dt>
            <dd><a href="/book/1/2.html">第2章 航标</a></dd>
            <dd><a href="/book/1/1.html">第1章 启程</a></dd>
            """,
            "volume_all_reversed",
        ),
        (
            """
            <dt>第一卷 浅湾</dt>
            <dd><a href="/book/1/2.html">第2章 航标</a></dd>
            <dd><a href="/book/1/1.html">第1章 启程</a></dd>
            <dt>第二卷 深海</dt>
            <dd><a href="/book/1/4.html">第4章 归航</a></dd>
            <dd><a href="/book/1/3.html">第3章 潮汐</a></dd>
            """,
            "volume_chapters_reversed",
        ),
        (
            """
            <dt>第二卷 深海</dt>
            <dd><a href="/book/1/3.html">第3章 潮汐</a></dd>
            <dd><a href="/book/1/4.html">第4章 归航</a></dd>
            <dt>第一卷 浅湾</dt>
            <dd><a href="/book/1/1.html">第1章 启程</a></dd>
            <dd><a href="/book/1/2.html">第2章 航标</a></dd>
            """,
            "volume_blocks_reversed",
        ),
    ],
)
def test_complex_volume_reordering_keeps_volumes_before_their_chapters(html_items, expected_mode):
    page = Page(f"<div id='list'><dl>{html_items}</dl></div>", ROOT + "/book/1/toc")
    toc = extract_toc(page)
    rules = toc_rule_dict(toc)
    assert toc.ok and toc.order_mode == expected_mode
    assert f"legado-toc-reorder:{expected_mode}" in rules["chapterList"]
    assert not rules["chapterList"].startswith("-")

    entries, stats = read_toc_chapters(page, rules)
    assert stats["invalid_count"] == 0
    assert [(e.title, e.is_volume) for e in entries] == [
        ("第一卷 浅湾", True),
        ("第1章 启程", False),
        ("第2章 航标", False),
        ("第二卷 深海", True),
        ("第3章 潮汐", False),
        ("第4章 归航", False),
    ]

    bundle = _make_validated_bundle(page, toc=toc)
    draft = build_book_source(bundle, Settings())
    assert any("复杂倒序/分卷重排" in w for w in draft.warnings)
    report = RuleValidator(bundle).validate(draft.book_source)
    assert next(c for c in report.checks if c.name == "toc_list").status == "passed"
    # 诚实遵循项目验证标准：含 JS 规则不标 verified=True
    assert not is_source_verified(draft.book_source, report)


def test_chunk_reversed_mixed_order_sorts_by_chapter_number():
    order = [3, 2, 1, 6, 5, 4]
    html = "<ul class='toc'>" + "".join(
        f'<li><a href="/book/1/{n}.html">第{n}章 节选{n}</a></li>' for n in order
    ) + "</ul>"
    page = Page(html, ROOT + "/book/1/toc")
    toc = extract_toc(page)
    assert toc.ok and toc.order_mode == "chapter_number_asc"
    entries, stats = read_toc_chapters(page, toc_rule_dict(toc))
    assert stats["invalid_count"] == 0
    assert [e.title for e in entries] == [f"第{n}章 节选{n}" for n in range(1, 7)]


# --------------------------------------------------------------------------
# 4. 全量目录分页合并（链式、下拉框、去重、防循环、预算截断、跨页倒序）
# --------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_paginated_toc_full_merge_dedup_and_stable_next_selector():
    p1_url = ROOT + "/book/1/toc?page=1"
    p2_url = ROOT + "/book/1/toc?page=2"
    p3_url = ROOT + "/book/1/toc?page=3"
    # 注意：第 2 页比第 1 页多了“上一页”链接，且第 2 页开头重复包含第 3 章以测试跨页去重
    pages = {
        p1_url: f"""
        <ul class="chapters">
          <li><a href="/book/1/1.html">第1章 开篇</a></li>
          <li><a href="/book/1/2.html">第2章 相遇</a></li>
          <li><a href="/book/1/3.html">第3章 远行</a></li>
        </ul>
        <div class="pager"><a href="{p2_url}">下一页</a></div>
        """,
        p2_url: f"""
        <ul class="chapters">
          <li><a href="/book/1/3.html">第3章 远行</a></li>
          <li><a href="/book/1/4.html">第4章 暗流</a></li>
          <li><a href="/book/1/5.html">第5章 试炼</a></li>
        </ul>
        <div class="pager"><a href="{p1_url}">上一页</a><a href="{p3_url}">下一页</a></div>
        """,
        p3_url: f"""
        <ul class="chapters">
          <li><a href="/book/1/6.html">第6章 破局</a></li>
          <li><a href="/book/1/7.html">第7章 归航</a></li>
        </ul>
        <div class="pager"><a href="{p2_url}">上一页</a></div>
        """,
    }
    first = Page(pages[p1_url], p1_url)
    toc = extract_toc(first)
    assert toc.ok and toc.paginated
    assert ":contains(下一页)" in toc.next_toc_rule

    fetcher = FakeFetcher(pages)
    extra = await merge_paginated_toc(first, toc, fetcher, max_pages=10)
    assert len(extra) == 2
    assert toc.merged_pages == 3
    assert toc.pagination_complete is True
    assert toc.chapter_count == 7
    assert toc.duplicate_urls == 1
    assert [c.title for c in toc.chapters] == [
        "第1章 开篇",
        "第2章 相遇",
        "第3章 远行",
        "第4章 暗流",
        "第5章 试炼",
        "第6章 破局",
        "第7章 归航",
    ]

    bundle = _make_validated_bundle(first, toc_extra_pages=extra, toc=toc)
    source = build_book_source(bundle, Settings()).book_source
    report = RuleValidator(bundle).validate(source)
    toc_check = next(c for c in report.checks if c.name == "toc_list")
    page_check = next(c for c in report.checks if c.name == "toc_pagination")
    assert toc_check.status == "passed" and toc_check.details["pages_merged"] == 3
    assert toc_check.details["count"] == 7
    assert page_check.status == "passed" and "已完整合并 3 页" in page_check.message
    assert is_source_verified(source, report)


@pytest.mark.asyncio
async def test_select_dropdown_toc_pagination_merges_all_pages():
    p1_url = ROOT + "/book/1/toc_1.html"
    p2_url = ROOT + "/book/1/toc_2.html"
    p3_url = ROOT + "/book/1/toc_3.html"
    select_html = f"""
    <select class="page-select">
      <option value="{p1_url}">第1页</option>
      <option value="{p2_url}">第2页</option>
      <option value="{p3_url}">第3页</option>
    </select>
    """
    pages = {
        p1_url: "<ul class='chapters'>" + "".join(f"<li><a href='/book/1/{i}.html'>第{i}章</a></li>" for i in (1, 2, 3)) + "</ul>" + select_html,
        p2_url: "<ul class='chapters'>" + "".join(f"<li><a href='/book/1/{i}.html'>第{i}章</a></li>" for i in (4, 5, 6)) + "</ul>" + select_html,
        p3_url: "<ul class='chapters'>" + "".join(f"<li><a href='/book/1/{i}.html'>第{i}章</a></li>" for i in (7, 8)) + "</ul>" + select_html,
    }
    first = Page(pages[p1_url], p1_url)
    toc = extract_toc(first)
    assert toc.paginated and toc.next_toc_rule.endswith("option@value")
    extra = await merge_paginated_toc(first, toc, FakeFetcher(pages))
    assert len(extra) == 2
    assert toc.chapter_count == 8
    assert toc.pagination_complete is True


@pytest.mark.asyncio
async def test_paginated_toc_cycle_and_budget_truncation_are_safe():
    p1_url = ROOT + "/book/1/toc?p=1"
    p2_url = ROOT + "/book/1/toc?p=2"
    # 循环分页：p2 的下一页回指 p1
    cycle_pages = {
        p1_url: f"<ul class='chapters'><li><a href='/1/1.html'>第1章</a></li><li><a href='/1/2.html'>第2章</a></li><li><a href='/1/3.html'>第3章</a></li></ul><a class='next-toc' href='{p2_url}'>下一页</a>",
        p2_url: f"<ul class='chapters'><li><a href='/1/4.html'>第4章</a></li><li><a href='/1/5.html'>第5章</a></li><li><a href='/1/6.html'>第6章</a></li></ul><a class='next-toc' href='{p1_url}'>下一页</a>",
    }
    first = Page(cycle_pages[p1_url], p1_url)
    toc = extract_toc(first)
    fetcher = FakeFetcher(cycle_pages)
    extra = await merge_paginated_toc(first, toc, fetcher, max_pages=10)
    assert len(extra) == 1
    assert fetcher.request_count == 1
    assert toc.chapter_count == 6
    assert toc.pagination_complete is True

    # 预算截断：5 页目录限制 max_pages=3
    chain_pages = {}
    for idx in range(1, 6):
        u = f"{ROOT}/book/2/toc?p={idx}"
        nxt = f"<a class='next-toc' href='{ROOT}/book/2/toc?p={idx + 1}'>下一页</a>" if idx < 5 else ""
        items = "".join(f"<li><a href='/2/{(idx - 1) * 3 + j}.html'>第{(idx - 1) * 3 + j}章</a></li>" for j in range(1, 4))
        chain_pages[u] = f"<ul class='chapters'>{items}</ul>{nxt}"
    first2 = Page(chain_pages[f"{ROOT}/book/2/toc?p=1"], f"{ROOT}/book/2/toc?p=1")
    toc2 = extract_toc(first2)
    extra2 = await merge_paginated_toc(first2, toc2, FakeFetcher(chain_pages), max_pages=3)
    assert len(extra2) == 2
    assert toc2.merged_pages == 3
    assert toc2.chapter_count == 9
    assert toc2.pagination_complete is False


@pytest.mark.asyncio
async def test_cross_page_global_reversed_vs_page_local_reversed():
    # A. 全局倒序：P1=[6,5,4], P2=[3,2,1] -> 使用 `-` 全局反序，合并后 [1..6]，零 JS
    g1, g2 = ROOT + "/g/toc?p=1", ROOT + "/g/toc?p=2"
    g_pages = {
        g1: f"<ul class='chapters'><li><a href='/g/6.html'>第6章</a></li><li><a href='/g/5.html'>第5章</a></li><li><a href='/g/4.html'>第4章</a></li></ul><a class='next-toc' href='{g2}'>下一页</a>",
        g2: "<ul class='chapters'><li><a href='/g/3.html'>第3章</a></li><li><a href='/g/2.html'>第2章</a></li><li><a href='/g/1.html'>第1章</a></li></ul>",
    }
    first_g = Page(g_pages[g1], g1)
    toc_g = extract_toc(first_g)
    extra_g = await merge_paginated_toc(first_g, toc_g, FakeFetcher(g_pages))
    rules_g = toc_rule_dict(toc_g)
    assert toc_g.reversed_order and rules_g["chapterList"].startswith("-")
    assert "@js:" not in rules_g["chapterList"]
    merged_g, _ = read_toc_pages([first_g, *extra_g], rules_g)
    assert [c.title for c in merged_g] == [f"第{i}章" for i in range(1, 7)]

    # B. 页间正序、每页内倒序：P1=[3,2,1], P2=[6,5,4] -> 必须用 page_local_reversed，合并后 [1..6]
    l1, l2 = ROOT + "/l/toc?p=1", ROOT + "/l/toc?p=2"
    l_pages = {
        l1: f"<ul class='chapters'><li><a href='/l/3.html'>第3章</a></li><li><a href='/l/2.html'>第2章</a></li><li><a href='/l/1.html'>第1章</a></li></ul><a class='next-toc' href='{l2}'>下一页</a>",
        l2: "<ul class='chapters'><li><a href='/l/6.html'>第6章</a></li><li><a href='/l/5.html'>第5章</a></li><li><a href='/l/4.html'>第4章</a></li></ul>",
    }
    first_l = Page(l_pages[l1], l1)
    toc_l = extract_toc(first_l)
    extra_l = await merge_paginated_toc(first_l, toc_l, FakeFetcher(l_pages))
    rules_l = toc_rule_dict(toc_l)
    assert toc_l.order_mode == "page_local_reversed"
    assert "legado-toc-reorder:page_local_reversed" in rules_l["chapterList"]
    assert not rules_l["chapterList"].startswith("-")
    merged_l, _ = read_toc_pages([first_l, *extra_l], rules_l)
    assert [c.title for c in merged_l] == [f"第{i}章" for i in range(1, 7)]


@pytest.mark.asyncio
async def test_e2e_analyze_site_and_existing_source_retest_with_volumes_and_pagination():
    home_url = ROOT + "/"
    detail_url = ROOT + "/book/1/"
    toc1_url = ROOT + "/book/1/toc?page=1"
    toc2_url = ROOT + "/book/1/toc?page=2"
    pages = {
        home_url: f"""
        <html><head><title>星海测试站</title></head><body>
          <div class="logo"><a href="{home_url}">星海测试站</a></div>
          <form action="{ROOT}/search" method="get"><input name="q"><button>搜索</button></form>
          <div class="book-list"><div class="book-item"><h3><a href="{detail_url}">星海航志</a></h3><p>作者：林舟</p></div></div>
        </body></html>
        """,
        f"{ROOT}/search?q=%E6%98%9F%E6%B5%B7%E8%88%AA%E5%BF%97": f"""
        <html><body><div class="book-list">
          <div class="book-item"><h3 class="book-title"><a href="{detail_url}">星海航志</a></h3><p class="book-author">作者：林舟</p></div>
          <div class="book-item"><h3 class="book-title"><a href="{ROOT}/book/2/">星海航志外传</a></h3><p class="book-author">作者：林舟</p></div>
        </div></body></html>
        """,
        detail_url: f"""
        <html><head><title>星海航志</title></head><body>
          <h1 class="book-name">星海航志</h1>
          <p class="book-author">作者：林舟</p>
          <div class="book-intro">这是一段足够长的小说简介，讲述航海者穿越群星与海雾的冒险故事。</div>
          <a class="toc-link" href="{toc1_url}">查看完整目录</a>
        </body></html>
        """,
        toc1_url: f"""
        <html><head><title>星海航志 目录</title></head><body>
          <div id="list"><dl>
            <dt>第一卷 初航</dt>
            <dd><a href="{ROOT}/book/1/1.html">第1章 港口晨雾</a></dd>
            <dd><a href="{ROOT}/book/1/2.html">第2章 风帆起锚</a></dd>
            <dd><a href="{ROOT}/book/1/3.html">第3章 远海星光</a></dd>
          </dl></div>
          <div class="pager"><a class="next-toc" href="{toc2_url}">下一页</a></div>
        </body></html>
        """,
        toc2_url: f"""
        <html><head><title>星海航志 目录 第2页</title></head><body>
          <div id="list"><dl>
            <dt>第二卷 深渊</dt>
            <dd><a href="{ROOT}/book/1/4.html">第4章 暗礁海域</a></dd>
            <dd><a href="{ROOT}/book/1/5.html">第5章 灯塔遗迹</a></dd>
          </dl></div>
          <div class="pager"><a class="prev-toc" href="{toc1_url}">上一页</a></div>
        </body></html>
        """,
        f"{ROOT}/book/1/1.html": f"<html><body><h1>第1章 港口晨雾</h1><div id='content'><p>{BODY_TEXT}</p></div></body></html>",
        f"{ROOT}/book/1/2.html": f"<html><body><h1>第2章 风帆起锚</h1><div id='content'><p>{BODY_TEXT} 第二章补充内容。</p></div></body></html>",
    }
    settings = Settings(test_mode=True, allowed_test_hosts=["toc-advanced.example"])
    fetcher = FakeFetcher(pages)
    bundle = await analyze_site(home_url, fetcher, settings, test_keyword="星海航志", enable_explore=False)
    assert bundle.toc.ok
    assert bundle.toc.merged_pages == 2
    assert bundle.toc.chapter_count == 5
    assert bundle.toc.volume_count == 2
    assert bundle.toc.is_volume_rule == "dt@text"

    source = build_book_source(bundle, settings).book_source
    assert source["ruleToc"]["isVolume"] == "dt@text"
    report = RuleValidator(bundle).validate(source)
    assert is_source_verified(source, report)

    site_view = bundle.to_site_analysis(source)
    assert site_view.toc.chapter_count == 5
    assert site_view.toc.volume_count == 2
    assert site_view.toc.merged_pages == 2
    assert site_view.toc.first_chapters[0].is_volume is True

    # 独立复用已有书源检测：确认第一项为卷名时仍能跳过卷名测正文，且自动合并 2 页目录
    retest_fetcher = FakeFetcher(pages)
    retest = await run_test_source(source, settings, test_mode=True, keyword="星海航志", fetcher=retest_fetcher)
    toc_check = next(c for c in retest.report.checks if c.name == "source_toc")
    content_check = next(c for c in retest.report.checks if c.name == "source_content")
    assert toc_check.status == "passed"
    assert toc_check.details["pages_merged"] == 2
    assert toc_check.details["volume_count"] == 2
    assert content_check.status == "passed"
    assert retest.verified is True
