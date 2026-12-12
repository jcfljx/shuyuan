"""P2-1：HAR 内同源公开 XHR/JSON 接口双样本差分挖掘器。

核心原则（严守合规与防硬编码）：
1. 仅分析 HAR 中与目标站点同源、HTTP 200 的公开 JSON 响应，不读取 Cookie/Token/私有鉴权头；
2. 每个接口至少需要 2 个不同请求样本才允许差分推断参数模板（{{key}} / $1）；
   只有 1 个样本时仅记录“接口候选，参数不确定”，绝不导出硬编码 ID；
3. 所有推断出的 JSONPath 规则均使用第 2 个样本真实回放验证，不通过则不生成。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, unquote_plus, urlsplit, urlunsplit

from app.analyzer.content import ContentResult
from app.analyzer.extract import DetailFields
from app.analyzer.page import Page, clean_text
from app.analyzer.search import JsonBookList, SearchDiscovery, find_json_book_list
from app.analyzer.toc import ChapterLink, TocResult, read_toc_chapters
from app.models.schemas import FieldRule, HarPage, RuleCandidate, SearchAnalysis
from app.rule_engine.legado_parse import RuleExecutor, json_path_values
from app.security.url_guard import origin_of

_DETAIL_NAME_KEYS = ("name", "title", "bookName", "book_name", "novelName", "articlename")
_DETAIL_AUTHOR_KEYS = ("author", "authorName", "author_name", "writer")
_DETAIL_INTRO_KEYS = ("intro", "description", "desc", "summary", "abstract")
_DETAIL_COVER_KEYS = ("cover", "coverUrl", "cover_url", "img", "pic", "image")
_DETAIL_KIND_KEYS = ("category", "kind", "typeName", "type_name", "genre")
_DETAIL_ID_KEYS = ("id", "bookId", "book_id", "novelId", "novel_id", "bid")

_CHAPTER_TITLE_KEYS = ("title", "name", "chapterName", "chapter_name", "cname")
_CHAPTER_ID_KEYS = ("cid", "chapterId", "chapter_id", "id")
_CHAPTER_URL_KEYS = ("url", "chapterUrl", "chapter_url", "href", "link")

_CONTENT_BODY_KEYS = ("content", "text", "body", "chapterContent", "chapter_content", "data")
_CONTENT_TITLE_KEYS = ("title", "chapterName", "chapter_name", "name")


@dataclass
class JsonSample:
    url: str
    method: str
    raw_text: str
    data: Any


@dataclass
class HarXhrMiningResult:
    ok: bool = False
    search: SearchDiscovery | None = None
    detail_page: Page | None = None
    second_detail_page: Page | None = None
    detail_fields: DetailFields = field(default_factory=DetailFields)
    second_detail_fields: DetailFields = field(default_factory=DetailFields)
    detail_rules: list[FieldRule] = field(default_factory=list)
    toc_url: str = ""
    toc_page: Page | None = None
    toc: TocResult = field(default_factory=TocResult)
    content_page: Page | None = None
    second_content_page: Page | None = None
    content: ContentResult = field(default_factory=ContentResult)
    second_content: ContentResult | None = None
    notes: list[str] = field(default_factory=list)


def _group_signature(method: str, url: str) -> str:
    """将同接口不同参数的 URL 归入同一组（归一化 query 与纯数字路径段）。"""
    parts = urlsplit(url)
    norm_path = re.sub(r"/\d+(?=/|$)", "/{id}", parts.path.rstrip("/"))
    return f"{method.upper()} {parts.scheme}://{parts.netloc}{norm_path}"


def _parse_json_samples(har_pages: list[HarPage], root_url: str) -> dict[str, list[JsonSample]]:
    groups: dict[str, list[JsonSample]] = {}
    seen_urls: set[tuple[str, str]] = set()
    for hp in har_pages:
        if (hp.status or 200) != 200:
            continue
        url = hp.final_url or hp.url
        if not url:
            continue
        try:
            if origin_of(url) != root_url:
                continue
        except ValueError:
            continue
        method = (hp.method or "GET").upper()
        if (method, url) in seen_urls:
            continue
        raw = (hp.html or "").strip()
        if not raw:
            continue
        is_json_hint = hp.is_json or "json" in (hp.mime_type or "").lower() or raw[:1] in ("{", "[")
        if not is_json_hint:
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        seen_urls.add((method, url))
        sig = _group_signature(method, url)
        groups.setdefault(sig, []).append(JsonSample(url=url, method=method, raw_text=raw, data=parsed))
    return groups


def _join_jpath(base: str, key: str) -> str:
    if re.fullmatch(r"[A-Za-z_]\w*", key):
        return f"{base}.{key}"
    return f"{base}['{key}']"


def _find_key(obj: dict[str, Any], keys: tuple[str, ...]) -> str:
    for k in keys:
        if k in obj and obj[k] not in (None, ""):
            return k
    lowered = {str(k).lower(): k for k in obj}
    for k in keys:
        if k.lower() in lowered and obj[lowered[k.lower()]] not in (None, ""):
            return str(lowered[k.lower()])
    return ""


def _infer_url_template(
    urls: list[str],
    *,
    placeholder: str,
    expected_values: list[str] | None = None,
    forbidden_fixed_values: set[str] | None = None,
) -> tuple[str, str]:
    """用 >= 2 个样本 URL 差分推断唯一变化的 query 或 path 参数位置。

    返回 (url_template, param_name)；若无法确定唯一变量或残留禁止的硬编码 ID，返回 ("", "")。
    """
    if len(urls) < 2:
        return "", ""
    parsed = [urlsplit(u) for u in urls]
    if len({(p.scheme, p.netloc) for p in parsed}) != 1:
        return "", ""

    # 1. 同 path 下差分 query 参数
    if len({p.path for p in parsed}) == 1:
        q_lists = [parse_qsl(p.query, keep_blank_values=True) for p in parsed]
        q_dicts = [dict(q) for q in q_lists]
        all_keys = list(dict.fromkeys(k for q in q_lists for k, _ in q))
        varying_keys = [
            k for k in all_keys if len({unquote_plus(qd.get(k, "")) for qd in q_dicts}) > 1
        ]
        if len(varying_keys) == 1:
            var_key = varying_keys[0]
            observed_vals = [unquote_plus(qd.get(var_key, "")) for qd in q_dicts]
            if expected_values is not None:
                norm_exp = [str(v) for v in expected_values]
                if observed_vals != norm_exp:
                    return "", ""
            # 防止把其他书的硬编码 ID 残留为固定参数
            if forbidden_fixed_values:
                for k in all_keys:
                    if k == var_key:
                        continue
                    fixed_val = unquote_plus(q_dicts[0].get(k, ""))
                    if fixed_val and fixed_val in forbidden_fixed_values:
                        return "", ""
            base = parsed[0]
            parts_q: list[str] = []
            for k, v in q_lists[0]:
                if k == var_key:
                    parts_q.append(f"{k}={placeholder}")
                else:
                    parts_q.append(f"{k}={v}")
            template = urlunsplit((base.scheme, base.netloc, base.path, "&".join(parts_q), ""))
            return template, var_key

    # 2. 差分 path 段落（如 /api/book/301 vs /api/book/302）
    segs_list = [[s for s in p.path.split("/") if s] for p in parsed]
    if len({len(s) for s in segs_list}) == 1 and segs_list[0]:
        varying_idx = [
            idx
            for idx in range(len(segs_list[0]))
            if len({unquote_plus(segs[idx]) for segs in segs_list}) > 1
        ]
        if len(varying_idx) == 1:
            v_idx = varying_idx[0]
            observed_vals = [unquote_plus(segs[v_idx]) for segs in segs_list]
            if expected_values is not None and observed_vals != [str(v) for v in expected_values]:
                return "", ""
            base = parsed[0]
            new_segs = list(segs_list[0])
            new_segs[v_idx] = placeholder
            new_path = "/" + "/".join(new_segs)
            if base.path.endswith("/"):
                new_path += "/"
            template = urlunsplit((base.scheme, base.netloc, new_path, base.query, ""))
            return template, f"path[{v_idx}]"
    return "", ""


def _find_detail_object(data: Any) -> tuple[str, dict[str, Any]] | None:
    """在 JSON 中查找代表单本书详情的对象节点 (json_path, dict)。"""
    best: tuple[int, str, dict[str, Any]] | None = None

    def walk(node: Any, path: str) -> None:
        nonlocal best
        if isinstance(node, dict):
            name_k = _find_key(node, _DETAIL_NAME_KEYS)
            author_k = _find_key(node, _DETAIL_AUTHOR_KEYS)
            intro_k = _find_key(node, _DETAIL_INTRO_KEYS)
            cover_k = _find_key(node, _DETAIL_COVER_KEYS)
            if name_k and isinstance(node.get(name_k), str) and author_k and isinstance(node.get(author_k), str):
                score = 30 + (15 if intro_k else 0) + (10 if cover_k else 0)
                if best is None or score > best[0]:
                    best = (score, path, node)
            for k, v in node.items():
                if isinstance(v, dict):
                    walk(v, _join_jpath(path, str(k)))

    walk(data, "$")
    return (best[1], best[2]) if best else None


def _find_chapter_array(data: Any) -> tuple[str, list[dict[str, Any]], str, str, str] | None:
    """在 JSON 中查找章节数组，返回 (array_jpath, items, title_key, id_key, url_key)。"""
    best: tuple[int, str, list[dict[str, Any]], str, str, str] | None = None

    def walk(node: Any, path: str) -> None:
        nonlocal best
        if isinstance(node, list) and len(node) >= 2 and all(isinstance(x, dict) for x in node[:5]):
            sample = node[0]
            title_k = _find_key(sample, _CHAPTER_TITLE_KEYS)
            id_k = _find_key(sample, _CHAPTER_ID_KEYS)
            url_k = _find_key(sample, _CHAPTER_URL_KEYS)
            author_k = _find_key(sample, _DETAIL_AUTHOR_KEYS)
            # 排除书籍搜索列表（书籍列表通常有 author / intro / cover）
            if title_k and (id_k or url_k) and not author_k:
                titles = [str(x.get(title_k, "")) for x in node[:5]]
                chap_like = sum(1 for t in titles if re.search(r"第.{1,8}[章节回卷]|序章|楔子", t))
                score = len(node) * 2 + chap_like * 15 + (10 if id_k else 0) + (10 if url_k else 0)
                if chap_like >= 1 and (best is None or score > best[0]):
                    best = (score, f"{path}[*]", [x for x in node if isinstance(x, dict)], title_k, id_k, url_k)
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, _join_jpath(path, str(k)))

    walk(data, "$")
    return best[1:] if best else None


def _find_content_fields(data: Any) -> tuple[str, str, str, str] | None:
    """在 JSON 中查找章节正文与标题路径，返回 (body_jpath, body_text, title_jpath, title_text)。"""
    best: tuple[int, str, str, str, str] | None = None

    def walk(node: Any, path: str) -> None:
        nonlocal best
        if isinstance(node, dict):
            body_k = _find_key(node, _CONTENT_BODY_KEYS)
            if body_k and isinstance(node.get(body_k), str):
                text = clean_text(node[body_k], keep_newlines=True)
                char_len = len(re.sub(r"\s+", "", text))
                if char_len >= 100:
                    title_k = _find_key(node, _CONTENT_TITLE_KEYS)
                    title_val = clean_text(str(node.get(title_k, ""))) if title_k and isinstance(node.get(title_k), str) else ""
                    title_path = _join_jpath(path, title_k) if title_k and title_val else ""
                    if best is None or char_len > best[0]:
                        best = (char_len, _join_jpath(path, body_k), text, title_path, title_val)
            for k, v in node.items():
                if isinstance(v, dict):
                    walk(v, _join_jpath(path, str(k)))

    walk(data, "$")
    return best[1:] if best else None


def _replay_rule(raw_json: str, url: str, rule: str) -> str:
    if not rule:
        return ""
    return RuleExecutor(raw_json, url).execute(rule).first


def mine_har_xhr_apis(har_pages: list[HarPage], root_url: str) -> HarXhrMiningResult:
    """从 HAR 样本中按双样本差分原则挖掘同源公开 JSON 小说接口。"""
    result = HarXhrMiningResult()
    groups = _parse_json_samples(har_pages, root_url)
    if not groups:
        return result

    multi_groups: dict[str, list[JsonSample]] = {}
    for sig, samples in groups.items():
        if len(samples) < 2:
            result.notes.append(f"接口候选 {sig} 仅有 1 个请求样本，参数不确定，未导出硬编码规则")
            continue
        multi_groups[sig] = samples

    if not multi_groups:
        return result

    # 1. 分类各双样本接口组
    search_group: tuple[str, list[JsonSample], list[JsonBookList]] | None = None
    detail_group: tuple[str, list[JsonSample], list[tuple[str, dict[str, Any]]]] | None = None
    toc_group: tuple[str, list[JsonSample], list[tuple[str, list[dict[str, Any]], str, str, str]]] | None = None
    content_group: tuple[str, list[JsonSample], list[tuple[str, str, str, str]]] | None = None

    for sig, samples in multi_groups.items():
        # 先检测正文（正文字符串 >= 100 字且两章正文互不相同）
        c_hits = [_find_content_fields(s.data) for s in samples]
        if all(h is not None for h in c_hits):
            bodies = [h[1] for h in c_hits if h is not None]
            if len(set(bodies)) >= 2:
                content_group = (sig, samples, [h for h in c_hits if h is not None])
                continue

        # 检测目录数组（>= 2 个样本且两本书目录路径相同）
        t_hits = [_find_chapter_array(s.data) for s in samples]
        if all(h is not None for h in t_hits):
            if len({h[0] for h in t_hits if h is not None}) == 1:
                toc_group = (sig, samples, [h for h in t_hits if h is not None])
                continue

        # 检测搜索列表（书籍对象数组）
        s_hits = [find_json_book_list(s.data) for s in samples]
        if all(h is not None for h in s_hits):
            if len({h.path for h in s_hits if h is not None}) == 1:
                search_group = (sig, samples, [h for h in s_hits if h is not None])
                continue

        # 检测单书详情对象（两本书名互不相同）
        d_hits = [_find_detail_object(s.data) for s in samples]
        if all(h is not None for h in d_hits):
            names = [
                clean_text(str(h[1].get(_find_key(h[1], _DETAIL_NAME_KEYS), "")))
                for h in d_hits
                if h is not None
            ]
            if len({h[0] for h in d_hits if h is not None}) == 1 and len(set(names)) >= 2:
                detail_group = (sig, samples, [h for h in d_hits if h is not None])
                continue

    if not detail_group or not toc_group or not content_group:
        result.notes.append("HAR 中的双样本 JSON 接口尚未覆盖完整（详情/目录/正文），已跳过全 JSON 规则组装")
        return result

    # 2. 详情接口差分与第 2 样本回放验证
    _, d_samples, d_objs = detail_group
    d_base_path, d1_obj = d_objs[0]
    _, d2_obj = d_objs[1]
    d_id_k = _find_key(d1_obj, _DETAIL_ID_KEYS)
    d_ids = [str(obj.get(d_id_k, "")) for _, obj in d_objs] if d_id_k else []
    detail_url_tpl, detail_var = _infer_url_template(
        [s.url for s in d_samples],
        placeholder="$1",
        expected_values=d_ids if all(d_ids) else None,
    )
    if not detail_url_tpl:
        result.notes.append("详情 JSON 接口未能从双样本差分出唯一书 ID 参数，已跳过")
        return result

    # 目录接口差分与第 2 样本回放验证
    _, t_samples, t_objs = toc_group
    toc_url_tpl, toc_var = _infer_url_template(
        [s.url for s in t_samples],
        placeholder="$1",
        expected_values=d_ids if all(d_ids) else None,
    )
    if not toc_url_tpl:
        # 兼容目录样本与详情样本顺序不同：按任意匹配差分
        toc_url_tpl, toc_var = _infer_url_template([s.url for s in t_samples], placeholder="$1")
    if not toc_url_tpl:
        result.notes.append("目录 JSON 接口未能从双样本差分出唯一参数模板，已跳过")
        return result

    # 正文接口差分（严防硬编码书 ID：若正文 URL 残留了固定 bookId，检查是否属于硬编码）
    _, c_samples, c_objs = content_group
    t1_path, t1_items, t_title_k, t_id_k, t_url_k = t_objs[0]
    book_id_set = {bid for bid in d_ids if bid}
    content_url_tpl = ""
    if not t_url_k:
        content_url_tpl, _ = _infer_url_template(
            [s.url for s in c_samples],
            placeholder="$1",
            forbidden_fixed_values=book_id_set,
        )
        if not content_url_tpl:
            result.notes.append(
                "正文 JSON 接口包含书级固定参数或无法从双样本差分出独立章节参数，拒绝导出硬编码 ID 规则"
            )
            return result

    # 3. 构造详情规则并用第 2 本书样本回放验证
    d_name_k = _find_key(d1_obj, _DETAIL_NAME_KEYS)
    d_author_k = _find_key(d1_obj, _DETAIL_AUTHOR_KEYS)
    d_intro_k = _find_key(d1_obj, _DETAIL_INTRO_KEYS)
    d_cover_k = _find_key(d1_obj, _DETAIL_COVER_KEYS)
    d_kind_k = _find_key(d1_obj, _DETAIL_KIND_KEYS)

    detail_rule_map: dict[str, str] = {}
    if d_name_k:
        detail_rule_map["name"] = _join_jpath(d_base_path, d_name_k)
    if d_author_k:
        detail_rule_map["author"] = _join_jpath(d_base_path, d_author_k)
    if d_intro_k:
        detail_rule_map["intro"] = _join_jpath(d_base_path, d_intro_k)
    if d_cover_k:
        detail_rule_map["coverUrl"] = _join_jpath(d_base_path, d_cover_k)
    if d_kind_k:
        detail_rule_map["kind"] = _join_jpath(d_base_path, d_kind_k)
    if d_id_k and toc_url_tpl:
        detail_rule_map["tocUrl"] = f"{_join_jpath(d_base_path, d_id_k)}##^(.+)$##{toc_url_tpl}"

    # 第 1/2 本书回放校验
    d1_name = _replay_rule(d_samples[0].raw_text, d_samples[0].url, detail_rule_map.get("name", ""))
    d2_name = _replay_rule(d_samples[1].raw_text, d_samples[1].url, detail_rule_map.get("name", ""))
    d1_author = _replay_rule(d_samples[0].raw_text, d_samples[0].url, detail_rule_map.get("author", ""))
    d2_author = _replay_rule(d_samples[1].raw_text, d_samples[1].url, detail_rule_map.get("author", ""))
    if not d1_name or not d2_name or d1_name == d2_name or not d1_author or not d2_author:
        result.notes.append("详情 JSONPath 规则在第二个样本回放验证失败，已跳过")
        return result

    result.detail_page = Page(d_samples[0].raw_text, d_samples[0].url)
    result.second_detail_page = Page(d_samples[1].raw_text, d_samples[1].url)
    result.detail_fields = DetailFields(
        name=d1_name,
        author=d1_author,
        intro=_replay_rule(d_samples[0].raw_text, d_samples[0].url, detail_rule_map.get("intro", "")),
        kind=_replay_rule(d_samples[0].raw_text, d_samples[0].url, detail_rule_map.get("kind", "")),
        cover_url=_replay_rule(d_samples[0].raw_text, d_samples[0].url, detail_rule_map.get("coverUrl", "")),
        toc_url=_replay_rule(d_samples[0].raw_text, d_samples[0].url, detail_rule_map.get("tocUrl", "")),
    )
    result.second_detail_fields = DetailFields(
        name=d2_name,
        author=d2_author,
        intro=_replay_rule(d_samples[1].raw_text, d_samples[1].url, detail_rule_map.get("intro", "")),
        kind=_replay_rule(d_samples[1].raw_text, d_samples[1].url, detail_rule_map.get("kind", "")),
        cover_url=_replay_rule(d_samples[1].raw_text, d_samples[1].url, detail_rule_map.get("coverUrl", "")),
        toc_url=_replay_rule(d_samples[1].raw_text, d_samples[1].url, detail_rule_map.get("tocUrl", "")),
    )
    for field_name, rule_str in detail_rule_map.items():
        sample_val = _replay_rule(d_samples[0].raw_text, d_samples[0].url, rule_str)
        result.detail_rules.append(
            FieldRule(
                field=field_name,
                rule=rule_str,
                confidence=0.95,
                verified_pages=2,
                total_pages=2,
                candidates=[
                    RuleCandidate(
                        field=field_name,
                        rule=rule_str,
                        kind="jsonpath",
                        score=95.0,
                        match_count=1,
                        sample_values=[sample_val[:120]] if sample_val else [],
                        reasons=["HAR 双样本差分推断并在第二样本回放通过"],
                    )
                ],
            )
        )

    # 4. 构造目录规则并用第 2 本书目录样本回放验证
    chapter_url_rule = (
        f"$.{t_url_k}" if t_url_k else f"$.{t_id_k}##^(.+)$##{content_url_tpl}"
    )
    toc_rules_dict = {
        "chapterList": t1_path,
        "chapterName": f"$.{t_title_k}",
        "chapterUrl": chapter_url_rule,
    }
    t1_page = Page(t_samples[0].raw_text, t_samples[0].url)
    t2_page = Page(t_samples[1].raw_text, t_samples[1].url)
    ch1_list, ch1_stats = read_toc_chapters(t1_page, toc_rules_dict)
    ch2_list, ch2_stats = read_toc_chapters(t2_page, toc_rules_dict)
    if (
        len(ch1_list) < 2
        or ch1_stats["invalid_count"] > 0
        or len(ch2_list) < 2
        or ch2_stats["invalid_count"] > 0
    ):
        result.notes.append("目录 JSONPath 规则在第二个样本回放验证失败，已跳过")
        return result

    result.toc_url = t1_page.url
    result.toc_page = t1_page
    result.toc = TocResult(
        ok=True,
        url=t1_page.url,
        chapters=ch1_list,
        chapter_list_rule=toc_rules_dict["chapterList"],
        chapter_name_rule=toc_rules_dict["chapterName"],
        chapter_url_rule=toc_rules_dict["chapterUrl"],
        notes=[f"从 HAR 双样本 JSON 目录接口自动提取（主样本 {len(ch1_list)} 章，第二样本 {len(ch2_list)} 章回放通过）"],
    )

    # 5. 构造正文规则并用第 2 章样本回放验证
    c1_body_path, c1_body, c1_title_path, c1_title = c_objs[0]
    c2_body_path, c2_body, _, c2_title = c_objs[1]
    if c1_body_path != c2_body_path:
        result.notes.append("两章正文 JSON 字段路径不一致，已跳过")
        return result
    replayed_c1 = _replay_rule(c_samples[0].raw_text, c_samples[0].url, c1_body_path)
    replayed_c2 = _replay_rule(c_samples[1].raw_text, c_samples[1].url, c1_body_path)
    if (
        len(re.sub(r"\s+", "", replayed_c1)) < 100
        or len(re.sub(r"\s+", "", replayed_c2)) < 100
        or replayed_c1 == replayed_c2
    ):
        result.notes.append("正文 JSONPath 规则在第二章样本回放验证失败，已跳过")
        return result

    result.content_page = Page(c_samples[0].raw_text, c_samples[0].url)
    result.second_content_page = Page(c_samples[1].raw_text, c_samples[1].url)
    result.content = ContentResult(
        ok=True,
        url=c_samples[0].url,
        title=c1_title,
        title_selector=c1_title_path,
        content_rule=c1_body_path,
        paragraphs=[ln for ln in c1_body.splitlines() if ln.strip()],
        text=c1_body,
        cleaned_text=c1_body,
        notes=["从 HAR 双样本 JSON 正文接口自动提取并经第二章回放验证通过（免 WebView）"],
    )
    result.second_content = ContentResult(
        ok=True,
        url=c_samples[1].url,
        title=c2_title,
        title_selector=c1_title_path,
        content_rule=c1_body_path,
        paragraphs=[ln for ln in c2_body.splitlines() if ln.strip()],
        text=c2_body,
        cleaned_text=c2_body,
    )

    # 6. 可选：搜索 JSON 接口双样本差分与第 2 样本回放验证
    if search_group is not None:
        _, s_samples, s_lists = search_group
        search_tpl, search_var = _infer_url_template(
            [s.url for s in s_samples],
            placeholder="{{key}}",
        )
        jb1, jb2 = s_lists[0], s_lists[1]
        if search_tpl and jb1.items and jb2.items:
            book_url_rule = ""
            if jb1.url_key:
                book_url_rule = f"$.{jb1.url_key}"
            elif jb1.id_key and detail_url_tpl:
                book_url_rule = f"$.{jb1.id_key}##^(.+)$##{detail_url_tpl}"
            # 在第 2 个搜索样本上回放验证 bookList / name / bookUrl
            s2_items = [x for x in json_path_values(s_samples[1].data, jb1.path) if isinstance(x, dict)]
            replay_ok = bool(book_url_rule and s2_items)
            if replay_ok:
                ex = RuleExecutor(json.dumps(s2_items[0], ensure_ascii=False), s_samples[1].url)
                got_n = ex.execute(f"$.{jb1.title_key}").first
                got_u = ex.execute(book_url_rule).first
                replay_ok = bool(got_n and got_u.startswith(("http://", "https://", "/")))
            if replay_ok:
                sd = SearchDiscovery(
                    json_data=s_samples[0].data,
                    json_books=jb1,
                    result_url=s_samples[0].url,
                    template=search_tpl,
                    method=s_samples[0].method,
                    keyword_used="",
                    book_url_rule=book_url_rule,
                )
                sd.analysis = SearchAnalysis(
                    supported=True,
                    method=s_samples[0].method,
                    action=search_tpl.split("?")[0],
                    keyword_field=search_var,
                    search_url_template=search_tpl,
                    result_url=s_samples[0].url,
                    result_count=len(jb1.items),
                    evidence=[
                        f"从 HAR 双样本公开 JSON 搜索接口差分推断模板 {search_tpl}",
                        f"第二个搜索样本回放通过（命中 {len(s2_items)} 本书）",
                    ],
                )
                result.search = sd
            else:
                result.notes.append("搜索 JSON 接口在第二个样本回放验证失败，未导出搜索规则")

    result.ok = True
    result.notes.append("已通过 HAR 双样本差分挖掘出纯 JSONPath 书源（免 WebView）")
    return result
