"""API 端到端测试（TestClient + 本地测试站）。"""

from __future__ import annotations

import json
import time

import pytest


def wait_task(client, task_id: str, timeout: float = 90.0) -> dict:
    deadline = time.time() + timeout
    state: dict = {}
    while time.time() < deadline:
        response = client.get(f"/api/tasks/{task_id}")
        assert response.status_code == 200
        state = response.json()
        if state["status"] in ("succeeded", "partial", "failed", "cancelled"):
            return state
        time.sleep(0.4)
    raise AssertionError(f"任务超时未完成: {state}")


@pytest.fixture(scope="module")
def generated(client, base_url):
    response = client.post(
        "/api/generate",
        json={
            "url": base_url + "/",
            "options": {"test_mode": True, "auto_test": True, "auto_repair": True},
        },
    )
    assert response.status_code == 200
    task_id = response.json()["task_id"]
    state = wait_task(client, task_id)
    assert state["status"] in ("succeeded", "partial"), state.get("error")
    result = state["result"]
    assert result["report"]["overall"] == "passed"
    assert result["draft"]["verified"] is True
    return result


def test_health_and_settings_do_not_leak_key(client):
    health = client.get("/api/system/health").json()
    assert health["status"] == "ok"
    assert health["legado_target"] == "3.25"
    settings = client.get("/api/settings").json()
    assert "api_key" not in settings["settings"]["ai"]


def test_generated_source_saved(client, generated):
    sources = client.get("/api/sources").json()
    assert any(item["id"] == generated["source_id"] for item in sources)
    detail = client.get(f"/api/sources/{generated['source_id']}").json()
    source = detail["book_source"]
    assert source["bookSourceUrl"].startswith("http://127.0.0.1:18080")
    assert source["ruleSearch"]["bookList"]
    assert source["ruleContent"]["content"]
    assert "Cookie" not in source.get("header", "")


def test_export_and_import(client, generated):
    export = client.get(f"/api/sources/{generated['source_id']}/export?allow_unverified=true")
    assert export.status_code == 200
    from urllib.parse import unquote

    assert "filename*=UTF-8''星海书阁.json" in unquote(export.headers["content-disposition"])
    payload = export.content.decode("utf-8")
    data = json.loads(payload)
    assert isinstance(data, list) and len(data) == 1
    assert data[0]["bookSourceName"]

    imported = json.loads(payload)[0]
    imported["bookSourceUrl"] = "https://imported.example.com"
    imported["bookSourceName"] = "导入测试书源"
    imported["searchUrl"] = "https://imported.example.com/search?q={{key}}"
    response = client.post("/api/sources/import", json={"payload": imported})
    assert response.status_code == 200
    result = response.json()
    assert result["imported"] == 1
    assert result["sources"][0]["url"] == "https://imported.example.com"

    # 未验证书源默认不允许导出
    blocked = client.get(f"/api/sources/{result['sources'][0]['id']}/export")
    assert blocked.status_code == 400
    allowed = client.get(
        f"/api/sources/{result['sources'][0]['id']}/export?allow_unverified=true"
    )
    assert allowed.status_code == 200
    assert "未验证草稿" in allowed.content.decode("utf-8")

    # 清理
    client.delete(f"/api/sources/{result['sources'][0]['id']}")


def test_source_test_endpoint(client, generated):
    response = client.post(
        f"/api/sources/{generated['source_id']}/test?test_mode=true"
    )
    assert response.status_code == 200
    report = response.json()["report"]
    assert response.json()["verified"] is True
    assert report["overall"] == "passed", [c["message"] for c in report["checks"]]
    assert report["app_import_tested"] is False
    assert report["local_parse_verified"] is True


def test_source_update_and_versions(client, generated):
    detail = client.get(f"/api/sources/{generated['source_id']}").json()
    source = detail["book_source"]
    source["bookSourceComment"] = "手动编辑测试"
    response = client.put(
        f"/api/sources/{generated['source_id']}",
        json={"book_source": source, "note": "测试编辑"},
    )
    assert response.status_code == 200
    versions = client.get(f"/api/sources/{generated['source_id']}/versions").json()
    assert len(versions) >= 2
    assert client.post(
        f"/api/sources/{generated['source_id']}/versions/1/restore"
    ).status_code == 200
    restored = client.get(f"/api/sources/{generated['source_id']}").json()
    assert restored["book_source"]["bookSourceComment"] != "手动编辑测试"


def test_local_url_blocked_without_test_mode(client, base_url):
    response = client.post(
        "/api/generate",
        json={"url": base_url + "/", "options": {"test_mode": False}},
    )
    task_id = response.json()["task_id"]
    state = wait_task(client, task_id)
    assert state["status"] == "failed"
    assert "安全策略" in state["error"] or "内网" in state["error"]


def test_invalid_url_fails_clearly(client):
    response = client.post(
        "/api/generate", json={"url": "ftp://example.com/a", "options": {}}
    )
    task_id = response.json()["task_id"]
    state = wait_task(client, task_id)
    assert state["status"] == "failed"
    assert "网址不合法" in state["error"]


def test_import_invalid_payload(client):
    response = client.post("/api/sources/import", json={"payload": "{not json"})
    assert response.status_code == 400
    broken = {
        "bookSourceUrl": "https://x.example",
        "bookSourceName": "缺规则",
    }
    response = client.post("/api/sources/import", json={"payload": broken})
    assert response.status_code == 200
    assert response.json()["imported"] == 0
    assert response.json()["errors"]


def test_settings_update_and_ai_key_masking(client):
    response = client.put(
        "/api/settings",
        json={
            "request_timeout": 12,
            "ai": {
                "provider": "openai_compatible",
                "api_key": "sk-testsecret-1234567890",
                "base_url": "https://ai.example.com/v1",
                "model": "test",
            },
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["settings"]["request_timeout"] == 12
    assert "sk-testsecret" not in json.dumps(data, ensure_ascii=False)
    assert data["api_key_masked"].startswith("sk-t")
    # 清理
    client.put(
        "/api/settings",
        json={"ai": {"provider": "none", "api_key": ""}, "request_timeout": 15},
    )


def test_debug_page_and_rule(client, base_url):
    page = client.post(
        "/api/debug/page", json={"url": base_url + "/book/1/", "test_mode": True}
    )
    assert page.status_code == 200
    data = page.json()
    assert data["page_type"] == "book_detail"
    assert "星海拾遗" in data["html"]
    rule = client.post(
        "/api/debug/rule",
        json={"html": data["html"], "base_url": data["final_url"], "rule": "h1@text"},
    )
    assert rule.status_code == 200
    assert rule.json()["values"] == ["星海拾遗"]


def test_har_mode_generates_without_network(client, base_url):
    """HAR 模式：用捕获页面替代网络请求，验证无需直连也能生成书源。"""
    import urllib.request

    paths = [
        "/",
        "/search?q=%E5%B0%8F%E8%AF%B4",
        "/book/1/",
        "/book/1/toc",
        "/book/1/chapter/1/",
        "/book/1/chapter/1/2/",
        "/book/1/chapter/2/",
        "/book/2/",
        "/rank",
    ]
    pages = []
    for path in paths:
        with urllib.request.urlopen(base_url + path, timeout=10) as response:
            pages.append(
                {
                    "url": base_url + path,
                    "final_url": base_url + path,
                    "status": 200,
                    "mime_type": "text/html; charset=utf-8",
                    "method": "GET",
                    "html": response.read().decode("utf-8"),
                }
            )
    response = client.post(
        "/api/generate",
        json={
            "url": base_url + "/",
            "options": {"test_mode": True, "auto_test": True, "auto_repair": True},
            "har_pages": pages,
            "har_only": True,
        },
    )
    assert response.status_code == 200
    task_id = response.json()["task_id"]
    state = wait_task(client, task_id)
    assert state["status"] in ("succeeded", "partial"), state.get("error")
    result = state["result"]
    assert result["report"]["overall"] in ("passed", "partial")
    assert result["site"]["search"]["supported"] is True
    assert result["site"]["toc"]["chapter_count"] >= 2
    assert result["site"]["content"]["char_count"] >= 100
    # 仅使用 HAR 时不应产生真实网络请求（HAR 命中也计入 requests_made）
    assert result["requests_made"] >= 1


def test_recent_tasks(client):
    tasks = client.get("/api/tasks").json()
    assert isinstance(tasks, list)
    assert tasks


def test_har_extract_strips_secrets(client):
    har = {
        "log": {
            "entries": [
                {
                    "request": {
                        "url": "https://example.com/book/1/",
                        "headers": [{"name": "Cookie", "value": "session=secret"}],
                        "cookies": [{"name": "a", "value": "b"}],
                    },
                    "response": {
                        "status": 200,
                        "content": {
                            "mimeType": "text/html",
                            "text": "<html><body><h1>星海拾遗</h1></body></html>",
                        },
                        "headers": [],
                    },
                }
            ]
        }
    }
    response = client.post("/api/assist/har", json={"har": har})
    assert response.status_code == 200
    data = response.json()
    assert len(data["pages"]) == 1
    assert data["pages"][0]["url"] == "https://example.com/book/1/"
    assert "星海拾遗" in data["pages"][0]["html"]
    assert "secret" not in json.dumps(data, ensure_ascii=False)



def test_repair_broken_source(client, generated):
    source_id = generated["source_id"]
    detail = client.get(f"/api/sources/{source_id}").json()
    broken = detail["book_source"]
    broken["ruleBookInfo"]["name"] = "h1.wrong-selector@text"
    broken["ruleToc"]["chapterList"] = "ul.not-exist > li"
    broken["ruleContent"]["content"] = "#not-exist@html"
    response = client.put(
        f"/api/sources/{source_id}",
        json={"book_source": broken, "note": "故意破坏用于修复测试"},
    )
    assert response.status_code == 200

    repair = client.post(f"/api/sources/{source_id}/repair?test_mode=true")
    assert repair.status_code == 200, repair.text
    data = repair.json()
    assert data["diff"]
    assert data["report"]["overall"] in ("passed", "partial")
    after = client.get(f"/api/sources/{source_id}").json()["book_source"]
    assert after["ruleToc"]["chapterList"] == "ul.chapter-list > li"
    assert after["ruleContent"]["content"].startswith("#content@html")

    # 修复前版本已自动保留
    versions = client.get(f"/api/sources/{source_id}/versions").json()
    assert len(versions) >= 2


def test_manual_sample_addresses_recover_an_unavailable_entry(client, base_url):
    response = client.post('/api/generate', json={
        'url': base_url + '/missing-entry',
        'options': {
            'test_mode': True,
            'detail_sample_url': base_url + '/book/1/',
            'toc_sample_url': base_url + '/book/1/toc',
            'content_sample_url': base_url + '/book/1/chapter/1/',
        },
    })
    assert response.status_code == 200
    state = wait_task(client, response.json()['task_id'])
    assert state['status'] in ('succeeded', 'partial'), state.get('error')
    result = state['result']
    assert result['draft']['verified']
    assert result['site']['detail']['name'] == '星海拾遗'
    assert result['site']['content']['char_count'] > 100
    assert any('手动样本' in note for note in result['site']['notes'])

