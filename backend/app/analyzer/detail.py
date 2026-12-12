"""小说详情页字段规则生成。

对每个字段生成多个候选（语义 class、标签文本、meta、JSON-LD），
用本地规则模拟器在真实页面上执行，并与启发式提取出的期望值比对打分。
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from bs4 import Tag

from app.analyzer.content import ContentResult
from app.analyzer.extract import DetailFields, is_noise_text
from app.analyzer.page import Page, clean_text
from app.models.schemas import FieldRule, RuleCandidate
from app.rule_engine.css_selectors import selector_complexity, unique_selector
from app.rule_engine.legado_parse import RuleExecutor

_WS_RE = re.compile(r"[\s\u3000]+")
_PUNCT = "，。！？；：、“”‘’·.,!?;:"


def _norm(value: str) -> str:
    value = _WS_RE.sub("", value or "")
    return value.strip(_PUNCT)


def _matches(expected: str, got: str) -> bool:
    e, g = _norm(expected), _norm(got)
    if not e or not g:
        return False
    return e == g or e in g or g in e or (len(e) > 6 and e[:6] in g)


def _rule_for(page: Page, element: Tag | None, getter: str = "text", transform: str = "") -> str:
    if element is None:
        return ""
    selector = unique_selector(page.soup, element)
    if not selector:
        return ""
    return f"{selector}@{getter}{transform}"


def _candidate(
    page: Page,
    executor: RuleExecutor,
    field: str,
    rule: str,
    expected: str,
    *,
    getter: str,
    second_executor: RuleExecutor | None = None,
    site_name: str = "",
) -> RuleCandidate | None:
    if not rule:
        return None
    check = executor.execute(rule)
    if check.error and not check.values:
        return RuleCandidate(
            field=field,
            rule=rule,
            kind="css",
            score=0.0,
            reasons=[f"本地执行失败: {check.error}"],
        )
    values = check.values
    first_val = values[0] if values else ""
    best_match = any(_matches(expected, v) for v in values) if expected else False
    score = 0.0
    reasons: list[str] = []
    if values:
        score += 40
        reasons.append(f"命中 {len(values)} 个值")
    if best_match:
        score += 35
        reasons.append("与页面语义提取结果一致")
    if len(values) == 1:
        score += 10
    elif len(values) > 3:
        score -= min(30, len(values) * 2)
        reasons.append("命中过多，可能包含无关内容")
    if expected and not best_match:
        score -= 15
        reasons.append("与期望值不一致")

    # 站点专用 og:novel:* 元数据跨版面稳定，轻度加分
    if "og:novel:" in rule and values:
        score += 6
        reasons.append("小说站专用结构化元数据")

    # 面包屑导航（如“站名 > 分类 > 书名”）作为书名时显著降权，让纯净书名/og:novel:book_name 胜出
    if field == "name" and first_val and (">" in first_val or "»" in first_val):
        score -= 40
        reasons.append("书名候选包含面包屑路径，已降权")

    # 站名 / 噪声词显式惩罚（保护 name 与 author 不命中站名）
    norm_site = _norm(site_name)
    norm_first = _norm(first_val)
    if norm_site and norm_first and field in ("name", "author"):
        if norm_first == norm_site:
            score -= 70
            reasons.append("命中站点名称，已降权")
    if field == "author" and first_val and is_noise_text(first_val):
        score -= 60
        reasons.append("作者候选命中导航/噪声词，已降权")

    # P1-2 详情双书 DOM Diff 跨页裁决
    if second_executor is not None and values:
        second_check = second_executor.execute(rule)
        second_val = second_check.first
        norm_second = _norm(second_val)
        if not second_val:
            score -= 15
            reasons.append("第二本详情页未命中")
        elif field in ("name", "intro"):
            # 两本不同书的书名/简介若完全相同，判定为全站模板常量（如页头站名 h1）
            if norm_first and norm_second == norm_first:
                score -= 80
                reasons.append("NAME_CONSTANT_ACROSS_BOOKS: 两本详情页提取结果完全相同，疑似模板常量")
            else:
                score += 25
                reasons.append("跨两本详情页结果各异，确认非模板常量")
        elif field == "author":
            # 负向保护：两本书允许同一作者，绝不因值相同淘汰；仅校验非空且非站名/噪声
            if norm_site and norm_second == norm_site:
                score -= 70
                reasons.append("第二本详情页命中站点名称，已降权")
            elif is_noise_text(second_val):
                score -= 60
                reasons.append("第二本详情页命中噪声词，已降权")
            else:
                score += 15
                reasons.append("第二本详情页稳定命中作者")
        elif field == "coverUrl":
            if norm_second and norm_second != norm_first:
                score += 15
                reasons.append("跨两本详情页封面各异")
            elif norm_second and norm_second == norm_first and "logo" in second_val.lower():
                score -= 45
                reasons.append("两本详情页命中同一站标图，已降权")

    score -= selector_complexity(rule) * 2
    return RuleCandidate(
        field=field,
        rule=rule,
        kind="css",
        score=round(min(98.0, max(0.0, score)), 2),
        match_count=len(values),
        sample_values=[v[:120] for v in values[:3]],
        reasons=reasons,
    )


def _field_rule(
    page: Page,
    executor: RuleExecutor,
    field: str,
    candidates: list[tuple[str, str, str]],
    expected: str,
    *,
    second_executor: RuleExecutor | None = None,
    site_name: str = "",
) -> FieldRule:
    """candidates: [(rule, getter, 说明)]。"""
    rule = FieldRule(field=field)
    seen: set[str] = set()
    for candidate_rule, getter, note in candidates:
        if not candidate_rule or candidate_rule in seen:
            continue
        seen.add(candidate_rule)
        cand = _candidate(
            page,
            executor,
            field,
            candidate_rule,
            expected,
            getter=getter,
            second_executor=second_executor,
            site_name=site_name,
        )
        if cand is None:
            continue
        if note:
            cand.reasons.append(note)
        rule.candidates.append(cand)
    rule.candidates.sort(key=lambda c: c.score, reverse=True)
    if rule.candidates:
        top = rule.candidates[0]
        rule.rule = top.rule if top.score > 0 else ""
        rule.confidence = round(min(0.99, top.score / 95), 2) if top.score else 0.0
        cross_ok = any(
            "确认非模板常量" in r or "稳定命中" in r or "封面各异" in r
            for r in top.reasons
        )
        rule.verified_pages = 2 if (second_executor is not None and cross_ok) else (1 if top.score >= 50 else 0)
        rule.total_pages = 2 if second_executor is not None else 1
    return rule


def _needs_label_strip(el: Tag | None, pattern: str) -> bool:
    if el is None:
        return False
    return bool(re.search(pattern, clean_text(el.get_text(" "))))


def build_detail_rules(
    page: Page,
    fields: DetailFields,
    *,
    second_page: Page | None = None,
    second_fields: DetailFields | None = None,
    site_name: str = "",
) -> list[FieldRule]:
    executor = RuleExecutor(page.html, page.url)
    second_executor = RuleExecutor(second_page.html, second_page.url) if second_page is not None else None
    rules: list[FieldRule] = []

    meta_rules = getattr(fields, "meta_rules", None) or {}
    author_transform = (
        r"##作者\s*[:：]\s*"
        if _needs_label_strip(fields.author_el, r"作\s*者\s*[:：]")
        else ""
    )
    kind_transform = (
        r"##(?:分类|类别|类型)\s*[:：]\s*"
        if _needs_label_strip(fields.kind_el, r"(?:分类|类别|类型)\s*[:：]")
        else ""
    )

    # 收集次级标题候选（当页头 h1 占为站名时，保证候选池有足够替代选择器参与双书 Diff）
    extra_title_candidates: list[tuple[str, str, str]] = []
    for sel in (".book-title", ".book-name", "#bookname", ".bookname", "h2"):
        el = page.soup.select_one(sel)
        if isinstance(el, Tag):
            extra_title_candidates.append((_rule_for(page, el), "text", f"页面标题候选 {sel}"))

    rules.append(
        _field_rule(
            page,
            executor,
            "name",
            [
                (meta_rules.get("name", ""), "content", "结构化 Meta 书名"),
                (_rule_for(page, fields.name_el), "text", "标题元素"),
                *extra_title_candidates,
                ('meta[property="og:novel:book_name"]@content', "content", "OG 小说书名"),
                ('meta[property="og:title"]@content', "content", "Open Graph 标题"),
                ("h1@text", "text", "首个 h1"),
            ],
            fields.name,
            second_executor=second_executor,
            site_name=site_name,
        )
    )
    rules.append(
        _field_rule(
            page,
            executor,
            "author",
            [
                (meta_rules.get("author", ""), "content", "结构化 Meta 作者"),
                (
                    _rule_for(page, fields.author_el, transform=author_transform),
                    "text",
                    "作者标签",
                ),
                ('meta[property="og:novel:author"]@content', "content", "OG 小说作者"),
                ('meta[name="author"]@content', "content", "meta 作者"),
                ('meta[property="book:author"]@content', "content", "Open Graph 作者"),
            ],
            fields.author,
            second_executor=second_executor,
            site_name=site_name,
        )
    )
    rules.append(
        _field_rule(
            page,
            executor,
            "intro",
            [
                (
                    _rule_for(
                        page,
                        fields.intro_el,
                        transform=r"##^(?:内容)?简介\s*[:：]\s*",
                    ),
                    "text",
                    "简介容器",
                ),
                (meta_rules.get("intro", ""), "content", "结构化 Meta 简介"),
                ("#intro@text", "text", "常见简介 id"),
                (".intro@text", "text", "常见简介 class"),
                ('meta[property="og:description"]@content', "content", "OG 描述"),
                ('meta[name="description"]@content', "content", "meta 描述"),
            ],
            fields.intro,
            second_executor=second_executor,
            site_name=site_name,
        )
    )
    rules.append(
        _field_rule(
            page,
            executor,
            "kind",
            [
                (meta_rules.get("kind", ""), "content", "结构化 Meta 分类"),
                (
                    _rule_for(
                        page,
                        fields.kind_el,
                        transform=kind_transform,
                    ),
                    "text",
                    "分类标签",
                ),
                ('meta[property="og:novel:category"]@content', "content", "OG 小说分类"),
                (".book-category@text", "text", "分类 class"),
            ],
            fields.kind,
            second_executor=second_executor,
            site_name=site_name,
        )
    )
    rules.append(
        _field_rule(
            page,
            executor,
            "coverUrl",
            [
                (_rule_for(page, fields.cover_el, getter="src"), "src", "封面图"),
                (meta_rules.get("cover_url", ""), "content", "结构化 Meta 封面"),
                ('meta[property="og:image"]@content', "content", "OG 图片"),
                (".book-cover img@src", "src", "封面容器"),
            ],
            fields.cover_url,
            second_executor=second_executor,
            site_name=site_name,
        )
    )
    rules.append(
        _field_rule(
            page,
            executor,
            "lastChapter",
            [
                (meta_rules.get("last_chapter", ""), "content", "结构化 Meta 最新章节"),
                (_rule_for(page, fields.last_chapter_el), "text", "最新章节"),
                ('meta[property="og:novel:latest_chapter_name"]@content', "content", "OG 最新章节"),
                (".latest-chapter a@text", "text", "最新章节 class"),
                ("#latest@text", "text", "最新章节 id"),
            ],
            fields.last_chapter,
            second_executor=second_executor,
            site_name=site_name,
        )
    )
    rules.append(
        _field_rule(
            page,
            executor,
            "tocUrl",
            [
                (_rule_for(page, fields.toc_el, getter="href"), "href", "目录链接"),
                (meta_rules.get("toc_url", ""), "content", "结构化 Meta 目录地址"),
                ("a.toc-link@href", "href", "目录 class"),
                ("#toc@href", "href", "目录 id"),
            ],
            fields.toc_url,
            second_executor=second_executor,
            site_name=site_name,
        )
    )
    if fields.word_count:
        rules.append(
            _field_rule(
                page,
                executor,
                "wordCount",
                [
                    (
                        _rule_for(
                            page,
                            fields.word_count_el,
                            transform=r"##(?:字数|总字数)\s*[:：]\s*",
                        ),
                        "text",
                        "字数标签",
                    )
                ],
                fields.word_count,
            )
        )
    if fields.update_time:
        rules.append(
            _field_rule(
                page,
                executor,
                "updateTime",
                [
                    (
                        _rule_for(
                            page,
                            fields.update_time_el
                            if hasattr(fields, "update_time_el")
                            else None,
                        ),
                        "text",
                        "更新时间",
                    )
                ],
                fields.update_time,
            )
        )
    return [r for r in rules if r.rule or r.candidates]


def detail_rule_dict(rules: list[FieldRule]) -> dict[str, str]:
    mapping = {
        "name": "name",
        "author": "author",
        "intro": "intro",
        "kind": "kind",
        "lastChapter": "lastChapter",
        "coverUrl": "coverUrl",
        "tocUrl": "tocUrl",
        "wordCount": "wordCount",
        "updateTime": "updateTime",
    }
    out: dict[str, str] = {}
    for rule in rules:
        key = mapping.get(rule.field)
        if key and rule.rule:
            out[key] = rule.rule
    return out


def _noise_regex(content: ContentResult) -> str:
    extra = {re.escape(t) for t in content.hidden_noise_texts if t} | set(content.ad_diff_regex)
    patterns = [p for p in content.replace_regex if p and "##" not in p and p not in extra]
    if not patterns:
        return ""
    return "(?:" + "|".join(patterns) + ")"


def _replace_regex_lines(content: ContentResult) -> str:
    """将隐藏干扰节点与跨章 Diff 广告句按 Legado 3.25 replaceRegex 规范逐行导出。"""
    patterns: list[str] = []
    for text in content.hidden_noise_texts:
        if text:
            escaped = re.escape(text)
            if "##" not in escaped and escaped not in patterns:
                patterns.append(escaped)
    for pat in content.ad_diff_regex:
        if pat and "##" not in pat and pat not in patterns:
            patterns.append(pat)
    if not patterns:
        return ""
    return "\n".join(f"##{p}##" for p in patterns)


def _next_content_rule_for(page: Page, anchor: Tag, expected_url: str) -> str:
    """构造正文下一页选择器：优先绑定分页文案（如 :contains(下一页)），防止末页变成“下一章”串章。"""
    selector = unique_selector(page.soup, anchor)
    if not selector:
        return ""
    label = clean_text(anchor.get_text())
    page_keyword = ""
    for kw in ("下一页", "下页", "下一頁", "继续阅读"):
        if kw in label:
            page_keyword = kw
            break
    if page_keyword and ":contains(" not in selector:
        guarded = f"{selector}:contains({page_keyword})@href"
        got = RuleExecutor(page.html, page.url).execute(guarded).first
        if got and got.rstrip("/") == expected_url.rstrip("/"):
            return guarded
        # 兜底：若选择器末段带复杂伪类，退到简单 a:contains(...)
        simple_guarded = f"a:contains({page_keyword})@href"
        got_simple = RuleExecutor(page.html, page.url).execute(simple_guarded).first
        if got_simple and got_simple.rstrip("/") == expected_url.rstrip("/"):
            return simple_guarded
    return f"{selector}@href"


def build_content_rules(page: Page, content: ContentResult) -> dict[str, str]:
    if not content.ok:
        return {}
    if content.is_js and content.js_rule:
        rules: dict[str, str] = {"content": content.js_rule}
        if content.title_selector:
            rules["title"] = content.title_selector
        return rules
    if getattr(content, "content_rule", ""):
        rules = {"content": content.content_rule}
        replace_regex = _replace_regex_lines(content)
        if replace_regex:
            rules["replaceRegex"] = replace_regex
        if content.title_selector:
            rules["title"] = content.title_selector
        return rules
    if not content.selector:
        return {}
    rule = f"{content.selector}@html"
    noise = _noise_regex(content)
    if noise:
        # Legado 中内容规则末尾的 ##匹配 表示从结果中删除匹配文本
        rule += f"##{noise}"
    rules: dict[str, str] = {"content": rule}
    replace_regex = _replace_regex_lines(content)
    if replace_regex:
        rules["replaceRegex"] = replace_regex
    if content.title_selector:
        rules["title"] = content.title_selector
    if content.paginated and content.next_page_url:
        anchor = _find_anchor_by_href(page, content.next_page_url)
        if anchor is not None:
            next_rule = _next_content_rule_for(page, anchor, content.next_page_url)
            if next_rule:
                rules["nextContentUrl"] = next_rule
    return rules


def _find_anchor_by_href(page: Page, href: str) -> Tag | None:
    target = href.rstrip("/")
    for a in page.soup.find_all("a", href=True):
        absolute = page.absolute(str(a.get("href", "")))
        if absolute.rstrip("/") == target:
            return a
    return None


def build_search_rules(rule_dict: dict[str, str]) -> dict[str, str]:
    """只保留 Legado SearchRule 支持的字段，并保证 bookList 存在。"""
    allowed = (
        "bookList",
        "name",
        "author",
        "intro",
        "kind",
        "lastChapter",
        "updateTime",
        "bookUrl",
        "coverUrl",
        "wordCount",
    )
    return {k: v for k, v in rule_dict.items() if k in allowed and v}


def build_explore_rules(rule_dict: dict[str, str]) -> dict[str, str]:
    allowed = (
        "bookList",
        "name",
        "author",
        "intro",
        "kind",
        "lastChapter",
        "updateTime",
        "bookUrl",
        "coverUrl",
        "wordCount",
    )
    return {k: v for k, v in rule_dict.items() if k in allowed and v}


def absolute_or_empty(page: Page, url: str) -> str:
    return page.absolute(url) if url else ""


def url_path_depth(url: str) -> int:
    return len([s for s in urlsplit(url).path.split("/") if s])
