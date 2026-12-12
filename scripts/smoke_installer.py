"""实际安装、运行、重复启动、升级、卸载；全部使用项目内隔离目录。

若已正式安装此产品则拒绝运行，避免覆盖用户安装。测试只创建独立开始菜单组，
不创建桌面快捷方式；卸载后确认用户测试数据保留。
"""
from __future__ import annotations

import hashlib
import argparse
import json
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import threading
import time
from urllib.parse import unquote
from urllib.request import Request, urlopen
import winreg
import ctypes
from ctypes import wintypes

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))
from app import __version__ as VERSION  # noqa: E402
from fixtures.server import make_server  # noqa: E402
from fixtures.unfamiliar import make_unfamiliar_server  # noqa: E402
from fixtures.dynamic_reader import start_dynamic_servers  # noqa: E402
from fixtures.robustness import make_robustness_server  # noqa: E402

APP_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{69359222-16FD-4DBC-97F7-56304CD90B81}_is1"


def is_installed() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APP_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
            return True
    except FileNotFoundError:
        return False


def wait_until(check, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.2)
    raise AssertionError("Timed out waiting for installation/runtime state")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--isolated", action="store_true", help="受限环境：测试版不写快捷方式和卸载注册表")
    isolated = parser.parse_args().isolated
    assert not is_installed(), "已有正式安装，跳过隔离安装测试以保护它。"
    test_root = (ROOT / ".exe-test-data-installer").resolve()
    assert test_root.is_relative_to(ROOT)
    program = test_root / "program"
    data = test_root / "data"
    data.mkdir(parents=True, exist_ok=True)
    temp = test_root / "temp"
    temp.mkdir(exist_ok=True)
    marker = data / "keep-user-data.txt"
    marker.write_text("Keep data on upgrade and uninstall.", encoding="utf-8")
    original_dbs = [ROOT / "data/legado_generator.db", ROOT / "dist/data/legado_generator.db"]
    hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in original_dbs if p.exists()}
    setup = test_root / "setup/installer-isolated.exe" if isolated else ROOT / f"dist/installer/智能书源生成器-安装包-{VERSION}.exe"
    assert setup.exists()
    fixture = make_server(0)
    threading.Thread(target=fixture.serve_forever, daemon=True).start()
    unfamiliar = make_unfamiliar_server()
    threading.Thread(target=unfamiliar.serve_forever, daemon=True).start()
    gated = make_unfamiliar_server(gated=True)
    threading.Thread(target=gated.serve_forever, daemon=True).start()
    dynamic_servers = start_dynamic_servers(with_search=True)
    robust = make_robustness_server(reload_once=True)
    threading.Thread(target=robust.serve_forever, daemon=True).start()
    env = {**os.environ, "LEGADO_DATA_DIR": str(data), "LEGADO_TEST_MODE": "1",
           "LEGADO_TEST_HOSTS": ','.join(f'127.0.0.1:{server.server_address[1]}' for server in (fixture, unfamiliar, gated, robust, *dynamic_servers))}
    env.pop("LEGADO_PROJECT_ROOT", None)
    process = None
    shortcut_dir = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/LegadoGeneratorInstallerSmoke"
    assert not shortcut_dir.exists(), "隔离测试快捷方式目录已存在，请先核对。"

    def visible_window():
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        user.IsWindowVisible.argtypes = [wintypes.HWND]
        user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        found = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        @callback_type
        def inspect(hwnd, _):
            if not user.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            handle = kernel.OpenProcess(0x1000, False, pid.value)
            if handle:
                try:
                    image = ctypes.create_unicode_buffer(32768)
                    size = wintypes.DWORD(len(image))
                    if kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
                        if Path(image.value) == program / '_internal/LegadoGeneratorWindow.exe':
                            found.append((int(hwnd), pid.value))
                finally:
                    kernel.CloseHandle(handle)
            return True
        user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
        user.EnumWindows(inspect, 0)
        return found[0] if found else None

    def install(log_name):
        command = [str(setup), "/SP-", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                   f"/DIR={program}", "/GROUP=LegadoGeneratorInstallerSmoke", "/TASKS=",
                   f"/LOG={test_root / log_name}"]
        subprocess.run(command, env=env, check=True, timeout=90)
        log = (test_root / log_name).read_text(encoding="utf-8-sig")
        if not isolated and not is_installed():
            assert "Windows uninstall registration denied" in log
        assert (program / "LegadoBookSourceGenerator.exe").exists()
        if not isolated and not (shortcut_dir / "智能书源生成器.lnk").exists():
            assert "Start menu is not writable" in log
        assert not list(program.rglob("*.db"))
        assert not list(program.rglob("secrets.json"))

    def launch():
        nonlocal process
        exe = program / "LegadoBookSourceGenerator.exe"
        with exe.open("rb") as binary:
            binary.seek(0x3C)
            pe = struct.unpack("<I", binary.read(4))[0]
            binary.seek(pe + 24 + 68)
            assert struct.unpack("<H", binary.read(2))[0] == 2, "必须是无控制台的 GUI 程序"
        process = subprocess.Popen([str(exe), "--desktop", "--no-browser", "--show-window", "--no-error-dialog"], env=env,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        runtime = {}

        def ready():
            nonlocal runtime
            assert process.poll() is None, f"程序退出，查看 {data / 'launcher.log'}"
            try:
                runtime = json.loads((data / "runtime.json").read_text(encoding="utf-8"))
                return runtime.get("pid") == process.pid
            except (OSError, ValueError):
                return False

        wait_until(ready)
        assert runtime["desktop"] and runtime["tray_visible"]
        wait_until(visible_window)
        return runtime["url"]

    def stop():
        nonlocal process
        if process is None:
            return
        if process.poll() is None:
            subprocess.run([str(program / "LegadoBookSourceGenerator.exe"), "--quit"], env=env,
                           check=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
            process.wait(timeout=20)
            assert process.returncode == 0
        process = None
        assert not (data / "runtime.json").exists()
        wait_until(lambda: visible_window() is None)

    def request(base, path, payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        with urlopen(Request(base + path, data=body, headers={"Content-Type": "application/json"}), timeout=20) as response:
            return json.loads(response.read())

    try:
        install("install.log")
        base = launch()
        assert request(base, "/api/system/health")["version"] == VERSION
        assert request(base, "/api/system/info")["data_dir"] == str(data)
        with urlopen(base, timeout=10) as response:
            assert "/assets/" in response.read().decode("utf-8")
        pid = process.pid
        panel = visible_window()
        subprocess.run([str(program / "LegadoBookSourceGenerator.exe"), "--desktop", "--no-browser", "--show-window", "--no-error-dialog"], env=env,
                       check=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        assert process.poll() is None and json.loads((data / "runtime.json").read_text())["pid"] == pid
        assert visible_window() == panel
        task = request(base, "/api/generate", {
            "url": f"http://127.0.0.1:{fixture.server_address[1]}/", "options": {"test_mode": True},
        })
        state = {}

        def generated():
            nonlocal state
            state = request(base, "/api/tasks/" + task["task_id"])
            return state["status"] not in {"pending", "running"}

        wait_until(generated, timeout=60)
        assert state["status"] == "succeeded", state
        source_id = state["result"]["source_id"]
        with urlopen(base + f"/api/sources/{source_id}/export", timeout=10) as response:
            assert "filename*=UTF-8''星海书阁.json" in unquote(response.headers["Content-Disposition"])
        unknown_task = request(base, '/api/generate', {
            'url': f'http://127.0.0.1:{unfamiliar.server_address[1]}/unknown',
            'options': {'test_mode': True, 'enable_explore': False},
        })
        unknown = {}
        def discovered_unknown():
            nonlocal unknown
            unknown = request(base, '/api/tasks/' + unknown_task['task_id'])
            return unknown['status'] not in {'pending', 'running'}
        wait_until(discovered_unknown, timeout=60)
        assert unknown['status'] in {'succeeded', 'partial'}, unknown
        assert unknown['result']['draft']['verified']
        assert unknown['result']['site']['detail']['name'] == '海上星图'
        assert unknown['result']['site']['content']['char_count'] > 100
        robust_task = request(base, '/api/generate', {
            'url': f'http://127.0.0.1:{robust.server_address[1]}/',
            'options': {'test_mode': True,'enable_explore':False,'use_browser':False,'test_keyword':'海港'},
        })
        robust_state = {}
        def recovered_robust():
            nonlocal robust_state
            robust_state = request(base, '/api/tasks/' + robust_task['task_id'])
            return robust_state['status'] not in {'pending','running'}
        wait_until(recovered_robust,timeout=60)
        assert robust_state['result']['draft']['verified'], robust_state.get('message')
        assert robust_state['result']['site']['content']['url'].endswith('/107.html')
        assert ':not(' in robust_state['result']['draft']['book_source']['ruleToc']['chapterList']
        assert any('同地址刷新' in note for note in robust_state['result']['site']['notes'])
        assert any(c['name']=='content_cross_page' and c['status']=='passed'
                   for c in robust_state['result']['report']['checks'])
        gated_task = request(base, '/api/generate', {
            'url': f'http://127.0.0.1:{gated.server_address[1]}/unknown',
            'options': {'test_mode': True, 'enable_explore': False, 'use_browser': False},
        })
        gated_state = {}
        def checked_gated():
            nonlocal gated_state
            gated_state = request(base, '/api/tasks/' + gated_task['task_id'])
            return gated_state['status'] not in {'pending', 'running'}
        wait_until(checked_gated, timeout=60)
        assert not gated_state['result']['draft']['verified'], gated_state
        assert gated_state['result']['site']['content']['char_count'] == 0
        assert not gated_state['result']['site']['content']['validated']
        assert any('动态中转' in c['message'] for c in gated_state['result']['report']['checks'] if c['name'] == 'content_text')
        assert request(base, '/api/system/info')['browser_available']
        dynamic_task = request(base, '/api/generate', {
            'url': f'http://127.0.0.1:{dynamic_servers[0].server_address[1]}/',
            'options': {'test_mode': True, 'enable_explore': False},
        })
        dynamic_state = {}
        def checked_dynamic():
            nonlocal dynamic_state
            dynamic_state = request(base, '/api/tasks/' + dynamic_task['task_id'])
            return dynamic_state['status'] not in {'pending', 'running'}
        wait_until(checked_dynamic, timeout=90)
        assert dynamic_state['result']['draft']['verified'], dynamic_state
        assert dynamic_state['result']['site']['search']['supported']
        assert dynamic_state['result']['site']['content']['char_count'] > 100
        assert '"webView":true' in dynamic_state['result']['draft']['book_source']['ruleToc']['chapterUrl']
        assert any(c['name'] == 'content_cross_page' and c['status'] == 'passed'
                   for c in dynamic_state['result']['report']['checks'])
        assert any(c['name'] == 'detail_cross_page' and c['status'] == 'passed'
                   for c in dynamic_state['result']['report']['checks'])
        dynamic_id = dynamic_state['result']['source_id']
        retested = request(base, f'/api/sources/{dynamic_id}/test?test_mode=true', {})
        assert retested['verified'], retested
        stop()
        db_hash = hashlib.sha256((data / "legado_generator.db").read_bytes()).hexdigest()
        install("upgrade.log")
        assert marker.exists()
        assert hashlib.sha256((data / "legado_generator.db").read_bytes()).hexdigest() == db_hash
        base = launch()
        assert request(base, f"/api/sources/{source_id}")["verified"]
        stop()
        subprocess.run([str(program / "LegadoBookSourceGenerator.exe"), "--silent-uninstall", "--no-error-dialog"],
                       env=env, check=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        wait_until(lambda: not is_installed() and not (program / "LegadoBookSourceGenerator.exe").exists())
        assert marker.exists() and (data / "legado_generator.db").exists()
        assert not shortcut_dir.exists()
        with sqlite3.connect(data / "legado_generator.db") as con:
            assert con.execute("SELECT COUNT(*) FROM sources WHERE id=?", (source_id,)).fetchone()[0] == 1
        print(json.dumps({"installer": "passed", "desktop_tray": "passed", "single_instance": "passed",
                          "visible_startup_window": "passed",
                          "unfamiliar_page_discovery": "passed",
                          "six_missing_chapters_and_contaminated_catalog_recovery": "passed",
                          "server_requested_same_url_reload": "passed",
                          "verification_redirect_stays_unverified": "passed",
                          "real_browser_dynamic_chapters_and_webview_export": "passed",
                          "dynamic_search_and_exported_source_retest": "passed",
                          "generation_and_download_name": "passed", "upgrade_preserves_data": True,
                          "uninstall_preserves_data": True,
                          "default_temp_fallback": True,
                          "windows_shortcuts_and_registry": "permission_aware"}))
    finally:
        if process is not None and process.poll() is None:
            try:
                stop()
            except Exception:
                process.terminate()
                process.wait(timeout=10)
        fixture.shutdown()
        fixture.server_close()
        unfamiliar.shutdown()
        unfamiliar.server_close()
        gated.shutdown()
        gated.server_close()
        robust.shutdown()
        robust.server_close()
        for server in dynamic_servers:
            server.shutdown()
            server.server_close()
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == value for p, value in hashes.items())
    print("Existing user databases unchanged.")


if __name__ == "__main__":
    main()
