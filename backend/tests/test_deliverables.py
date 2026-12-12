"""交付物完整性检查：前端构建产物、示例书源。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.exporter.json_exporter import parse_import_payload
from app.rule_engine.builder import validate_book_source_shape

ROOT = Path(__file__).resolve().parents[2]


def test_frontend_dist_exists_and_references_assets():
    dist = ROOT / "frontend" / "dist"
    index = dist / "index.html"
    if not index.exists():
        pytest.skip("前端尚未构建（npm run build）")
    html = index.read_text(encoding="utf-8")
    assert "/assets/" in html
    for asset in (dist / "assets").glob("*"):
        assert asset.is_file()
        assert asset.stat().st_size > 0


def test_example_sources_are_valid():
    for name in ("fixture_verified_source.json", "template_source.json"):
        path = ROOT / "examples" / name
        assert path.exists(), name
        data = parse_import_payload(path.read_text(encoding="utf-8"))
        assert len(data) == 1
        assert validate_book_source_shape(data[0]) == []
        # 示例不得包含敏感字段
        text = json.dumps(data[0], ensure_ascii=False)
        assert "Cookie" not in text
        assert "Authorization" not in text
        assert "sk-" not in text
