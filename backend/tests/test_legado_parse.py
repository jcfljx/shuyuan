"""Legado 规则模拟器测试：CSS / XPath / JSONPath / 正则 / 列表规则。"""

from __future__ import annotations

from app.rule_engine.legado_parse import (
    RuleExecutor,
    RuleNotSupported,
    json_path_values,
    validate_rule_syntax,
)

HTML = """
<html><body>
<div class="book">
  <h1 class="name">测试小说</h1>
  <p class="author">作者：张三</p>
  <a class="cover" href="/images/1.jpg"><img src="cover.jpg"></a>
  <div id="intro">这里是很长的小说简介，用于测试简介提取是否正常。</div>
  <ul class="chapter-list">
    <li><a href="/book/1/chapter/1/">第一章 开始</a></li>
    <li><a href="/book/1/chapter/2/">第二章 继续</a></li>
  </ul>
</div>
</body></html>
"""

URL = "https://example.com/book/1/"


def execute(rule: str) -> list[str]:
    return RuleExecutor(HTML, URL).execute(rule).values


def test_css_text_and_href_absolute():
    assert execute("h1.name@text") == ["测试小说"]
    assert execute("a.cover@href") == ["https://example.com/images/1.jpg"]
    assert execute("a.cover img@src") == ["https://example.com/book/1/cover.jpg"]


def test_css_regex_replace():
    values = execute(r"p.author@text##作者\s*[:：]\s*")
    assert values == ["张三"]


def test_css_chain_and_index():
    assert execute(".chapter-list li.0@text") == ["第一章 开始"]
    assert "第二章 继续" in execute(".chapter-list li.-1@text")[0]


def test_jsoup_legacy_class_syntax():
    assert execute("class.name@text") == ["测试小说"]
    assert execute("id.intro@text")[0].startswith("这里是很长")


def test_xpath():
    assert execute("@XPath://h1/text()") == ["测试小说"]
    assert execute("//p[@class='author']/text()") == ["作者：张三"]


def test_jsonpath():
    data = {"code": 0, "data": {"list": [{"title": "A", "id": 1}, {"title": "B", "id": 2}]}}
    values = json_path_values(data, "$.data.list[*].title")
    assert values == ["A", "B"]
    assert json_path_values(data, "$..title") == ["A", "B"]


def test_json_execution_requires_json_body():
    executor = RuleExecutor('{"data":{"name":"小说"}}')
    assert executor.execute("$.data.name").values == ["小说"]
    html_executor = RuleExecutor("<html></html>")
    assert not html_executor.execute("$.data.name").ok


def test_book_list_selection_and_field_rules():
    executor = RuleExecutor(HTML, URL)
    items = executor.select_elements("ul.chapter-list > li")
    assert len(items) == 2
    assert executor.execute_on_element(items[0], "a@text") == ["第一章 开始"]
    assert executor.execute_on_element(items[0], "a@href") == [
        "https://example.com/book/1/chapter/1/"
    ]


def test_bare_getter_on_anchor():
    executor = RuleExecutor(HTML, URL)
    links = executor.select_elements("ul.chapter-list a")
    assert executor.execute_on_element(links[0], "text") == ["第一章 开始"]
    assert executor.execute_on_element(links[0], "href") == [
        "https://example.com/book/1/chapter/1/"
    ]


def test_rule_without_getter_is_rejected():
    result = RuleExecutor(HTML, URL).execute("h1.name")
    assert not result.ok
    assert "取值后缀" in result.error


def test_js_rule_not_executed():
    executor = RuleExecutor(HTML, URL)
    with pytest.raises(RuleNotSupported):
        # 直接调用内部实现，确认不会执行任意 JS
        executor._run("@js:java.lang.Runtime.getRuntime()")


def test_validate_rule_syntax():
    assert validate_rule_syntax("") != ""
    assert validate_rule_syntax("h1@text") == ""
    assert "JavaScript" in validate_rule_syntax("@js:1+1")


import pytest  # noqa: E402  (放在文件末尾避免遮挡阅读顺序)
