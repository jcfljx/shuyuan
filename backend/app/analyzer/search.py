"""搜索接口自动发现与验证。

支持：
- HTML 搜索表单（GET / POST，含隐藏字段）；
- 搜索结果页书籍列表解析；
- 搜索结果分页参数识别；
- 公开 JSON API（返回数组或嵌套列表）；
- 没有搜索功能时明确标记不支持，不编造接口。

所有测试请求都走 HttpFetcher，受 SSRF 防护、限速与请求预算约束。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import (
    parse_qsl,
    quote,
    quote_plus,
    urljoin,
    urlsplit,
    urlunsplit,
)

from bs4 import Tag

from app.analyzer.listparse import BookListItem, BookListResult, extract_book_list
from app.analyzer.page import Page, clean_text
from app.analyzer.page_type import guess_page_type, search_forms
from app.core.logging import get_logger
from app.crawler.http_client import FetchResult, HttpFetcher
from app.models.schemas import FieldRule, SearchAnalysis
from app.crawler.url_options import WEBVIEW_SUFFIX, split_url_options
from app.rule_engine.legado_parse import RuleExecutor
from app.security.url_guard import origin_of

logger = get_logger(__name__)

_KEYWORD_NAMES = (
    "q",
    "key",
    "keyword",
    "searchkey",
    "searchword",
    "search_key",
    "wd",
    "query",
    "k",
    "word",
    "name",
    "searchtext",
)
_KEYWORD_HINTS = ("搜索", "关键词", "关键字", "书名", "作者")
_PLACEHOLDER = "{{key}}"
_PAGE_PLACEHOLDER = "{{page}}"
_TITLE_KEYS = ("title", "name", "bookName", "book_name", "novelName", "articlename", "书名")
_AUTHOR_KEYS = ("author", "authorName", "author_name", "writer", "作者")
_URL_KEYS = ("url", "bookUrl", "book_url", "link", "href", "path")
_ID_KEYS = ("id", "bookId", "book_id", "novelId", "novel_id", "bid", "aid")
_COVER_KEYS = ("cover", "coverUrl", "cover_url", "img", "pic", "image", "thumb")
_INTRO_KEYS = ("intro", "description", "desc", "summary", "abstract", "简介")
_LAST_KEYS = ("lastChapter", "latestChapter", "last_chapter", "latest_chapter", "最新章节")
_KIND_KEYS = ("category", "kind", "typeName", "type_name", "class", "分类")


@dataclass
class JsonBookList:
    path: str
    items: list[dict]
    title_key: str = ""
    author_key: str = ""
    url_key: str = ""
    id_key: str = ""
    cover_key: str = ""
    intro_key: str = ""
    last_key: str = ""
    kind_key: str = ""


@dataclass
class SearchDiscovery:
    analysis: SearchAnalysis = field(default_factory=SearchAnalysis)
    page: Page | None = None
    result_url: str = ""
    json_data: Any = None
    json_books: JsonBookList | None = None
    list_result: BookListResult | None = None
    template: str = ""
    method: str = "GET"
    charset: str = "utf-8"
    body_template: str = ""
    keyword_used: str = ""
    page_param: str = ""
    book_url_rule: str = ""
    notes: list[str] = field(default_factory=list)
    browser_book_urls: list[str] = field(default_factory=list)
    browser_book_names: dict[str, str] = field(default_factory=dict)

    @property
    def supported(self) -> bool:
        return self.analysis.supported

    @property
    def items(self) -> list[BookListItem]:
        return self.list_result.items if self.list_result else []


def _keyword_input(form: Tag) -> Tag | None:
    candidates = [
        i
        for i in form.find_all("input")
        if str(i.get("type", "text")).lower() in ("text", "search", "")
    ]
    for i in candidates:
        name = str(i.get("name", "")).strip()
        placeholder = str(i.get("placeholder", ""))
        if name.lower() in _KEYWORD_NAMES or "search" in name.lower():
            return i
        if any(h in placeholder for h in _KEYWORD_HINTS):
            return i
    return candidates[0] if candidates else None


def _build_get_url(action: str, params: list[tuple[str, str]], charset: str = 'utf-8') -> str:
    """params 中值为占位符的原样保留，其余做 URL 编码。"""
    parts = urlsplit(action)
    existing = parse_qsl(parts.query, keep_blank_values=True)
    merged: list[tuple[str, str]] = []
    keys = {k for k, _ in params}
    merged.extend((k, v) for k, v in existing if k not in keys)
    merged.extend(params)
    encoded = "&".join(
        f"{quote_plus(k, encoding=charset)}={v if v in (_PLACEHOLDER, _PAGE_PLACEHOLDER) else quote_plus(v, encoding=charset)}"
        for k, v in merged
    )
    return urlunsplit((parts.scheme, parts.netloc, parts.path, encoded, ""))


def form_templates(page: Page, form: Tag, *, page_param: str = "") -> tuple[str, str, str, dict]:
    """返回 (searchUrl, method, body_template, 表单元信息)。

    GET: searchUrl 里包含 {{key}}；POST: searchUrl 为 action，body_template 含 {{key}}。
    """
    action = page.absolute(str(form.get("action") or page.url)) or page.url
    method = str(form.get("method") or "get").upper()
    charset = re.split(r'[\s,]+', str(form.get('accept-charset') or page.encoding or 'utf-8').strip())[0].lower()
    if charset in {'utf8', 'utf_8'}:
        charset = 'utf-8'
    if charset not in {'utf-8', 'gbk', 'gb2312', 'gb18030', 'big5'}:
        charset = 'utf-8'
    keyword_input = _keyword_input(form)
    if keyword_input is None:
        return "", method, "", {}
    keyword_name = str(keyword_input.get("name", "")).strip() or "q"
    hidden: dict[str, str] = {}
    for i in form.find_all("input"):
        itype = str(i.get("type", "text")).lower()
        name = str(i.get("name", "")).strip()
        if not name or name == keyword_name:
            continue
        if itype == "hidden":
            hidden[name] = str(i.get("value", ""))
        elif itype in ("checkbox", "radio") and i.get("checked") is not None:
            hidden[name] = str(i.get("value", "on"))
    if method == "POST":
        body = f"{quote_plus(keyword_name, encoding=charset)}={_PLACEHOLDER}"
        for k, v in hidden.items():
            body += f"&{quote_plus(k, encoding=charset)}={quote_plus(v, encoding=charset)}"
        if page_param:
            body += f"&{quote_plus(page_param)}={_PAGE_PLACEHOLDER}"
        return action, "POST", body, {
            "keyword_field": keyword_name,
            "hidden_fields": hidden,
            "action": action,
            "charset": charset,
        }
    params: list[tuple[str, str]] = []
    for k, v in hidden.items():
        params.append((k, v))
    params.append((keyword_name, _PLACEHOLDER))
    if page_param:
        params.append((page_param, _PAGE_PLACEHOLDER))
    return _build_get_url(action, params, charset), "GET", "", {
        "keyword_field": keyword_name,
        "hidden_fields": hidden,
        "action": action,
        "charset": charset,
    }


def _resolve_placeholders(template: str, keyword: str, page: int = 1, charset: str = 'utf-8') -> str:
    return template.replace(_PLACEHOLDER, quote_plus(keyword, encoding=charset)).replace(
        _PAGE_PLACEHOLDER, str(page)
    )


def _next_page_param(page: Page, current_url: str) -> str:
    """从“下一页”链接推断分页参数名。"""
    current_q = dict(parse_qsl(urlsplit(current_url).query))
    for a in page.soup.find_all("a", href=True):
        if clean_text(a.get_text()) not in ("下一页", "下页", "下一頁", "Next", "next"):
            continue
        href = page.absolute(str(a.get("href", "")))
        if not href:
            continue
        next_q = dict(parse_qsl(urlsplit(href).query))
        for key, value in next_q.items():
            if key not in current_q:
                continue
            if value.isdigit() and value != current_q.get(key):
                return key
    return ""


def _looks_like_json(result: FetchResult) -> bool:
    ctype = (result.headers.get("content-type") or "").lower()
    if "json" in ctype:
        return True
    head = (result.text or "").lstrip()[:1]
    return head in ("{", "[")


def _parse_json_result(result: FetchResult) -> Any:
    try:
        return json.loads(result.text)
    except json.JSONDecodeError:
        return None


def _find_value_key(item: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        if key in item and item[key] not in (None, ""):
            return key
    for key in item:
        for candidate in keys:
            if candidate.lower() == str(key).lower():
                return key
    return ""


def find_json_book_list(data: Any) -> JsonBookList | None:
    """在任意 JSON 结构里寻找“书籍对象数组”。"""
    best: tuple[float, JsonBookList] | None = None

    def walk(node: Any, path: str) -> None:
        nonlocal best
        if isinstance(node, list) and node and all(isinstance(x, dict) for x in node[:5]):
            sample = node[0]
            title_key = _find_value_key(sample, _TITLE_KEYS)
            author_key = _find_value_key(sample, _AUTHOR_KEYS)
            url_key = _find_value_key(sample, _URL_KEYS)
            id_key = _find_value_key(sample, _ID_KEYS)
            if not title_key or not (author_key or url_key or id_key):
                return
            score = len(node) * 3 + (10 if author_key else 0) + (12 if url_key else 0)
            if len(node) == 0:
                return
            candidate = JsonBookList(
                path=f"{path}[*]",
                items=[x for x in node if isinstance(x, dict)],
                title_key=title_key,
                author_key=author_key,
                url_key=url_key,
                id_key=id_key,
                cover_key=_find_value_key(sample, _COVER_KEYS),
                intro_key=_find_value_key(sample, _INTRO_KEYS),
                last_key=_find_value_key(sample, _LAST_KEYS),
                kind_key=_find_value_key(sample, _KIND_KEYS),
            )
            if best is None or score > best[0]:
                best = (score, candidate)
            return
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, f"{path}.{key}" if re.fullmatch(r"[A-Za-z_]\w*", str(key)) else f"{path}['{key}']")
        elif isinstance(node, list):
            for idx, value in enumerate(node[:5]):
                walk(value, f"{path}[{idx}]")

    walk(data, "$")
    return best[1] if best else None


def _json_book_url_rule(page: Page, json_books: JsonBookList) -> str:
    if json_books.url_key:
        sample = json_books.items[0].get(json_books.url_key)
        if isinstance(sample, str) and sample:
            return f"$.{json_books.url_key}"
    if json_books.id_key:
        return "$.id"  # 占位；实际使用 _try_json_book_url 验证后的模板
    return ""


async def _try_json_book_url(
    page: Page, json_books: JsonBookList, fetcher: HttpFetcher
) -> str:
    """对 JSON 搜索结果推断详情页 URL 规则，并用真实请求验证。"""
    sample = json_books.items[0]
    if json_books.url_key and isinstance(sample.get(json_books.url_key), str):
        raw = sample[json_books.url_key]
        url = page.absolute(raw)
        res = await fetcher.fetch(url, allow_browser_fallback=False)
        if res.ok:
            guess = page_type_of(res)
            if guess in ("book_detail", "toc"):
                return f"$.{json_books.url_key}"
    if not json_books.id_key:
        return ""
    book_id = sample.get(json_books.id_key)
    if book_id in (None, ""):
        return ""
    templates = [
        f"/book/{book_id}/",
        f"/book/{book_id}",
        f"/novel/{book_id}/",
        f"/info/{book_id}/",
        f"/{book_id}/",
    ]
    for template_path in templates[:3]:
        url = urljoin(page.url, template_path)
        res = await fetcher.fetch(url, allow_browser_fallback=False)
        if res.ok and page_type_of(res) in ("book_detail", "toc"):
            absolute_template = urljoin(page.url, template_path.replace(str(book_id), '$1'))
            return f'$.{json_books.id_key}##^(\\d+)$##' + absolute_template
    return ""


async def _referenced_scripts(fetcher, page: Page):
    count = 0
    scripts = []
    for tag in page.soup.find_all('script', src=True):
        url = page.absolute(str(tag.get('src', '')))
        try:
            same_origin = bool(url) and origin_of(url) == origin_of(page.url)
        except ValueError:
            same_origin = False
        if not same_origin or not urlsplit(url).path.lower().endswith('.js'):
            continue
        if count >= 2:
            break
        count += 1
        response = await fetcher.fetch(url, allow_browser_fallback=False)
        if response.ok and len(response.text) <= 400000:
            scripts.append(response.text)
    return scripts


async def script_search_forms(fetcher, page: Page) -> list[tuple[Tag, Page]]:
    """只读取网页明确引用的脚本中的字面量表单，不执行脚本。"""
    found = []
    for script in await _referenced_scripts(fetcher, page):
        for html in re.findall(r'<form\b[^>]*>.*?</form>', script, re.I | re.S)[:2]:
            synthetic = Page(html, page.url, encoding=page.encoding)
            for form in search_forms(synthetic):
                action = synthetic.absolute(str(form.get('action') or ''))
                if action and origin_of(action) == origin_of(page.url):
                    found.append((form, synthetic))
        if found:
            break
    return found


async def _dynamic_json_search(fetcher, shell: Page, keyword: str) -> SearchDiscovery | None:
    """搜索普通跳转后的页面所引用的公开 JSON 接口，并验证动态详情地址。"""
    full_keyword = keyword
    keyword = keyword[:2] if len(keyword) > 3 else keyword
    scripts = await _referenced_scripts(fetcher, shell)
    book_template = None
    for script in scripts:
        match = re.search(r'''function\s+(?:url_book|book_url|bookUrl)\s*\(\s*(\w+)\s*\)\s*\{\s*return\s*(["'])([^"']+)\2\s*\+\s*\1\s*\+\s*(["'])([^"']*)\4''', script, re.S)
        if match:
            book_template = (urljoin(shell.url, match.group(3)), match.group(5))
            break
    if not book_template:
        return None
    for script in scripts:
        paths = re.findall(r'''["']([^"']*(?:/api/)[^"']*search[^"']*[?&](?:q|key|keyword|searchkey)=)["']''', script, re.I)
        for path in list(dict.fromkeys(paths))[:2]:
            template = urljoin(shell.url, path) + _PLACEHOLDER
            test_url = _resolve_placeholders(template, keyword)
            response = await fetcher.fetch(test_url, allow_browser_fallback=False)
            if not response.ok or not _looks_like_json(response):
                continue
            data = _parse_json_result(response)
            books = find_json_book_list(data)
            if not books or not books.id_key or not any(keyword in str(item.get(books.title_key, '')) for item in books.items):
                continue
            books.items.sort(key=lambda item: (str(item.get(books.title_key, '')) != full_keyword,
                                              keyword not in str(item.get(books.title_key, ''))))
            # 此路由来自实际搜索跳转目标；验证真实详情内容，不猜测源站与阅读站的 ID 对应。
            prefix, suffix = book_template
            first_id = str(books.items[0].get(books.id_key, ''))
            if not first_id.isdigit():
                continue
            book_url = prefix + first_id + suffix + WEBVIEW_SUFFIX
            rendered = await fetcher.fetch(book_url)
            if not rendered.ok or not rendered.used_browser:
                continue
            from app.analyzer.discovery import inspect_page
            evidence = inspect_page(Page(rendered.text, rendered.final_url or book_url), rendered)
            if 'book_detail' not in evidence.roles or not evidence.fields.author or evidence.fields.name != str(books.items[0][books.title_key]):
                continue
            rule = f'$.{books.id_key}##^(\\d+)$##{prefix}$1{suffix}' + WEBVIEW_SUFFIX
            discovery = SearchDiscovery(json_data=data, json_books=books, template=template,
                result_url=response.final_url or test_url, keyword_used=keyword, book_url_rule=rule)
            discovery.browser_book_urls = [RuleExecutor(json.dumps(item, ensure_ascii=False), shell.url).execute(rule).first
                                           for item in books.items[:4]]
            discovery.browser_book_names = {url: str(item[books.title_key]) for url, item in zip(discovery.browser_book_urls, books.items) if url}
            discovery.analysis = SearchAnalysis(supported=True, method='GET', action=template.split('?')[0],
                keyword_field='q', search_url_template=template, result_url=discovery.result_url,
                result_count=len(books.items), evidence=['从网站搜索表单的实际跳转页面及引用脚本发现公开 JSON 搜索接口',
                    '已通过真实浏览器验证搜索结果详情、书名和目录；详情地址附带 WebView 加载选项'])
            return discovery
    return None


def page_type_of(result: FetchResult):
    if not result.ok:
        return "unknown"
    try:
        page = Page(result.text, result.final_url or result.url)
    except Exception:  # noqa: BLE001
        return "unknown"
    return guess_page_type(page).page_type


def _apply_json_item_rule(item: dict, rule: str) -> list[str]:
    """在单个 JSON 书籍对象上执行 $.field 规则。"""
    if not rule.startswith("$."):
        return []
    key = rule[2:]
    value = item.get(key)
    if value is None:
        return []
    return [str(value)]


def validate_json_search(json_books: JsonBookList) -> tuple[int, int]:
    name_ok = 0
    url_ok = 0
    for item in json_books.items:
        if item.get(json_books.title_key):
            name_ok += 1
        if json_books.url_key and item.get(json_books.url_key):
            url_ok += 1
    return name_ok, url_ok


def build_json_search_rules(
    discovery: SearchDiscovery,
) -> dict[str, str]:
    jb = discovery.json_books
    if jb is None:
        return {}
    rules: dict[str, str] = {"bookList": jb.path}
    if jb.title_key:
        rules["name"] = f"$.{jb.title_key}"
    if jb.author_key:
        rules["author"] = f"$.{jb.author_key}"
    if discovery.book_url_rule:
        rules["bookUrl"] = discovery.book_url_rule
    if jb.cover_key:
        rules["coverUrl"] = f"$.{jb.cover_key}"
    if jb.intro_key:
        rules["intro"] = f"$.{jb.intro_key}"
    if jb.kind_key:
        rules["kind"] = f"$.{jb.kind_key}"
    if jb.last_key:
        rules["lastChapter"] = f"$.{jb.last_key}"
    return rules


def _short_retry_keywords(keyword: str) -> list[str]:
    """当完整书名 302 直跳详情页时，拆分短词/单字用于复测真实列表页。"""
    kw = (keyword or "").strip()
    out: list[str] = []
    if len(kw) >= 3:
        out.extend([kw[:2], kw[-2:], kw[0]])
    elif len(kw) == 2:
        out.append(kw[0])
    return [item for item in dict.fromkeys(out) if item and item != kw]


_LOGIN_PATH_RE = re.compile(
    r"(?:^|/)(?:login|signin|sign-in|passport|auth|register|user/login)(?:[./?#]|$)",
    re.I,
)


def _is_login_redirect(request_url: str, res: FetchResult, result_page: Page) -> bool:
    """判断搜索响应是否跳转或要求登录，避免误判为直跳详情页。"""
    final_path = urlsplit(res.final_url or request_url).path
    if _LOGIN_PATH_RE.search(final_path):
        return True
    title = (result_page.title or "").lower()
    if any(tok in title for tok in ("登录", "登陆", "会员登录", "用户登录", "login", "sign in")):
        if result_page.soup.find("input", {"type": "password"}):
            return True
    return False


def _is_direct_detail_redirect(request_url: str, res: FetchResult, result_page: Page) -> bool:
    """判断搜索响应是否因精确匹配直接 302 跳转/直出单本详情页。"""
    if _is_login_redirect(request_url, res, result_page):
        return False
    req_path = urlsplit(request_url).path.rstrip("/")
    final_path = urlsplit(res.final_url or request_url).path.rstrip("/")
    redirected = bool(final_path and final_path != req_path)
    guess = guess_page_type(result_page).page_type
    if redirected and guess in ("book_detail", "toc"):
        return True
    if guess == "book_detail":
        from app.analyzer.extract import extract_detail_fields
        fields = extract_detail_fields(result_page)
        if fields.name and (fields.author or len(fields.intro) >= 30):
            return True
    return False


async def _probe_script_json_search(
    fetcher: HttpFetcher,
    page: Page,
    keyword: str,
) -> SearchDiscovery | None:
    """无需浏览器：从页面引用的同源脚本中发现公开 JSON 搜索接口并用真实请求验证详情页。"""
    scripts = await _referenced_scripts(fetcher, page)
    if not scripts:
        return None
    for script in scripts:
        paths = re.findall(
            r"""["']([^"']*(?:/api/|/ajax/)[^"']*search[^"']*[?&](?:q|key|keyword|searchkey|wd)=)["']""",
            script,
            re.I,
        )
        for path in list(dict.fromkeys(paths))[:2]:
            template = urljoin(page.url, path) + _PLACEHOLDER
            test_url = _resolve_placeholders(template, keyword)
            res = await fetcher.fetch(test_url, referer=page.url, allow_browser_fallback=False)
            if not res.ok or not _looks_like_json(res):
                continue
            parsed = _parse_json_result(res)
            jb = find_json_book_list(parsed) if parsed is not None else None
            if not jb or not jb.items:
                continue
            book_url_rule = await _try_json_book_url(Page("<html></html>", test_url), jb, fetcher)
            if not book_url_rule:
                continue
            discovery = SearchDiscovery(
                json_data=parsed,
                json_books=jb,
                result_url=res.final_url or test_url,
                template=template,
                method="GET",
                keyword_used=keyword,
                book_url_rule=book_url_rule,
            )
            discovery.analysis = SearchAnalysis(
                supported=True,
                method="GET",
                action=template.split("?")[0],
                keyword_field=path.rstrip("=").split("&")[-1].split("?")[-1],
                search_url_template=template,
                result_url=discovery.result_url,
                result_count=len(jb.items),
                evidence=[f"从同源脚本发现公开 JSON 搜索接口 {template.split('?')[0]}，命中 {len(jb.items)} 本书"],
            )
            return discovery
    return None


async def _discover_browser_interactive_search(
    fetcher: Any,
    page: Page,
    keywords: list[str],
) -> SearchDiscovery | None:
    """P3-2（默认关闭）：对无 <form> 站点使用浏览器搜索交互双样本差分推断搜索规则。"""
    policy = getattr(fetcher, "policy", None)
    if not (policy and getattr(policy, "allow_browser_search_interaction", False)):
        return None
    probe_fn = getattr(fetcher, "probe_search_interactive", None)
    if probe_fn is None:
        return None
    clean_kws = list(dict.fromkeys(k.strip() for k in keywords if k and k.strip()))
    if len(clean_kws) < 2:
        clean_kws.append("小说")
    samples = await probe_fn(page.url, clean_kws[:2])
    if len(samples) < 2:
        return None

    from app.analyzer.har_xhr import _infer_url_template

    # 路径 1：双样本公开 JSON XHR 搜索（免 WebView）
    json_pairs: list[tuple[str, str, Any, JsonBookList]] = []
    for sample in samples[:2]:
        for item in sample.get("captured_json") or []:
            raw = str(item.get("html") or "")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                continue
            jb = find_json_book_list(parsed)
            if jb and jb.items:
                json_pairs.append((str(item.get("url") or ""), str(item.get("method") or "GET").upper(), parsed, jb))
                break
    if len(json_pairs) >= 2 and json_pairs[0][3].path == json_pairs[1][3].path:
        search_tpl, search_var = _infer_url_template(
            [json_pairs[0][0], json_pairs[1][0]],
            placeholder=_PLACEHOLDER,
        )
        if search_tpl:
            jb1 = json_pairs[0][3]
            book_url_rule = await _try_json_book_url(Page("<html></html>", json_pairs[0][0]), jb1, fetcher)
            if book_url_rule:
                sd = SearchDiscovery(
                    json_data=json_pairs[0][2],
                    json_books=jb1,
                    result_url=json_pairs[0][0],
                    template=search_tpl,
                    method=json_pairs[0][1],
                    keyword_used=str(samples[0].get("keyword") or ""),
                    book_url_rule=book_url_rule,
                )
                sd.analysis = SearchAnalysis(
                    supported=True,
                    method=json_pairs[0][1],
                    action=search_tpl.split("?")[0],
                    keyword_field=search_var,
                    search_url_template=search_tpl,
                    result_url=json_pairs[0][0],
                    result_count=len(jb1.items),
                    evidence=[f"无 <form> 浏览器交互捕获双样本公开 JSON 搜索接口 {search_tpl}"],
                )
                return sd

    # 路径 2：双样本 URL 跳转型 GET 搜索页（须解析出真实书籍列表并在第二样本复核）
    urls = [str(s.get("final_url") or "") for s in samples[:2]]
    if len(set(urls)) == 2:
        search_tpl, search_var = _infer_url_template(urls, placeholder=_PLACEHOLDER)
        if search_tpl:
            p1 = Page(str(samples[0].get("html") or ""), urls[0])
            p2 = Page(str(samples[1].get("html") or ""), urls[1])
            lr1 = extract_book_list(p1, min_items=1)
            lr2 = extract_book_list(p2, min_items=1)
            if lr1.items and lr2.items:
                sd = SearchDiscovery(
                    page=p1,
                    list_result=lr1,
                    result_url=urls[0],
                    template=search_tpl,
                    method="GET",
                    keyword_used=str(samples[0].get("keyword") or ""),
                )
                sd.analysis = SearchAnalysis(
                    supported=True,
                    method="GET",
                    action=search_tpl.split("?")[0],
                    keyword_field=search_var,
                    search_url_template=search_tpl,
                    result_url=urls[0],
                    result_count=len(lr1.items),
                    evidence=[
                        f"无 <form> 浏览器交互双样本差分推断 GET 搜索模板 {search_tpl}",
                        f"两个搜索样本均解析出书籍列表（{len(lr1.items)} 本 / {len(lr2.items)} 本）",
                    ],
                )
                return sd
    return None


def _search_evidence(page: Page | None, form: Tag | None, count: int) -> list[str]:
    evidence = []
    if form is not None:
        action = str(form.get("action") or "")
        method = str(form.get("method") or "GET").upper()
        evidence.append(f"发现搜索表单 action={action or '(当前页)'} method={method}")
    if page is not None:
        evidence.append(f"搜索结果页识别到 {count} 本小说")
    return evidence


async def _probe_search_endpoints(
    fetcher: HttpFetcher,
    page: Page,
    keywords: list[str],
    *,
    max_attempts: int = 3,
) -> SearchDiscovery | None:
    """没有搜索表单时，尝试常见的公开搜索入口（只接受真实返回书籍列表的接口）。

    很多小说站把搜索框交给 JS 或百度，但服务端仍保留公开搜索 URL。
    我们不硬编码站点，而是用一组常见路径 + 真实请求验证；全部失败就明确标记不支持。
    """
    short_keywords: list[str] = []
    for keyword in keywords:
        keyword = (keyword or "").strip()
        if not keyword:
            continue
        if len(keyword) >= 2:
            short_keywords.append(keyword[:2])
        short_keywords.append(keyword[0])
    short_keywords = list(dict.fromkeys(short_keywords))[:2]
    if not short_keywords:
        return None

    encoding = (page.encoding or "utf-8").lower()
    if encoding not in ("gbk", "gb18030", "gb2312", "big5"):
        encoding = "utf-8"

    patterns = [
        "/modules/article/search.php?searchkey={{key}}",
        "/modules/article/search.php?keyword={{key}}",
        "/search.php?searchkey={{key}}",
        "/search.php?keyword={{key}}",
        "/search.php?q={{key}}",
        "/search?q={{key}}",
        "/s?q={{key}}",
        "/index.php?searchkey={{key}}",
        "/search.aspx?key={{key}}",
    ]
    attempted = 0
    for pattern in patterns:
        for keyword in short_keywords:
            if attempted >= max_attempts:
                return None
            attempted += 1
            encoded_keyword = quote(keyword, encoding=encoding, safe="")
            test_url = urljoin(page.url, pattern.replace("{{key}}", encoded_keyword))
            res = await fetcher.fetch(
                test_url, referer=page.url, allow_browser_fallback=False
            )
            if not res.ok:
                continue
            result_page = Page(res.text, res.final_url or test_url)
            list_result = extract_book_list(result_page, min_items=3)
            book_items = [
                item
                for item in list_result.items
                if item.url and ("/Book/" in item.url or "/book/" in item.url)
            ]
            if len(book_items) < 3:
                continue
            template = urljoin(page.url, pattern)
            if encoding != "utf-8":
                # Legado 的 URL 选项：让 {{key}} 按站点编码转义
                template = f'{template},{{"charset":"{encoding}"}}'
            keyword_field = "searchkey" if "searchkey" in pattern else "q"
            discovery = SearchDiscovery()
            discovery.analysis = SearchAnalysis(
                supported=True,
                method="GET",
                action=urljoin(page.url, pattern.split("?")[0]),
                keyword_field=keyword_field,
                search_url_template=template,
                result_url=res.final_url or test_url,
                result_count=len(book_items),
                evidence=[
                    f"首页没有搜索表单，但公开搜索入口可用：{pattern.split('?')[0]}",
                    f"用关键词“{keyword}”测试命中 {len(book_items)} 本书",
                ],
            )
            discovery.page = result_page
            discovery.list_result = list_result
            discovery.result_url = res.final_url or test_url
            discovery.template = template
            discovery.method = "GET"
            discovery.keyword_used = keyword
            return discovery
    return None


async def discover_search(
    fetcher: HttpFetcher,
    page: Page,
    *,
    test_keywords: list[str],
    max_attempts: int = 3,
) -> SearchDiscovery:
    """在页面上发现搜索入口并验证。"""
    discovery = SearchDiscovery()
    candidates: list[tuple[Tag, Page]] = []
    for form in search_forms(page)[:2]:
        candidates.append((form, page))
    if not candidates:
        candidates = await script_search_forms(fetcher, page)
    if not candidates:
        # 找“搜索”链接或 API 链接，进入后再找表单/直接测试
        for a in page.soup.find_all("a", href=True):
            text = clean_text(a.get_text())
            href = page.absolute(str(a.get("href", "")))
            if not href:
                continue
            if "搜索" in text or "search" in href.lower() or "api" in href.lower():
                res = await fetcher.fetch(href, allow_browser_fallback=False)
                if not res.ok:
                    continue
                try:
                    sub_page = Page(res.text, res.final_url or href)
                except Exception:  # noqa: BLE001
                    continue
                for form in search_forms(sub_page)[:1]:
                    candidates.append((form, sub_page))
                # API 直链：/api/search?q=xxx
                if "?" in href and _looks_like_json(res):
                    parsed = _parse_json_result(res)
                    jb = find_json_book_list(parsed) if parsed is not None else None
                    if jb:
                        template = re.sub(
                            r"([?&](?:q|key|keyword|wd|query|searchkey|word)=)[^&]*",
                            r"\1" + _PLACEHOLDER,
                            href,
                            flags=re.I,
                        )
                        discovery.analysis = SearchAnalysis(
                            supported=True,
                            method="GET",
                            action=href.split("?")[0],
                            keyword_field="q",
                            search_url_template=template,
                            result_url=href,
                            result_count=len(jb.items),
                            evidence=[f"发现公开 JSON 搜索接口 {href.split('?')[0]}"],
                        )
                        discovery.json_data = parsed
                        discovery.json_books = jb
                        discovery.result_url = href
                        discovery.template = template
                        discovery.keyword_used = test_keywords[0] if test_keywords else ""
                        discovery.book_url_rule = await _try_json_book_url(
                            Page("<html></html>", href), jb, fetcher
                        )
                        if not discovery.book_url_rule:
                            discovery.analysis.supported = False
                            discovery.analysis.error = "JSON 搜索接口返回书籍，但无法推断/验证详情页 URL"
                        return discovery
                break

    if not candidates:
        for kw in [k for k in test_keywords if k][:1]:
            script_json = await _probe_script_json_search(fetcher, page, kw)
            if script_json is not None:
                return script_json
        probed = await _probe_search_endpoints(fetcher, page, test_keywords)
        if probed is not None:
            return probed
        interactive = await _discover_browser_interactive_search(fetcher, page, test_keywords)
        if interactive is not None:
            return interactive
        discovery.analysis = SearchAnalysis(
            supported=False,
            error="未发现搜索表单或公开搜索接口（网站可能无搜索、依赖 JS 或被访问限制阻断）",
            evidence=["页面中没有 form 搜索框，也没有可访问的搜索链接/公开搜索接口"],
        )
        return discovery

    attempted = 0
    attempt_limit = max_attempts
    short_retry_expanded = False
    saw_direct_detail_redirect = False
    fallback: SearchDiscovery | None = None
    keyword_queue: list[str] = list(
        dict.fromkeys(k.strip() for k in test_keywords if k and k.strip())
    )
    tried_keywords: set[str] = set()
    while keyword_queue and attempted < attempt_limit:
        keyword = keyword_queue.pop(0)
        if keyword in tried_keywords:
            continue
        tried_keywords.add(keyword)
        for form, form_page in candidates[:2]:
            if attempted >= attempt_limit:
                break
            attempted += 1
            template, method, body, meta = form_templates(form_page, form)
            if not template and not body:
                continue
            charset = meta.get('charset', 'utf-8')
            try:
                request_body = _resolve_placeholders(body, keyword, charset=charset)
                url = _resolve_placeholders(template, keyword, charset=charset)
            except UnicodeEncodeError:
                discovery.notes.append(f'搜索关键词无法按表单字符集 {charset} 编码，已跳过')
                continue
            if method == "POST":
                res = await fetcher.fetch(
                    template, method="POST", data=request_body, referer=form_page.url,
                    allow_browser_fallback=False,
                )
            else:
                res = await fetcher.fetch(
                    url, referer=form_page.url, allow_browser_fallback=False
                )
            if not res.ok:
                discovery.notes.append(
                    f"搜索测试失败（{keyword}）：{res.error or res.status}"
                )
                continue

            if HttpFetcher._looks_like_shell(res.text):
                dynamic = await _dynamic_json_search(fetcher, Page(res.text, res.final_url or url), keyword)
                if dynamic is not None:
                    return dynamic
                script_json = await _probe_script_json_search(fetcher, Page(res.text, res.final_url or url), keyword)
                if script_json is not None:
                    return script_json

            if _looks_like_json(res):
                parsed = _parse_json_result(res)
                jb = find_json_book_list(parsed) if parsed is not None else None
                if jb and jb.items:
                    page_param = ""
                    discovery.analysis = SearchAnalysis(
                        supported=True,
                        method=method,
                        action=meta.get("action", ""),
                        keyword_field=meta.get("keyword_field", ""),
                        hidden_fields=meta.get("hidden_fields", {}),
                        search_url_template=template,
                        result_url=url,
                        result_count=len(jb.items),
                        evidence=[f"搜索接口返回 JSON，识别到 {len(jb.items)} 本书"],
                    )
                    page_url = Page("<html></html>", url)
                    discovery.json_data = parsed
                    discovery.json_books = jb
                    discovery.result_url = url
                    discovery.template = template
                    discovery.method = method
                    discovery.charset = charset
                    discovery.body_template = body
                    discovery.keyword_used = keyword
                    discovery.page_param = page_param
                    discovery.book_url_rule = await _try_json_book_url(
                        page_url, jb, fetcher
                    )
                    if not discovery.book_url_rule:
                        discovery.analysis.supported = False
                        discovery.analysis.error = (
                            "JSON 搜索接口可用，但无法推断并验证书籍详情页 URL"
                        )
                    return discovery
                continue

            result_page = Page(res.text, res.final_url or url)
            list_result = extract_book_list(result_page, min_items=1)
            if list_result.items:
                page_param = _next_page_param(result_page, res.final_url or url)
                if page_param:
                    template, method, body, meta = form_templates(
                        form_page, form, page_param=page_param
                    )
                evidence = _search_evidence(result_page, form, len(list_result.items))
                if saw_direct_detail_redirect:
                    evidence.append(f"原精确关键词直跳详情页，已通过短词“{keyword}”复测获得真实列表页")
                discovery.analysis = SearchAnalysis(
                    supported=True,
                    method=method,
                    action=meta.get("action", ""),
                    keyword_field=meta.get("keyword_field", ""),
                    hidden_fields=meta.get("hidden_fields", {}),
                    search_url_template=template,
                    result_url=res.final_url or url,
                    result_count=len(list_result.items),
                    evidence=evidence,
                )
                discovery.page = result_page
                discovery.list_result = list_result
                discovery.result_url = res.final_url or url
                discovery.template = template
                discovery.method = method
                discovery.charset = charset
                discovery.body_template = body
                discovery.keyword_used = keyword
                discovery.page_param = page_param
                if page_param:
                    discovery.analysis.evidence.append(f"识别到搜索分页参数 {page_param}")
                if len(list_result.items) >= 2:
                    return discovery
                # 只命中 1 本时继续尝试其他关键词，优先选择列表结构更完整的页面
                import copy as _copy

                fallback = _copy.deepcopy(discovery)
                discovery = SearchDiscovery(notes=list(discovery.notes))
                continue

            # 搜索要求登录时直接准确标记，不做登录绕过也不误当详情页复测
            if _is_login_redirect(url, res, result_page):
                discovery.analysis.error = "搜索接口需要登录访问，按合规策略不做登录绕过，已标记搜索不支持"
                discovery.notes.append(f"搜索请求跳转到登录页（{res.final_url or url}），停止搜索测试")
                return discovery

            # 精确词 302 直跳/直出单本详情页：优先拆短词复测列表页；若短词仍无列表，不伪造单条结果
            if _is_direct_detail_redirect(url, res, result_page):
                saw_direct_detail_redirect = True
                discovery.notes.append(
                    f"搜索关键词“{keyword}”直接跳转至详情页（{res.final_url or url}），改用短词复测列表页"
                )
                shorts = [s for s in _short_retry_keywords(keyword) if s not in tried_keywords and s not in keyword_queue]
                if shorts:
                    keyword_queue = shorts + keyword_queue
                    if not short_retry_expanded:
                        attempt_limit = max_attempts + 2
                        short_retry_expanded = True
                continue

            discovery.notes.append(
                f"搜索页可访问但未解析到书籍列表（关键词 {keyword}，{len(result_page.html)} 字节）"
            )

    if fallback is not None:
        return fallback
    discovery.analysis = SearchAnalysis(
        supported=False,
        error=(
            "搜索精确词直跳详情页，短词复测仍未返回可解析列表页，已标记搜索不支持"
            if saw_direct_detail_redirect
            else "搜索入口存在，但测试关键词均未返回可解析的书籍结果"
        ),
        evidence=discovery.notes[:4],
    )
    return discovery


def sample_keywords(page: Page, homepage: Page | None = None) -> list[str]:
    """为搜索测试挑选关键词：优先首页第一本书的标题链接。"""
    from app.analyzer.listparse import extract_simple_book_links

    keywords: list[str] = []
    for source in (homepage, page):
        if source is None:
            continue
        for text, url in extract_simple_book_links(source):
            if not (2 <= len(text) <= 20):
                continue
            keywords.append(text)
            break
        if keywords:
            break
    keywords.append("小说")
    return list(dict.fromkeys(keywords))
