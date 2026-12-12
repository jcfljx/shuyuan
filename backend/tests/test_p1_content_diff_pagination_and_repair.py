"""P1-3（隐藏噪声 + 正文双章 Diff + 同章分页闭环）与 P1-4（失败原因驱动的多路径修复）专项测试。"""

from __future__ import annotations

import copy

from app.analyzer.body_quality import evaluate_content_rule
from app.analyzer.content import (
    diff_content_ad_noise,
    extract_content,
    is_same_chapter_next_page,
)
from app.analyzer.detail import build_content_rules, build_detail_rules
from app.analyzer.extract import extract_detail_fields
from app.analyzer.page import Page
from app.analyzer.site import AnalysisBundle
from app.analyzer.toc import extract_toc
from app.core.config import Settings
from app.repair.repairer import repair_rule_candidates
from app.rule_engine.builder import build_book_source
from app.rule_engine.legado_parse import RuleExecutor
from app.validator.rules_validator import RuleValidator


def test_hidden_noise_validator_detection_and_targeted_repair():
    root = "https://hidden-unit.test"
    detail_html = """<!doctype html><html><body>
      <h1>星海拾遗</h1><p>作者：林墨</p>
      <div class="intro">一段足够长的原创测试简介内容用于详情字段解析。</div>
      <div class="listmain"><dl>
        <dd><a href="/book/1/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/1/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/1/3.html">第三章 静水观测厅</a></dd>
      </dl></div>
    </body></html>"""
    ch_html = """<!doctype html><html><body>
      <h1>第一章 归墟之始</h1>
      <div id="content">
        <p>归墟海的潮水在子夜时分缓缓退去，露出礁石上被海盐侵蚀的古旧刻度。<span style="display:none">隐藏水印XYZ77</span></p>
        <p>林墨蹲下身，用手电照亮那枚嵌在石缝里的黄铜罗盘，表盘已经生出淡淡铜绿。<span class="ghost" style="font-size:0">防盗插字QWE66</span></p>
        <p>他合上随身携带的航海笔记，把最后一行观测记录圈出来，远处渔火在薄雾里明灭不定。</p>
      </div>
    </body></html>"""

    detail_page = Page(detail_html, f"{root}/book/1/")
    ch_page = Page(ch_html, f"{root}/book/1/1.html")
    content = extract_content(ch_page)
    assert content.ok
    assert "隐藏水印XYZ77" in content.hidden_noise_texts
    assert "防盗插字QWE66" in content.hidden_noise_texts

    c_rules = build_content_rules(ch_page, content)
    assert "replaceRegex" in c_rules
    assert "tag!" not in c_rules["content"] and "@p" not in c_rules["content"]
    body = evaluate_content_rule(ch_page, c_rules["content"], replace_regex=c_rules["replaceRegex"])
    assert body.ok
    assert "隐藏水印XYZ77" not in body.text
    assert "防盗插字QWE66" not in body.text

    # 故意移除 replaceRegex，验证 validator 检出 CONTENT_HAS_HIDDEN_NOISE 且 repairer 自动修复
    bundle = AnalysisBundle(
        input_url=detail_page.url,
        root_url=root,
        site_name="测试书屋",
        detail_page=detail_page,
        detail_fields=extract_detail_fields(detail_page),
        toc_page=detail_page,
        toc=extract_toc(detail_page),
        content_page=ch_page,
        content=content,
    )
    bundle.detail_rules = build_detail_rules(detail_page, bundle.detail_fields)
    source = build_book_source(bundle, Settings()).book_source
    broken = copy.deepcopy(source)
    broken["ruleContent"].pop("replaceRegex", None)

    report = RuleValidator(bundle).validate(broken)
    clean_check = next(c for c in report.checks if c.name == "content_clean")
    assert clean_check.status == "failed"
    assert "CONTENT_HAS_HIDDEN_NOISE" in clean_check.details.get("failure_codes", [])

    repaired, actions = repair_rule_candidates(bundle, broken, report.checks)
    assert any(a.success and a.field == "ruleContent.replaceRegex" for a in actions)
    repaired_report = RuleValidator(bundle).validate(repaired)
    assert next(c for c in repaired_report.checks if c.name == "content_clean").status == "passed"


def test_diff_content_ad_noise_preserves_short_dialogue_and_checks_retention():
    ad = "星岚整理校对无错版，书友们记得加入书签防止走失。"
    dialogue = "“今夜风急，小心行船，莫要偏离航标。”"
    p1 = Page(
        f"""<html><body><h1>第一章</h1><div id="content">
        <p>{ad}</p><p>嗯。</p><p>{dialogue}</p>
        <p>归墟海的潮水在子夜时分缓缓退去，露出礁石上被海盐侵蚀的古旧刻度，黄铜罗盘指针微微颤动。</p>
        <p>林墨合上航海笔记，把最后一行观测记录圈出来，远处的渔火在薄雾里明灭不定，潮声拍打堤岸。</p>
        <p>半个月前在旧书肆买下的残页，此刻终于与眼前的暗礁地形严丝合缝地对上了，海风带着铁锈气息拂面而来。</p>
        <p>他知道。</p></div></body></html>""",
        "https://diff.test/1.html",
    )
    p2 = Page(
        f"""<html><body><h1>第二章</h1><div id="content">
        <p>{ad}</p><p>嗯。</p><p>{dialogue}</p>
        <p>黎明前的薄雾笼罩着整座浅湾，木船顺着退潮形成的暗流悄然滑出港口，油灯在海风里轻轻摇晃。</p>
        <p>水手收紧帆索，轻声提醒前方水势渐急，必须赶在正午涨潮前穿过那道古老的石门遗迹。</p>
        <p>随着阳光穿透云层，海面浮现出一排隐约可见的石柱遗迹，宛如沉睡千年的水下长廊在晨光中苏醒。</p>
        <p>他知道。</p></div></body></html>""",
        "https://diff.test/2.html",
    )
    p3 = Page(
        f"""<html><body><h1>第三章</h1><div id="content">
        <p>{ad}</p>
        <p>正午将近，木船稳稳停靠在石柱环抱的静水湾内，岸边石阶由整块青灰岩凿成，历尽风霜却依旧平整。</p>
        <p>推开沉重的圆顶观测厅石门，正中的石台上整齐摆放着三卷封存完好的青铜星册与观测手稿。</p>
        <p>林墨轻轻拂去封泥上的细沙，意识到关于归墟古航道的真正秘密此刻才刚刚揭开序幕，微风拂过石廊。</p>
        </div></body></html>""",
        "https://diff.test/3.html",
    )
    c1, c2, c3 = extract_content(p1), extract_content(p2), extract_content(p3)
    patterns = diff_content_ad_noise(c1, c2, third=c3)
    assert len(patterns) == 1
    assert "星岚整理校对无错版" in patterns[0]
    assert not any("嗯" in pat or "他知道" in pat or "今夜风急" in pat for pat in patterns)


def test_same_chapter_pagination_guard_and_contains_selector():
    toc_urls = {
        "https://paged.test/book/1/1.html",
        "https://paged.test/book/1/2.html",
        "https://paged.test/book/1/3.html",
    }
    assert is_same_chapter_next_page("https://paged.test/book/1/1.html", "https://paged.test/book/1/1_2.html", toc_urls)
    assert is_same_chapter_next_page("https://paged.test/book/1/1_2.html", "https://paged.test/book/1/1_3.html", toc_urls)
    assert is_same_chapter_next_page("https://paged.test/book/1/1.html?page=1", "https://paged.test/book/1/1.html?page=2", toc_urls)
    assert not is_same_chapter_next_page("https://paged.test/book/1/1_3.html", "https://paged.test/book/1/2.html", toc_urls)
    assert not is_same_chapter_next_page("https://paged.test/book/1/1.html", "https://paged.test/book/1/2.html", toc_urls)

    page1 = Page(
        """<html><body><h1>第一章 (1/2)</h1>
        <div id="content"><p>归墟海的潮水在子夜时分缓缓退去，露出礁石上被海盐侵蚀的古旧刻度，黄铜罗盘指针微微颤动。</p>
        <p>林墨合上随身携带的航海笔记，把最后一行观测记录圈出来，远处渔火在薄雾里明灭不定，潮声拍打堤岸。</p>
        <p>半个月前在旧书肆买下的残页，此刻终于与眼前的暗礁地形严丝合缝地对上了，风从海面吹来带着微凉潮气。</p></div>
        <div class="nav"><a class="next-btn" href="/book/1/1_2.html">下一页</a></div></body></html>""",
        "https://paged.test/book/1/1.html",
    )
    page2 = Page(
        """<html><body><h1>第一章 (2/2)</h1>
        <div id="content"><p>续页正文记录了石槽里的星盘刻度与拓印过程。</p></div>
        <div class="nav"><a class="next-btn" href="/book/1/2.html">下一章</a></div></body></html>""",
        "https://paged.test/book/1/1_2.html",
    )
    c1 = extract_content(page1)
    rules = build_content_rules(page1, c1)
    next_rule = rules.get("nextContentUrl", "")
    assert ":contains(下一页)" in next_rule
    assert RuleExecutor(page1.html, page1.url).execute(next_rule).first == "https://paged.test/book/1/1_2.html"
    # 末页按钮文字变为“下一章”，规则必须返回空，不串入第二章
    assert RuleExecutor(page2.html, page2.url).execute(next_rule).first == ""


def test_repairer_fixes_constant_site_name_rule_using_failure_codes():
    root = "https://repair-name.test"
    d1_html = """<!doctype html><html><body>
      <div class="banner"><h1>云帆书屋</h1></div>
      <h2 class="book-title">星海拾遗</h2><p>作者：林墨</p>
      <div class="intro">归墟古航道与黄铜罗盘交织出的海上探索故事，记录一段跨越潮汐的旅程。</div>
      <div class="listmain"><dl>
        <dd><a href="/book/1/1.html">第一章 归墟之始</a></dd>
        <dd><a href="/book/1/2.html">第二章 浅湾出航</a></dd>
        <dd><a href="/book/1/3.html">第三章 静水观测厅</a></dd>
      </dl></div>
    </body></html>"""
    d2_html = """<!doctype html><html><body>
      <div class="banner"><h1>云帆书屋</h1></div>
      <h2 class="book-title">白鹭旧闻</h2><p>作者：苏晚晴</p>
      <div class="intro">由一卷旧山水舆图牵出的古驿站寻访笔记，描绘雨后山城的清雅往事。</div>
    </body></html>"""
    ch_html = """<!doctype html><html><body>
      <h1>第一章 归墟之始</h1>
      <div id="content">
        <p>归墟海的潮水在子夜时分缓缓退去，露出礁石上被海盐侵蚀的古旧刻度，黄铜罗盘指针微微颤动。</p>
        <p>林墨合上随身携带的航海笔记，把最后一行观测记录圈出来，远处渔火在薄雾里明灭不定，潮声拍打堤岸。</p>
      </div>
    </body></html>"""
    p1 = Page(d1_html, f"{root}/book/1/")
    p2 = Page(d2_html, f"{root}/book/2/")
    cp = Page(ch_html, f"{root}/book/1/1.html")
    bundle = AnalysisBundle(
        input_url=p1.url,
        root_url=root,
        site_name="云帆书屋",
        detail_page=p1,
        detail_fields=extract_detail_fields(p1),
        second_detail_page=p2,
        second_detail_fields=extract_detail_fields(p2),
        toc_page=p1,
        toc=extract_toc(p1),
        content_page=cp,
        content=extract_content(cp),
    )
    bundle.detail_rules = build_detail_rules(p1, bundle.detail_fields, second_page=p2, site_name="云帆书屋")
    source = build_book_source(bundle, Settings()).book_source

    # 故意把书名规则破坏为常量 h1@text
    broken = copy.deepcopy(source)
    broken["ruleBookInfo"]["name"] = "h1@text"
    report = RuleValidator(bundle).validate(broken)
    assert "NAME_MISMATCH_SITE_NAME" in next(c for c in report.checks if c.name == "detail_name").details["failure_codes"]
    assert "NAME_CONSTANT_ACROSS_BOOKS" in next(c for c in report.checks if c.name == "detail_cross_page").details["failure_codes"]

    repaired, actions = repair_rule_candidates(bundle, broken, report.checks)
    assert any(a.success and a.field == "ruleBookInfo.name" for a in actions)
    assert RuleExecutor(p1.html, p1.url).execute(repaired["ruleBookInfo"]["name"]).first == "星海拾遗"
    assert RuleExecutor(p2.html, p2.url).execute(repaired["ruleBookInfo"]["name"]).first == "白鹭旧闻"
