"""P1-1（og:novel / JSON-LD 真值锚点）与 P1-2（详情双书 Diff）专项单元测试。"""

from __future__ import annotations

import json

from app.analyzer.detail import build_detail_rules
from app.analyzer.extract import extract_detail_fields
from app.analyzer.page import Page
from app.rule_engine.legado_parse import RuleExecutor


def test_json_ld_acts_as_anchor_and_exports_native_css_not_js():
    ld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "Book",
            "name": "星海拾遗",
            "author": {"@type": "Person", "name": "林墨"},
            "description": "归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐的旅程。",
            "image": "https://example.test/covers/1.jpg",
        },
        ensure_ascii=False,
    )
    html = f"""<!doctype html>
    <html><head>
      <title>详情</title>
      <script type="application/ld+json">{ld}</script>
    </head><body>
      <section class="book-card">
        <div class="title-box">星海拾遗</div>
        <div class="writer-box">林墨</div>
        <div class="summary-box">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐的旅程。</div>
      </section>
    </body></html>"""
    page = Page(html, "https://example.test/book/1/")
    fields = extract_detail_fields(page)
    assert fields.name == "星海拾遗"
    assert fields.author == "林墨"
    assert fields.anchor_values["name"] == "星海拾遗"

    rules = {r.field: r for r in build_detail_rules(page, fields)}
    assert rules["name"].rule and "@js:" not in rules["name"].rule
    assert rules["author"].rule and "@js:" not in rules["author"].rule
    exec_ = RuleExecutor(html, page.url)
    assert exec_.execute(rules["name"].rule).first == "星海拾遗"
    assert exec_.execute(rules["author"].rule).first == "林墨"


def test_cross_book_diff_eliminates_constant_h1_without_og_or_logo_class():
    # 故意不提供 og:novel 和 logo class，纯靠 P1-2 双书 Diff 淘汰常量 h1
    html1 = """<!doctype html><html><body>
      <div class="banner"><h1>云帆书屋</h1></div>
      <div class="main">
        <h2 class="book-title">星海拾遗</h2>
        <p>作者：林墨</p>
        <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐的旅程。</div>
      </div>
    </body></html>"""
    html2 = """<!doctype html><html><body>
      <div class="banner"><h1>云帆书屋</h1></div>
      <div class="main">
        <h2 class="book-title">白鹭旧闻</h2>
        <p>作者：苏晚晴</p>
        <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div>
      </div>
    </body></html>"""
    p1 = Page(html1, "https://example.test/book/1/")
    p2 = Page(html2, "https://example.test/book/2/")
    f1 = extract_detail_fields(p1)
    f2 = extract_detail_fields(p2)
    rules = {
        r.field: r
        for r in build_detail_rules(p1, f1, second_page=p2, second_fields=f2, site_name="云帆书屋")
    }
    name_rule = rules["name"]
    assert RuleExecutor(html1, p1.url).execute(name_rule.rule).first == "星海拾遗"
    assert RuleExecutor(html2, p2.url).execute(name_rule.rule).first == "白鹭旧闻"
    assert name_rule.verified_pages == 2
    h1_cand = next(c for c in name_rule.candidates if c.rule == "h1@text")
    assert any("NAME_CONSTANT_ACROSS_BOOKS" in reason for reason in h1_cand.reasons)


def test_meta_conflict_is_recorded_and_resolved_by_cross_book_diff():
    html1 = """<!doctype html><html><head>
      <meta property="og:novel:book_name" content="星海拾遗" />
      <meta property="og:novel:author" content="林墨" />
    </head><body>
      <div class="banner"><h1>全站公告横幅</h1></div>
      <p>作者：林墨</p>
      <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐的旅程。</div>
    </body></html>"""
    html2 = """<!doctype html><html><head>
      <meta property="og:novel:book_name" content="白鹭旧闻" />
      <meta property="og:novel:author" content="苏晚晴" />
    </head><body>
      <div class="banner"><h1>全站公告横幅</h1></div>
      <p>作者：苏晚晴</p>
      <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div>
    </body></html>"""
    p1 = Page(html1, "https://example.test/book/1/")
    p2 = Page(html2, "https://example.test/book/2/")
    f1 = extract_detail_fields(p1)
    assert any(c.startswith("META_CONFLICT:name(") for c in f1.meta_conflicts)
    rules = {r.field: r for r in build_detail_rules(p1, f1, second_page=p2)}
    assert rules["name"].rule == 'meta[property="og:novel:book_name"]@content'
    assert RuleExecutor(html1, p1.url).execute(rules["name"].rule).first == "星海拾遗"
    assert RuleExecutor(html2, p2.url).execute(rules["name"].rule).first == "白鹭旧闻"


def test_same_author_across_two_books_is_preserved():
    html1 = """<!doctype html><html><body>
      <h1>星海拾遗</h1><p>作者：沈砚</p>
      <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐的旅程。</div>
    </body></html>"""
    html2 = """<!doctype html><html><body>
      <h1>白鹭旧闻</h1><p>作者：沈砚</p>
      <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div>
    </body></html>"""
    p1 = Page(html1, "https://example.test/book/1/")
    p2 = Page(html2, "https://example.test/book/2/")
    rules = {
        r.field: r
        for r in build_detail_rules(p1, extract_detail_fields(p1), second_page=p2, site_name="墨韵轩")
    }
    author_rule = rules["author"]
    assert author_rule.verified_pages == 2
    assert RuleExecutor(html1, p1.url).execute(author_rule.rule).first == "沈砚"
    assert RuleExecutor(html2, p2.url).execute(author_rule.rule).first == "沈砚"
