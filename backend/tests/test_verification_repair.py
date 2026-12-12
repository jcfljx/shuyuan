"""回归：关键验证缺失、JS 草稿、历史状态及多模块修复。"""

from __future__ import annotations

import copy
import time

import pytest

from app.analyzer.content import extract_content
from app.analyzer.detail import build_detail_rules
from app.analyzer.extract import extract_detail_fields
from app.analyzer.page import Page
from app.analyzer.site import AnalysisBundle, site_name_of
from app.analyzer.toc import extract_toc
from app.core.config import Settings
from app.core.verification import is_source_verified
from app.models.schemas import RuleCandidate
from app.repair.repairer import repair_rule_candidates
from app.rule_engine.builder import build_book_source
from app.validator.rules_validator import RuleValidator
from fixtures.books import BOOKS
from fixtures.server import chapter_page, detail_page, toc_page


def make_bundle() -> AnalysisBundle:
    root = "https://fixture.example"
    first, second = BOOKS[:2]
    detail = Page(detail_page(first, root=root), root + "/book/1/")
    other = Page(detail_page(second, root=root), root + "/book/2/")
    toc = Page(toc_page(first, 1, root=root), root + "/book/1/toc")
    chapter = Page(chapter_page(first, 1, 1, root=root), root + "/book/1/chapter/1/")
    next_chapter = Page(chapter_page(first, 2, 1, root=root), root + "/book/1/chapter/2/")
    fields = extract_detail_fields(detail)
    return AnalysisBundle(
        root_url=root, input_url=root, site_name="星海书阁",
        detail_page=detail, detail_fields=fields, detail_rules=build_detail_rules(detail, fields),
        second_detail_page=other, second_detail_fields=extract_detail_fields(other),
        toc_page=toc, toc=extract_toc(toc), toc_url=toc.url,
        content_page=chapter, content=extract_content(chapter),
        second_content_page=next_chapter, second_content=extract_content(next_chapter),
    )


def passing_report(names=("detail_name", "toc_list", "content_text")):
    return {"overall": "partial", "checks": [{"name": n, "status": "passed"} for n in names]}


@pytest.mark.parametrize("names,expected", [
    (("detail_name", "toc_list", "content_text"), True),
    (("source_detail", "source_toc", "source_content"), True),
    (("detail_name", "toc_list"), False),
    ((), False),
])
def test_verification_requires_all_critical_checks(names, expected):
    assert is_source_verified({}, passing_report(names)) is expected


@pytest.mark.parametrize("rules", [
    {"content": "@js:java.base64Decode(result)"},
    {"content": "<js>result</js>"},
    {"content": "#content@HTML@JS:result"},
    {"webJs": "document.body.innerText"},
])
def test_js_source_stays_draft_with_passing_report(rules):
    assert not is_source_verified({"ruleContent": rules}, passing_report())


@pytest.fixture
def isolated_repository(monkeypatch, tmp_path):
    import app.storage.db as db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "sources.db")
    monkeypatch.setattr(db, "_initialized", False)
    db.init_db()
    return db.repository


def test_storage_edit_restore_and_old_flags_use_shared_standard(isolated_repository):
    import app.storage.db as db

    repo = isolated_repository
    source = build_book_source(make_bundle(), Settings()).book_source
    source_id = repo.upsert(source, report=passing_report())
    assert repo.get(source_id)["verified"]
    edited = copy.deepcopy(source)
    edited["ruleContent"]["content"] = "#missing@html"
    repo.update_book_source(source_id, edited)
    assert repo.get(source_id)["report"] is None
    assert not repo.get(source_id)["verified"]
    assert repo.restore_version(source_id, 1)
    assert repo.get(source_id)["report"] is None
    repo.update_status(source_id, passing_report(("detail_name",)))
    assert not repo.get(source_id)["verified"]
    # 模拟旧版本存下来的错误标记，读取时也不能信任。
    with db.get_connection() as con:
        con.execute("UPDATE sources SET verified=1,status='verified' WHERE id=?", (source_id,))
    assert not repo.get(source_id)["verified"]
    assert repo.get(source_id)["status"] == "draft"
    assert all(not row["verified"] for row in repo.list())


def test_js_draft_export_is_blocked_even_after_retest(client, isolated_repository):
    import app.storage.db as db

    repo = isolated_repository
    source = build_book_source(make_bundle(), Settings()).book_source
    source["ruleContent"]["content"] = "@js:result"
    source_id = repo.upsert(source, report=passing_report())
    repo.update_status(source_id, passing_report())
    assert not repo.get(source_id)["verified"]
    with db.get_connection() as con:
        con.execute("UPDATE sources SET verified=1,status='verified' WHERE id=?", (source_id,))
    assert client.get(f"/api/sources/{source_id}/export").status_code == 400
    assert client.post("/api/sources/export", json={"ids": [source_id]}).status_code == 400
    response = client.get(f"/api/sources/{source_id}/export?allow_unverified=true")
    assert response.status_code == 200
    assert "未验证草稿" in response.json()[0]["bookSourceComment"]


def test_multimodule_repair_is_revalidated_and_survives_rebuild():
    bundle = make_bundle()
    for rule in bundle.detail_rules:
        if rule.field in {"name", "author", "coverUrl"}:
            rule.rule = ".missing@text"
    bundle.toc.chapter_list_rule = ".missing"
    bundle.content.selector = "#missing"
    broken = build_book_source(bundle, Settings()).book_source
    original = copy.deepcopy(broken)
    before = RuleValidator(bundle).validate(broken)
    fixed, actions = repair_rule_candidates(bundle, broken, before.checks)
    assert broken == original
    assert all(a.success for a in actions)
    repaired_fields = {a.field for a in actions}
    assert {"ruleBookInfo.name", "ruleBookInfo.author", "ruleBookInfo.coverUrl",
            "ruleToc.chapterList", "ruleContent.content"} <= repaired_fields
    report = RuleValidator(bundle).validate(fixed)
    assert report.local_parse_verified
    rebuilt = build_book_source(bundle, Settings(), report=report)
    assert rebuilt.verified
    for group in ("ruleBookInfo", "ruleToc", "ruleContent"):
        assert rebuilt.book_source[group] == fixed[group]


def test_repair_rejects_candidate_that_breaks_cross_page_validation():
    bundle = make_bundle()
    for page, cls in ((bundle.detail_page, "first-only"), (bundle.second_detail_page, "second-only")):
        page.soup.select_one("h1")["class"].append(cls)
        page.html = str(page.soup)
    name_rule = next(r for r in bundle.detail_rules if r.field == "name")
    name_rule.rule = ".second-only@text"
    name_rule.candidates = [
        RuleCandidate(field="name", rule=".first-only@text", score=1000),
        RuleCandidate(field="name", rule="h1.book-name@text", score=99),
    ]
    source = build_book_source(bundle, Settings()).book_source
    report = RuleValidator(bundle).validate(source)
    fixed, actions = repair_rule_candidates(bundle, source, report.checks)
    assert any(not a.success and a.new_rule == ".first-only@text" for a in actions)
    assert fixed["ruleBookInfo"]["name"] == "h1.book-name@text"
    after = RuleValidator(bundle).validate(fixed)
    assert next(c for c in after.checks if c.name == "detail_cross_page").status == "passed"


def test_failed_repair_preserves_original_source_and_bundle():
    bundle = make_bundle()
    heading = bundle.second_detail_page.soup.select_one("h1")
    heading.name = "h2"
    heading["class"] = ["second-only"]
    bundle.second_detail_page.html = str(bundle.second_detail_page.soup)
    name_rule = next(r for r in bundle.detail_rules if r.field == "name")
    name_rule.rule = ".second-only@text"
    source = build_book_source(bundle, Settings()).book_source
    report = RuleValidator(bundle).validate(source)
    fixed, actions = repair_rule_candidates(bundle, source, report.checks)
    assert actions and all(not a.success for a in actions)
    assert fixed == source
    assert name_rule.rule == ".second-only@text"


def test_missing_chapter_links_fail_validation_and_can_be_repaired():
    bundle = make_bundle()
    source = build_book_source(bundle, Settings()).book_source
    source["ruleToc"]["chapterUrl"] = ".missing@href"
    report = RuleValidator(bundle).validate(source)
    assert next(c for c in report.checks if c.name == "toc_list").status == "failed"
    fixed, actions = repair_rule_candidates(bundle, source, report.checks)
    assert any(a.field == "ruleToc.chapterUrl" and a.success for a in actions)
    assert RuleValidator(bundle).validate(fixed).local_parse_verified


def test_clean_content_needs_no_cleanup_but_bad_regex_is_reported():
    bundle = make_bundle()
    source = build_book_source(bundle, Settings()).book_source
    source["ruleContent"]["content"] = "#content@html"
    report = RuleValidator(bundle).validate(source)
    assert next(c for c in report.checks if c.name == "content_clean").status == "partial"
    # 新页面本身没有广告，不应该因没有净化动作而降级。
    clean_html = bundle.content_page.html.replace('<p class="read-tip">请记住本站域名，方便下次阅读。</p>', '')
    bundle.content_page = Page(clean_html, bundle.content_page.url)
    bundle.content = extract_content(bundle.content_page)
    source = build_book_source(bundle, Settings()).book_source
    report = RuleValidator(bundle).validate(source)
    assert next(c for c in report.checks if c.name == "content_clean").status == "not_applicable"


def test_site_name_ignores_theme_controls_in_logo():
    page = Page('<title>小说分类_星海书阁</title><div class="logo"><a>换肤</a></div>', 'https://fixture.example/')
    assert site_name_of(page) == "星海书阁"


def test_missing_separate_toc_entry_is_repaired():
    bundle = make_bundle()
    source = build_book_source(bundle, Settings()).book_source
    source["ruleBookInfo"].pop("tocUrl")
    report = RuleValidator(bundle).validate(source)
    assert next(c for c in report.checks if c.name == "detail_toc_url").status == "failed"
    fixed, actions = repair_rule_candidates(bundle, source, report.checks)
    assert any(a.field == "ruleBookInfo.tocUrl" and a.success for a in actions)
    assert fixed["ruleBookInfo"]["tocUrl"]


def test_toc_pagination_is_executed_without_content_pagination():
    bundle = make_bundle()
    root = bundle.root_url
    bundle.toc_page = Page(toc_page(BOOKS[1], 1, root=root), root + "/book/2/toc")
    bundle.toc = extract_toc(bundle.toc_page)
    bundle.content_page = bundle.second_content_page
    bundle.content = extract_content(bundle.content_page)
    assert not bundle.content.paginated
    source = build_book_source(bundle, Settings()).book_source
    source["ruleToc"]["nextTocUrl"] = ".missing@href"
    report = RuleValidator(bundle).validate(source)
    assert next(c for c in report.checks if c.name == "pagination").status == "not_applicable"
    assert next(c for c in report.checks if c.name == "toc_pagination").status == "partial"
    fixed, actions = repair_rule_candidates(bundle, source, report.checks)
    assert any(a.field == "ruleToc.nextTocUrl" and a.success for a in actions)
    report = RuleValidator(bundle).validate(fixed)
    assert next(c for c in report.checks if c.name == "toc_pagination").status == "passed"


def test_generation_saves_repaired_rules(client, isolated_repository, base_url, monkeypatch):
    import app.services.generator as generator

    bundle = make_bundle()
    bundle.toc.chapter_list_rule = ".missing"
    bundle.content.selector = "#missing"

    async def analyze(*args, **kwargs):
        return bundle

    monkeypatch.setattr(generator, "analyze_site", analyze)
    response = client.post("/api/generate", json={
        "url": base_url, "options": {"test_mode": True, "auto_repair": True},
    })
    task_id = response.json()["task_id"]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        state = client.get(f"/api/tasks/{task_id}").json()
        if state["status"] not in {"pending", "running"}:
            break
        time.sleep(0.05)
    assert state["status"] in {"succeeded", "partial"}, state
    result = state["result"]
    assert result["repairs"] and all(a["success"] for a in result["repairs"])
    row = isolated_repository.get(result["source_id"])
    assert row["verified"] == result["draft"]["verified"] is True
    assert row["book_source"]["ruleContent"]["content"].startswith("#content@html")
    assert client.get(f"/api/sources/{row['id']}/export").status_code == 200
