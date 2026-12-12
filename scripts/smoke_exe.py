"""在隔离数据目录检查当前便携 EXE，不访问外部网站或用户书源。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import unquote
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fixtures.server import make_server  # noqa: E402


def main() -> None:
    databases = [ROOT / "data/legado_generator.db", ROOT / "dist/data/legado_generator.db"]
    hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in databases if p.exists()}
    test_data = ROOT / ".exe-test-data-maintenance"
    test_data.mkdir(exist_ok=True)
    with ZipFile(ROOT / "dist/智能书源生成器-便携版.zip") as archive:
        names = archive.namelist()
        assert not any(name.split("/")[0] == "data" for name in names)
        assert not any(name.endswith(("secrets.json", ".db", ".log")) for name in names)

    fixture = make_server(0)
    threading.Thread(target=fixture.serve_forever, daemon=True).start()
    fixture_port = fixture.server_address[1]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ, "LEGADO_DATA_DIR": str(test_data), "LEGADO_TEST_MODE": "1",
           "LEGADO_TEST_HOSTS": f"127.0.0.1:{fixture_port}", "PYTHONIOENCODING": "utf-8"}

    def request(path: str, data=None):
        payload = json.dumps(data).encode() if data is not None else None
        req = Request(base + path, data=payload, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=10) as response:
            return json.loads(response.read())

    with (test_data / "smoke.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [str(ROOT / "dist/LegadoBookSourceGenerator.exe"), "--port", str(port), "--no-browser"],
            env=env, cwd=ROOT, stdout=log, stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            deadline = time.monotonic() + 45
            while True:
                if process.poll() is not None:
                    raise RuntimeError(f"EXE exited: {process.returncode}; see {log.name}")
                try:
                    assert request("/api/system/health")["status"] == "ok"
                    break
                except (URLError, TimeoutError):
                    if time.monotonic() > deadline:
                        raise
                    time.sleep(0.3)
            assert request("/api/system/info")["frontend_built"]
            with urlopen(base, timeout=10) as response:
                assert "/assets/" in response.read().decode("utf-8")
            task = request("/api/generate", {
                "url": f"http://127.0.0.1:{fixture_port}/",
                "options": {"test_mode": True, "auto_test": True, "auto_repair": True},
            })
            deadline = time.monotonic() + 60
            while True:
                state = request(f"/api/tasks/{task['task_id']}")
                if state["status"] not in {"pending", "running"}:
                    break
                assert time.monotonic() < deadline, state
                time.sleep(0.2)
            assert state["status"] == "succeeded", state.get("error")
            result = state["result"]
            source_id = result["source_id"]
            assert result["draft"]["verified"]
            source = request(f"/api/sources/{source_id}")
            assert source["verified"]
            assert isinstance(request(f"/api/sources/{source_id}/export"), list)
            with urlopen(base + f"/api/sources/{source_id}/export", timeout=10) as response:
                assert "filename*=UTF-8''星海书阁.json" in unquote(response.headers["Content-Disposition"])
            assert request(f"/api/sources/{source_id}/test?test_mode=true", {})["verified"]

            # 模拟旧版误标过的 JS 草稿，验证实际 EXE 的读取与导出保护。
            legacy = source["book_source"]
            legacy["bookSourceUrl"] += "/legacy-js"
            legacy["ruleContent"]["content"] = "@js:result"
            imported = request("/api/sources/import", {"payload": legacy})
            legacy_id = imported["sources"][0]["id"]
            with sqlite3.connect(test_data / "legado_generator.db") as con:
                con.execute("UPDATE sources SET verified=1,status='verified',report=? WHERE id=?",
                            (json.dumps(result["report"]), legacy_id))
            assert not request(f"/api/sources/{legacy_id}")["verified"]
            try:
                request(f"/api/sources/{legacy_id}/export")
            except HTTPError as exc:
                assert exc.code == 400
            else:
                raise AssertionError("JS draft was exported without explicit allowance")
            print(json.dumps({"exe": "passed", "generation": state["status"],
                              "report": result["report"]["overall"], "verified": source["verified"],
                              "legacy_js_export": "blocked", "archive_excludes_user_data": True}))
        finally:
            process.terminate()
            process.wait(timeout=10)
            fixture.shutdown()
            fixture.server_close()
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == value for p, value in hashes.items())
    print("Existing source databases unchanged.")


if __name__ == "__main__":
    main()
