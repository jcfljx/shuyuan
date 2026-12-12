"""书源 JSON 组装、导入导出、未验证标记测试。"""

from __future__ import annotations

import json

import pytest

from app.exporter.json_exporter import (
    ExportError,
    export_many,
    export_single,
    make_filename,
    mark_unverified,
    parse_import_payload,
    sanitize_header,
    sanitize_source,
)
from app.rule_engine.builder import (
    BOOK_SOURCE_FIELDS_325,
    build_multi_source_json,
    validate_book_source_shape,
)

GOOD_SOURCE = {
    "bookSourceUrl": "https://example.com",
    "bookSourceName": "示例书源",
    "bookSourceGroup": "测试",
    "bookSourceType": 0,
    "enabled": True,
    "enabledExplore": False,
    "searchUrl": "https://example.com/search?q={{key}}",
    "ruleSearch": {
        "bookList": ".book-item",
        "name": "a.title@text",
        "author": ".author@text",
        "bookUrl": "a.title@href",
    },
    "ruleBookInfo": {"name": "h1@text", "author": ".author@text"},
    "ruleToc": {"chapterList": ".chapters li", "chapterName": "a@text", "chapterUrl": "a@href"},
    "ruleContent": {"content": "#content@html"},
    "header": json.dumps({"Cookie": "session=secret", "User-Agent": "test"}),
}


def test_parse_import_payload_forms():
    assert len(parse_import_payload(GOOD_SOURCE)) == 1
    assert len(parse_import_payload([GOOD_SOURCE, GOOD_SOURCE])) == 2
    assert len(parse_import_payload(json.dumps(GOOD_SOURCE))) == 1
    assert len(parse_import_payload({"data": [GOOD_SOURCE]})) == 1
    with pytest.raises(ExportError):
        parse_import_payload("not json")
    with pytest.raises(ExportError):
        parse_import_payload({"foo": "bar"})


def test_export_single_roundtrip_and_sensitive_removal():
    text = export_single(GOOD_SOURCE)
    data = json.loads(text)
    assert isinstance(data, list) and len(data) == 1
    source = data[0]
    header = json.loads(source["header"])
    assert "Cookie" not in header
    assert header["User-Agent"] == "test"
    assert source["bookSourceName"] == "示例书源"
    assert validate_book_source_shape(source) == []


def test_export_many():
    text = export_many([GOOD_SOURCE, {**GOOD_SOURCE, "bookSourceName": "第二个"}])
    data = json.loads(text)
    assert len(data) == 2
    assert data[1]["bookSourceName"] == "第二个"


def test_export_rejects_incomplete_source():
    broken = {**GOOD_SOURCE}
    broken.pop("ruleToc")
    with pytest.raises(ExportError):
        export_single(broken)


def test_validate_shape_rejects_bad_fields():
    bad = {**GOOD_SOURCE, "bookSourceUrl": "ftp://x"}
    errors = validate_book_source_shape(bad)
    assert errors
    bad_rule = json.loads(json.dumps(GOOD_SOURCE))
    bad_rule["ruleSearch"]["unknownField"] = "x"
    assert any("未知字段" in e for e in validate_book_source_shape(bad_rule))


def test_unverified_marking():
    marked = mark_unverified(GOOD_SOURCE, ["搜索失败"])
    assert "未验证草稿" in marked["bookSourceComment"]
    assert "未验证" in marked["bookSourceGroup"]
    assert "搜索失败" in marked["bookSourceComment"]


def test_header_sanitize_and_empty():
    assert sanitize_header('{"Authorization":"Bearer x"}') == ""
    assert "Cookie" not in sanitize_header('{"Cookie":"a","Referer":"https://x"}')
    assert sanitize_header("") == ""


def test_filename_generation():
    assert make_filename([GOOD_SOURCE]) == "示例书源.json"
    assert make_filename([{**GOOD_SOURCE, "bookSourceName": "笔趣阁（自动生成）"}]) == "笔趣阁.json"
    assert make_filename([{**GOOD_SOURCE, "bookSourceName": "笔趣阁 (自动生成)"}]) == "笔趣阁.json"
    assert make_filename([{**GOOD_SOURCE, "bookSourceName": ""}]) == "example.com.json"
    assert make_filename([{**GOOD_SOURCE, "bookSourceName": '测试/网站:*?'}]) == "测试_网站.json"
    assert make_filename([{**GOOD_SOURCE, "bookSourceName": "CON"}]) == "_CON.json"
    assert make_filename([GOOD_SOURCE, {**GOOD_SOURCE, "bookSourceName": "第二个网站"}]) == "示例书源_第二个网站.json"


def test_multi_source_json():
    text = build_multi_source_json([GOOD_SOURCE])
    assert json.loads(text)[0]["bookSourceName"] == "示例书源"


def test_allowed_field_set_matches_target_version():
    assert "bookSourceName" in BOOK_SOURCE_FIELDS_325
    assert "ruleContent" in BOOK_SOURCE_FIELDS_325
    # 3.26 新增字段不应出现在 3.25 的导出白名单里
    assert "exploreStyle" not in BOOK_SOURCE_FIELDS_325
    assert "reviewRule" not in BOOK_SOURCE_FIELDS_325
