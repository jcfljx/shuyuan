"""Legado 规则本地模拟执行器（非官方引擎）。

用途：在生成/修复规则时，先在本地按 Legado 的规则语法执行一遍，
尽早发现空结果、错误字段、命中过多等问题。

支持的语法（与官方 AnalyzeRule 的主要约定一致，详见 docs/legado-rules.md）：
- CSS / JSoup 选择器（默认模式），``@CSS:`` 前缀；
- XPath（``@XPath:`` 或 ``/`` 开头）；
- JSONPath（``@Json:``、``$.`` 或 ``$[`` 开头）；
- ``@text`` / ``@href`` / ``@src`` / ``@html`` / ``@title`` / ``@content`` 等取值后缀；
- 元素索引 ``.0``、排除 ``!0``；
- ``##正则##替换`` 正则替换（第四段表示只替换一次）；
- ``&&`` / ``||`` 组合规则（任一成功即返回）。

重要限制：
- 不执行 ``@js:`` 规则（避免执行任意代码），遇到时抛 RuleNotSupported；
- 不是官方引擎，不能替代真实 APP 导入测试；
- 对 JSoup 的极端 CSS 语法（如 :has 的某些组合）可能不完全一致。
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

from bs4 import Tag
from bs4 import BeautifulSoup
from lxml import etree
from lxml import html as lxml_html
import soupsieve

GETTERS = {
    "text",
    "owntext",
    "html",
    "innerhtml",
    "outerhtml",
    "href",
    "src",
    "title",
    "content",
    "value",
    "alt",
}
URL_GETTERS = {"href", "src"}


class RuleError(ValueError):
    """规则执行错误。"""


class RuleNotSupported(RuleError):
    """规则类型本地无法验证。"""


@dataclass
class ExecutionResult:
    values: list[str] = field(default_factory=list)
    error: str = ""
    mode: str = "css"
    rule: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and bool(self.values)

    @property
    def first(self) -> str:
        return self.values[0] if self.values else ""


# --------------------------------------------------------------------------
# 规则字符串解析
# --------------------------------------------------------------------------
def split_unquoted(text: str, sep: str) -> list[str]:
    """按 sep 切分，忽略 [] () 内部与引号内的分隔符。"""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote = ""
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < len(text):
                buf.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
            buf.append(ch)
        elif ch in "[(":
            depth += 1
            buf.append(ch)
        elif ch in "])":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif depth == 0 and text.startswith(sep, i):
            parts.append("".join(buf))
            buf = []
            i += len(sep)
            continue
        else:
            buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def split_regex(rule: str) -> tuple[str, str, str, bool]:
    """拆分 ``选择器##match##replacement[##first]``。"""
    parts = rule.split("##")
    if len(parts) == 1:
        return rule, "", "", False
    selector = parts[0]
    pattern = parts[1] if len(parts) > 1 else ""
    replacement = parts[2] if len(parts) > 2 else ""
    first = len(parts) > 3
    return selector, pattern, replacement, first


def detect_mode(rule: str) -> str:
    lowered = rule.lower()
    if lowered.startswith("@js:") or lowered.startswith("js:"):
        return "js"
    if lowered.startswith("@xpath:"):
        return "xpath"
    if lowered.startswith("@json:"):
        return "json"
    if rule.startswith("$.") or rule.startswith("$["):
        return "json"
    if rule.startswith("//") or rule.startswith("/html") or rule.startswith("/body"):
        return "xpath"
    return "css"


def strip_mode_prefix(rule: str) -> str:
    lowered = rule.lower()
    for prefix in ("@css:", "@xpath:", "@json:", "@js:"):
        if lowered.startswith(prefix):
            return rule[len(prefix) :]
    return rule


# --------------------------------------------------------------------------
# JSONPath 子集
# --------------------------------------------------------------------------
class JsonPathError(ValueError):
    pass


def json_path_values(data: Any, path: str) -> list[Any]:
    """实现 JSONPath 的常用子集：$ .key [index] [*] ..key。"""
    path = path.strip()
    if path.startswith("@Json:"):
        path = path[6:]
    if not path.startswith("$"):
        raise JsonPathError("JSONPath 必须以 $ 开头")
    tokens = _tokenize_json_path(path[1:])
    current: list[Any] = [data]
    for kind, value in tokens:
        nxt: list[Any] = []
        for item in current:
            if kind == "key":
                if isinstance(item, dict) and value in item:
                    nxt.append(item[value])
            elif kind == "deep_key":
                nxt.extend(_deep_find(item, value))
            elif kind == "index":
                if isinstance(item, list):
                    try:
                        nxt.append(item[int(value)])
                    except IndexError:
                        pass
                elif isinstance(item, dict) and str(value) in item:
                    nxt.append(item[str(value)])
            elif kind == "wildcard":
                if isinstance(item, list):
                    nxt.extend(item)
                elif isinstance(item, dict):
                    nxt.extend(item.values())
            elif kind == "deep_wildcard":
                nxt.extend(_deep_all(item))
        current = nxt
    return current


def _tokenize_json_path(expr: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    i = 0
    while i < len(expr):
        ch = expr[i]
        if ch == ".":
            if expr.startswith("..", i):
                i += 2
                if i < len(expr) and expr[i] == "*":
                    tokens.append(("deep_wildcard", "*"))
                    i += 1
                    continue
                m = re.match(r"[A-Za-z0-9_\u4e00-\u9fff\-]+", expr[i:])
                if not m:
                    raise JsonPathError("非法 JSONPath：.. 后缺少字段名")
                tokens.append(("deep_key", m.group(0)))
                i += len(m.group(0))
                continue
            i += 1
            if i < len(expr) and expr[i] == "*":
                tokens.append(("wildcard", "*"))
                i += 1
                continue
            if i < len(expr) and expr[i] == "[":
                continue
            m = re.match(r"[A-Za-z0-9_\u4e00-\u9fff\-]+", expr[i:])
            if not m:
                raise JsonPathError(f"非法 JSONPath 字段: {expr[i:i+10]}")
            tokens.append(("key", m.group(0)))
            i += len(m.group(0))
        elif ch == "[":
            end = expr.find("]", i)
            if end == -1:
                raise JsonPathError("JSONPath 方括号未闭合")
            inner = expr[i + 1 : end].strip()
            if inner == "*":
                tokens.append(("wildcard", "*"))
            elif inner.startswith("'") or inner.startswith('"'):
                tokens.append(("key", inner[1:-1]))
            else:
                tokens.append(("index", inner))
            i = end + 1
        elif ch == "*":
            tokens.append(("wildcard", "*"))
            i += 1
        else:
            raise JsonPathError(f"无法解析 JSONPath 字符: {ch}")
    return tokens


def _deep_find(item: Any, key: str) -> list[Any]:
    out: list[Any] = []
    if isinstance(item, dict):
        for k, v in item.items():
            if k == key:
                out.append(v)
            out.extend(_deep_find(v, key))
    elif isinstance(item, list):
        for v in item:
            out.extend(_deep_find(v, key))
    return out


def _deep_all(item: Any) -> list[Any]:
    out: list[Any] = []
    if isinstance(item, dict):
        for v in item.values():
            out.append(v)
            out.extend(_deep_all(v))
    elif isinstance(item, list):
        for v in item:
            out.append(v)
            out.extend(_deep_all(v))
    return out


def stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


# --------------------------------------------------------------------------
# 执行器
# --------------------------------------------------------------------------
_DANGEROUS_JS_TOKENS = (
    "eval(",
    "Function(",
    "fetch(",
    "XMLHttpRequest",
    "require(",
    "process.",
    "import(",
    "java.lang.Runtime",
    "java.io.",
    "java.net.",
    "java.ajax",
)

TOC_REORDER_MODES = {
    "volume_all_reversed",
    "volume_chapters_reversed",
    "volume_blocks_reversed",
    "page_local_reversed",
    "chapter_number_asc",
}


def build_toc_reorder_js(mode: str, *, volume_selector: str = "") -> str:
    """生成受控的 Legado 目录复杂重排 @js: 片段（纯 ES5，仅重排 result 列表）。"""
    if mode not in TOC_REORDER_MODES:
        raise ValueError(f"不支持的目录重排模式: {mode}")
    if mode == "page_local_reversed":
        return (
            "@js:\n"
            "/* legado-toc-reorder:page_local_reversed */\n"
            "var out = new java.util.ArrayList();\n"
            "for (var i = result.size() - 1; i >= 0; i--) { out.add(result.get(i)); }\n"
            "out;"
        )
    if mode == "chapter_number_asc":
        return (
            "@js:\n"
            "/* legado-toc-reorder:chapter_number_asc */\n"
            "var rows = [];\n"
            "for (var i = 0; i < result.size(); i++) {\n"
            "  var el = result.get(i);\n"
            "  var t = String(el.text() || '');\n"
            "  var m = t.match(/第\\s*(\\d+)\\s*[章节回话集]|(?:chapter|ch\\.?|ep\\.?)\\s*(\\d+)|^\\s*(\\d{1,5})(?:[.、．\\s]|$)/i);\n"
            "  var num = m ? parseInt(m[1] || m[2] || m[3], 10) : -1;\n"
            "  rows.push({ idx: i, num: num, el: el });\n"
            "}\n"
            "rows.sort(function(a, b) {\n"
            "  if (a.num >= 0 && b.num >= 0 && a.num !== b.num) return a.num - b.num;\n"
            "  return a.idx - b.idx;\n"
            "});\n"
            "var out = new java.util.ArrayList();\n"
            "for (var k = 0; k < rows.length; k++) { out.add(rows[k].el); }\n"
            "out;"
        )
    vol_check = (
        f'el.select({json.dumps(volume_selector, ensure_ascii=False)}).size() > 0'
        if volume_selector
        else 'el.select("a[href]").isEmpty()'
    )
    rev_blocks = mode in ("volume_all_reversed", "volume_blocks_reversed")
    rev_items = mode in ("volume_all_reversed", "volume_chapters_reversed")
    lines = [
        "@js:",
        f"/* legado-toc-reorder:{mode} */",
        "var blocks = [], cur = null;",
        "for (var i = 0; i < result.size(); i++) {",
        "  var el = result.get(i);",
        f"  var isVol = {vol_check};",
        "  if (isVol) { cur = { vol: el, items: [] }; blocks.push(cur); }",
        "  else { if (!cur) { cur = { vol: null, items: [] }; blocks.push(cur); } cur.items.push(el); }",
        "}",
    ]
    if rev_blocks:
        lines.append("blocks.reverse();")
    lines.append("var out = new java.util.ArrayList();")
    lines.append("for (var b = 0; b < blocks.length; b++) {")
    lines.append("  if (blocks[b].vol) out.add(blocks[b].vol);")
    if rev_items:
        lines.append("  blocks[b].items.reverse();")
    lines.append("  for (var j = 0; j < blocks[b].items.length; j++) out.add(blocks[b].items[j]);")
    lines.append("}")
    lines.append("out;")
    return "\n".join(lines)


def split_toc_reorder_js(rule: str) -> tuple[str, str, str]:
    """拆分 ``css\\n@js:/* legado-toc-reorder:<mode> */...``，返回 (base_rule, mode, js_body)。"""
    m = re.search(r"(?:^|\n)\s*@js:\s*", rule, re.I)
    if not m:
        return rule, "", ""
    base = rule[: m.start()].strip()
    js_body = rule[m.end() :]
    for dangerous in _DANGEROUS_JS_TOKENS:
        if dangerous in js_body:
            raise RuleNotSupported("JS 规则包含不允许的调用")
    tag_match = re.search(r"/\*\s*legado-toc-reorder:([a-z0-9_]+)\s*\*/", js_body)
    if not tag_match or tag_match.group(1) not in TOC_REORDER_MODES:
        raise RuleNotSupported("本地模拟器仅支持受控目录重排模板，不执行任意 JS")
    return base, tag_match.group(1), js_body


def _extract_order_number_from_text(text: str) -> int | None:
    """提取章节文本中的序数（阿拉伯数字或中文数字），供受控重排模拟使用。"""
    m = re.search(r"第\s*([0-9]+|[一二三四五六七八九十百千零两]+)\s*[章节回话集]", text)
    if m:
        raw = m.group(1)
        if raw.isdigit():
            return int(raw)
        return _cn_num(raw)
    m = re.search(r"(?:chapter|ch\.?|ep\.?)\s*(\d+)", text, re.I)
    if m:
        return int(m.group(1))
    m = re.match(r"^\s*(\d{1,5})(?:[.、．\s]|$)", text)
    if m:
        return int(m.group(1))
    return None


def _cn_num(text: str) -> int:
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    units = {"十": 10, "百": 100, "千": 1000}
    if text and all(c in digits for c in text):
        return int("".join(str(digits[c]) for c in text))
    total = 0
    current = 0
    for ch in text:
        if ch in digits:
            current = digits[ch]
        elif ch in units:
            total += (current or 1) * units[ch]
            current = 0
    return total + current


def _apply_toc_reorder(elements: list[Tag], mode: str, js_body: str = "") -> list[Tag]:
    """以与受控 JS 模板严格等价的纯 Python 逻辑重排目录元素列表。"""
    if not elements or mode not in TOC_REORDER_MODES:
        return elements
    if mode == "page_local_reversed":
        return list(reversed(elements))
    if mode == "chapter_number_asc":
        indexed = [(idx, _extract_order_number_from_text(el.get_text(" ", strip=True)), el) for idx, el in enumerate(elements)]
        # 只对带编号的条目按编号升序重排，无编号条目保留原位置
        numbered_positions = [idx for idx, num, _ in indexed if num is not None]
        numbered_sorted = sorted(
            [(num, idx, el) for idx, num, el in indexed if num is not None],
            key=lambda row: (row[0], row[1]),
        )
        out = list(elements)
        for pos, (_, _, el) in zip(numbered_positions, numbered_sorted):
            out[pos] = el
        return out

    # 分卷块重排：从 JS 片段读取可选卷名选择器，或回退到无 a[href] 判定
    vol_sel = ""
    sel_match = re.search(r'el\.select\("([^"]+)"\)\.size\(\)\s*>\s*0', js_body)
    if sel_match:
        vol_sel = _normalize_css_selector(sel_match.group(1))

    def _is_vol(el: Tag) -> bool:
        if vol_sel:
            try:
                if soupsieve.match(vol_sel, el):
                    return True
                return bool(el.select(vol_sel))
            except Exception:  # noqa: BLE001
                return False
        if el.name == "a" and el.get("href"):
            return False
        return el.select_one("a[href]") is None

    blocks: list[tuple[Tag | None, list[Tag]]] = []
    cur_vol: Tag | None = None
    cur_items: list[Tag] = []
    has_block = False
    for el in elements:
        if _is_vol(el):
            if has_block:
                blocks.append((cur_vol, cur_items))
            cur_vol = el
            cur_items = []
            has_block = True
        else:
            if not has_block:
                cur_vol = None
                cur_items = []
                has_block = True
            cur_items.append(el)
    if has_block:
        blocks.append((cur_vol, cur_items))

    if mode in ("volume_all_reversed", "volume_blocks_reversed"):
        blocks.reverse()
    out: list[Tag] = []
    for vol, items in blocks:
        if vol is not None:
            out.append(vol)
        if mode in ("volume_all_reversed", "volume_chapters_reversed"):
            out.extend(reversed(items))
        else:
            out.extend(items)
    return out


def _normalize_css_selector(selector: str) -> str:
    """把 Legado/JSoup 常见伪类映射为 soupsieve 兼容写法。"""
    selector = re.sub(r":contains\(", ":-soup-contains(", selector)
    selector = re.sub(r":containsOwn\(", ":-soup-contains-own(", selector)
    return selector


def _css_token(token: str) -> str:
    """兼容 Legado 旧式写法：tag.div / class.name / id.content / children。"""
    token = token.strip()
    lowered = token.lower()
    if lowered.startswith("class."):
        return _normalize_css_selector("." + token[6:])
    if lowered.startswith("tag."):
        return _normalize_css_selector(token[4:])
    if lowered.startswith("id."):
        return _normalize_css_selector("#" + token[3:])
    if lowered == "children":
        return "*"
    return _normalize_css_selector(token)


def _apply_index(elements: list[Tag], token: str) -> list[Tag]:
    m = re.fullmatch(r"(-?\d+)", token)
    if not m:
        return elements
    idx = int(m.group(1))
    if idx < 0:
        idx += len(elements)
    return [elements[idx]] if 0 <= idx < len(elements) else []


def _split_trailing_index(token: str) -> tuple[str, int | None]:
    """拆分 Legado 的 ``selector.0`` / ``selector.-1`` 形式索引。"""
    m = re.fullmatch(r"(.+)\.(-?\d+)", token)
    if not m:
        return token, None
    base = m.group(1)
    if not base or base.endswith((".", "#")):
        return token, None
    return base, int(m.group(2))


def _index_elements(elements: list[Tag], index: int) -> list[Tag]:
    if index < 0:
        index += len(elements)
    return [elements[index]] if 0 <= index < len(elements) else []


class RuleExecutor:
    """在一个 HTML 文档上执行 Legado 风格规则。"""

    def __init__(self, html: str, base_url: str = ""):
        self.html = html or ""
        self.base_url = base_url
        self.soup = BeautifulSoup(self.html, "lxml")
        self._lxml_doc: Any = None

    # ------------------------------------------------------------------
    def execute(self, rule: str) -> ExecutionResult:
        rule = (rule or "").strip()
        result = ExecutionResult(rule=rule)
        if not rule:
            result.error = "规则为空"
            return result
        try:
            result.values = self._run(rule)
            result.mode = detect_mode(rule)
            if not result.values:
                result.error = "规则执行结果为空"
        except RuleNotSupported as exc:
            result.error = f"不支持的规则: {exc}"
        except Exception as exc:  # noqa: BLE001 - 模拟器错误需转为报告
            result.error = f"{exc.__class__.__name__}: {exc}"
        return result

    def _run(self, rule: str) -> list[str]:
        mode = detect_mode(rule)
        if mode == "js":
            return self._run_restricted_js(rule)
        if mode == "json":
            return self._run_json(rule)
        cleaned, pattern, replacement, first = split_regex(rule)
        # 多个候选用 || 连接时按顺序尝试，首个非空即返回
        if "||" in cleaned:
            or_parts = split_unquoted(cleaned, "||")
            if len(or_parts) > 1:
                for part in or_parts:
                    part = part.strip()
                    if not part:
                        continue
                    try:
                        vals = self._run(part)
                    except Exception:  # noqa: BLE001
                        continue
                    if vals:
                        if pattern:
                            vals = [self._regex_replace(v, pattern, replacement, first) for v in vals]
                        return [v for v in vals if v]
                return []
        # 多个候选用 && 连接时全部执行，返回并集
        if "&&" in cleaned:
            values: list[str] = []
            for part in split_unquoted(cleaned, "&&"):
                try:
                    values.extend(self._run(part))
                except Exception:  # noqa: BLE001
                    continue
            if pattern:
                values = [self._regex_replace(v, pattern, replacement, first) for v in values]
            return values
        if mode == "xpath":
            values = self._run_xpath(strip_mode_prefix(cleaned))
        else:
            values = self._run_css(strip_mode_prefix(cleaned))
        if pattern:
            values = [self._regex_replace(v, pattern, replacement, first) for v in values]
        return [v for v in values if v]

    def _run_restricted_js(self, rule: str) -> list[str]:
        """只模拟“Base64 解码 document.writeln”这一种受限 JS 规则。

        这既不是通用 JS 引擎，也不执行任意代码；仅用于验证本项目自己生成的
        解码模板。其他 JS 规则一律抛 RuleNotSupported。
        """
        body = strip_mode_prefix(rule)
        if "writeln" not in body or "java.base64Decode" not in body:
            raise RuleNotSupported("本地模拟器只支持受限的 Base64 正文解码 JS 规则")
        for dangerous in (
            "eval(",
            "Function(",
            "fetch(",
            "XMLHttpRequest",
            "require(",
            "process.",
            "import(",
            "java.lang.Runtime",
        ):
            if dangerous in body:
                raise RuleNotSupported("JS 规则包含不允许的调用")
        values = re.findall(r"document\.writeln\([^;]*?'([A-Za-z0-9+/=]{16,})'\)", self.html)
        chunks: list[str] = []
        for value in values:
            try:
                chunks.append(base64.b64decode(value).decode("utf-8", "replace"))
            except (ValueError, TypeError):
                continue
        return ["".join(chunks)] if chunks else []

    def _run_json(self, rule: str) -> list[str]:
        cleaned, pattern, replacement, first = split_regex(rule)
        path = strip_mode_prefix(cleaned)
        try:
            data = json.loads(self.html)
        except json.JSONDecodeError as exc:
            raise RuleError("JSONPath 规则需要 JSON 响应体") from exc
        values = [stringify(v) for v in json_path_values(data, path)]
        if pattern:
            values = [self._regex_replace(v, pattern, replacement, first) for v in values]
        return [v for v in values if v]

    def _run_xpath(self, xpath: str) -> list[str]:
        doc = self._get_lxml()
        try:
            nodes = doc.xpath(xpath)
        except etree.XPathError as exc:
            raise RuleError(f"XPath 语法错误: {exc}") from exc
        values: list[str] = []
        for node in nodes:
            if isinstance(node, etree._Element):
                values.append("".join(node.itertext()).strip())
            else:
                val = str(node).strip()
                if val and self.base_url and ("/@href" in xpath or "/@src" in xpath):
                    val = urljoin(self.base_url, val)
                values.append(val)
        return values

    def _run_css(self, rule: str) -> list[str]:
        tokens = split_unquoted(rule, "@")
        elements: list[Tag] = [self.soup]  # type: ignore[list-item]
        getter = ""
        for token in tokens:
            token = token.strip()
            if not token:
                continue
            lower = token.lower()
            if lower in GETTERS:
                getter = lower
                continue
            if re.fullmatch(r"!\d+", token):
                idx = int(token[1:])
                if 0 <= idx < len(elements):
                    elements = [elements[idx]]
                else:
                    elements = []
                continue
            if re.fullmatch(r"-?\d+", token):
                elements = _apply_index(elements, token)
                continue
            token = _css_token(token)
            token, trailing_index = _split_trailing_index(token)
            selected: list[Tag] = []
            for el in elements:
                try:
                    if el is self.soup:
                        selected.extend(self.soup.select(token))
                    else:
                        selected.extend(el.select(token))
                except Exception as exc:  # noqa: BLE001
                    raise RuleError(f"CSS 选择器错误: {token} ({exc})") from exc
            elements = selected
            if trailing_index is not None:
                elements = _index_elements(elements, trailing_index)
        if not getter:
            raise RuleError("规则缺少取值后缀（例如 @text / @href / @html）")
        return [v for el in elements if (v := self._get_value(el, getter))]

    def _get_value(self, el: Tag, getter: str) -> str:
        if getter in ("text",):
            return el.get_text(" ", strip=True)
        if getter == "owntext":
            return "".join(el.find_all(string=True, recursive=False)).strip()
        if getter in ("html", "innerhtml"):
            # Legado 的 @html 返回 outerHtml（官方 AnalyzeByJSoup: elements.outerHtml()）
            return str(el) if getter == "html" else el.decode_contents()
        if getter == "outerhtml":
            return str(el)
        if getter in URL_GETTERS:
            value = str(el.get(getter, "") or "")
            if value and self.base_url:
                return urljoin(self.base_url, value)
            return value
        if getter in ("title", "content", "value", "alt"):
            return str(el.get(getter, "") or "")
        return ""

    @staticmethod
    def _element_text(el: Tag) -> str:
        return el.get_text(" ", strip=True)

    # ------------------------------------------------------------------
    def execute_on_element(self, element: Tag, rule: str) -> list[str]:
        """把字段规则应用到单个列表项元素上（模拟 bookList/chapterList 后续规则）。"""
        rule = (rule or "").strip()
        if not rule:
            return []
        if detect_mode(rule) == "js":
            raise RuleNotSupported("本地模拟器不执行 JavaScript 规则")
        cleaned, pattern, replacement, first = split_regex(rule)
        if "||" in cleaned:
            or_parts = split_unquoted(cleaned, "||")
            if len(or_parts) > 1:
                for part in or_parts:
                    part = part.strip()
                    if not part:
                        continue
                    try:
                        vals = self.execute_on_element(element, part)
                    except RuleError:
                        continue
                    if vals:
                        if pattern:
                            vals = [self._regex_replace(v, pattern, replacement, first) for v in vals]
                        return [v for v in vals if v]
                return []
        if "&&" in cleaned:
            and_parts = split_unquoted(cleaned, "&&")
            if len(and_parts) > 1:
                merged: list[str] = []
                for part in and_parts:
                    part = part.strip()
                    if not part:
                        continue
                    try:
                        merged.extend(self.execute_on_element(element, part))
                    except RuleError:
                        continue
                if pattern:
                    merged = [self._regex_replace(v, pattern, replacement, first) for v in merged]
                return [v for v in merged if v]
        tokens = split_unquoted(strip_mode_prefix(cleaned), "@")
        if not tokens:
            raise RuleError("规则为空")
        if len(tokens) == 1 and tokens[0].strip().lower() in GETTERS:
            # 允许 "text" / "href" 这类直接取值规则（Legado 对列表项常用写法）
            getter = tokens[0].strip().lower()
            values = [self._get_value(element, getter)]
            values = [v for v in values if v]
            if pattern:
                values = [self._regex_replace(v, pattern, replacement, first) for v in values]
            return [v for v in values if v]
        # 兼容 "@text" / "@href" 写法（首段为空且第二段为 getter）
        if len(tokens) == 2 and not tokens[0].strip() and tokens[1].strip().lower() in GETTERS:
            getter = tokens[1].strip().lower()
            values = [self._get_value(element, getter)]
            values = [v for v in values if v]
            if pattern:
                values = [self._regex_replace(v, pattern, replacement, first) for v in values]
            return [v for v in values if v]
        elements: list[Tag] = [element]
        getter = ""
        for token in tokens:
            token = token.strip()
            if not token:
                continue
            lower = token.lower()
            if lower in GETTERS:
                getter = lower
                continue
            if re.fullmatch(r"!\d+", token):
                idx = int(token[1:])
                elements = [elements[idx]] if 0 <= idx < len(elements) else []
                continue
            if re.fullmatch(r"-?\d+", token):
                elements = _apply_index(elements, token)
                continue
            token = _css_token(token)
            token, trailing_index = _split_trailing_index(token)
            selected: list[Tag] = []
            seen_ids: set[int] = set()
            for el in elements:
                try:
                    # 模拟 JSoup element.select(css) 语义：同时检查元素自身与后代
                    if isinstance(el, Tag) and soupsieve.match(token, el):
                        if id(el) not in seen_ids:
                            seen_ids.add(id(el))
                            selected.append(el)
                    for child in el.select(token):
                        if id(child) not in seen_ids:
                            seen_ids.add(id(child))
                            selected.append(child)
                except Exception as exc:  # noqa: BLE001
                    raise RuleError(f"CSS 选择器错误: {token} ({exc})") from exc
            elements = selected
            if trailing_index is not None:
                elements = _index_elements(elements, trailing_index)
        values = [
            (self._get_value(el, getter) if getter else self._element_text(el))
            for el in elements
        ]
        if not getter:
            raise RuleError("规则缺少取值后缀（例如 @text / @href）")
        values = [v for v in values if v]
        if pattern:
            values = [self._regex_replace(v, pattern, replacement, first) for v in values]
        return [v for v in values if v]

    def select_elements(self, rule: str) -> list[Tag]:
        """执行 bookList / chapterList 规则，返回元素列表。"""
        rule = (rule or "").strip()
        if not rule:
            return []
        reorder_mode = ""
        reorder_js = ""
        if re.search(r"(?:^|\n)\s*@js:\s*", rule, re.I):
            try:
                rule, reorder_mode, reorder_js = split_toc_reorder_js(rule)
            except RuleNotSupported:
                return []
        reverse = rule.startswith('-')
        if reverse:
            rule = rule[1:].lstrip()
        if not rule:
            return []
        if detect_mode(rule) != "css":
            return []
        cleaned, _, _, _ = split_regex(rule)
        elements: list[Tag] = [self.soup]  # type: ignore[list-item]
        for token in split_unquoted(cleaned, "@"):
            token = token.strip()
            if not token or token.lower() in GETTERS:
                continue
            token = _css_token(token)
            selected: list[Tag] = []
            for el in elements:
                try:
                    if el is self.soup:
                        selected.extend(self.soup.select(token))
                    else:
                        selected.extend(el.select(token))
                except Exception:  # noqa: BLE001
                    return []
            elements = selected
        if reverse:
            elements = list(reversed(elements))
        if reorder_mode:
            elements = _apply_toc_reorder(elements, reorder_mode, reorder_js)
        return elements

    # ------------------------------------------------------------------
    @staticmethod
    def _regex_replace(value: str, pattern: str, replacement: str, first: bool) -> str:
        try:
            flags = 0
            # 阅读使用 Java 的 $1 捕获组替换，Python re 使用 \g<1>。
            replacement = re.sub(r'(?<!\\)\$(\d+)', lambda m: r'\g<' + m.group(1) + '>', replacement)
            replacement = replacement.replace(r'\$', '$')
            if first:
                return re.sub(pattern, replacement, value, count=1)
            return re.sub(pattern, replacement, value, flags=flags)
        except re.error as exc:
            raise RuleError(f"正则表达式错误: {exc}") from exc

    def _get_lxml(self):
        if self._lxml_doc is None:
            try:
                self._lxml_doc = lxml_html.fromstring(self.html or "<html></html>")
            except (etree.ParserError, ValueError) as exc:
                raise RuleError(f"HTML 无法解析: {exc}") from exc
        return self._lxml_doc


def validate_rule_syntax(rule: str) -> str:
    """静态检查规则是否明显非法，返回错误信息（空字符串表示未发现问题）。"""
    if not (rule or "").strip():
        return "规则为空"
    if rule.startswith("@js:") or rule.startswith("js:"):
        return "JavaScript 规则无法在本地验证（导出前请人工确认）"
    if rule.startswith("$") and not (rule.startswith("$.") or rule.startswith("$[")):
        return "JSONPath 规则格式可疑"
    return ""
