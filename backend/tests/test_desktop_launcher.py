"""实际 Windows 命名对象回归：重复启动、退出与数据目录隔离。"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("desktop_runtime_test", ROOT / "packaging/desktop_runtime.py")
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows installer runtime")


def test_single_instance_releases_lock_and_quit_signal(tmp_path):
    first = runtime.InstanceLock(tmp_path)
    second = None
    try:
        assert first.acquired
        assert not first.quit_requested()
        second = runtime.InstanceLock(tmp_path)
        assert not second.acquired
        assert runtime.request_quit(tmp_path)
        assert first.quit_requested()
    finally:
        if second:
            second.close()
        first.close()
    third = runtime.InstanceLock(tmp_path)
    try:
        assert third.acquired
        assert not third.quit_requested()
    finally:
        third.close()


def test_different_data_directories_have_independent_instances(tmp_path):
    first = runtime.InstanceLock(tmp_path / "first")
    second = runtime.InstanceLock(tmp_path / "second")
    try:
        assert first.acquired and second.acquired
        assert runtime.request_quit(tmp_path / "second")
        assert second.quit_requested() and not first.quit_requested()
    finally:
        first.close()
        second.close()


def test_quit_when_not_running_is_harmless(tmp_path):
    assert not runtime.request_quit(tmp_path)


def test_only_optional_taskbar_filter_permission_failure_is_ignored():
    def denied(*args):
        raise PermissionError(13, "restricted", None, 5)

    wrapped = runtime.optional_taskbar_filter(denied, 12345)
    assert wrapped(None, 12345, 1, None) is False
    with pytest.raises(PermissionError):
        wrapped(None, 99999, 1, None)


def test_other_tray_errors_still_propagate():
    def invalid(*args):
        raise OSError(22, "invalid", None, 87)

    with pytest.raises(OSError):
        runtime.optional_taskbar_filter(invalid, 12345)(None, 12345, 1, None)


def test_launcher_uses_persistent_writable_temp_inside_data_directory(monkeypatch, tmp_path):
    import tempfile

    launcher_spec = importlib.util.spec_from_file_location("launcher_temp_test", ROOT / "packaging/launcher.py")
    launcher = importlib.util.module_from_spec(launcher_spec)
    launcher_spec.loader.exec_module(launcher)
    data = tmp_path / "data"
    for key in ("TEMP", "TMP", "LEGADO_PROJECT_ROOT", "LEGADO_DATA_DIR", "PYTHONUTF8", "PYTHONIOENCODING"):
        monkeypatch.setenv(key, os.environ.get(key, ""))
    monkeypatch.setenv("LEGADO_DATA_DIR", str(data))
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    assert launcher.prepare_environment() == data
    expected = data / "cache/temp"
    assert Path(os.environ["TEMP"]) == expected
    assert Path(os.environ["TMP"]) == expected
    with tempfile.TemporaryFile() as file:
        file.write(b"writable after setup exits")
    assert Path(tempfile.gettempdir()) == expected


def test_reopen_existing_shows_visible_controls_without_browser(monkeypatch, tmp_path):
    import json

    (tmp_path / 'runtime.json').write_text(json.dumps({'pid': 1234, 'url': 'http://127.0.0.1:8000'}))
    shown = []
    monkeypatch.setattr(runtime, 'show_status_window', lambda data, url: shown.append((data, url)) or True)
    def blocked_browser(*args):
        raise AssertionError('visible controls must not require a browser process')
    monkeypatch.setattr(runtime.webbrowser, 'open', blocked_browser)
    runtime.reopen_existing(tmp_path, open_browser=False, show_window=True)
    assert shown == [(tmp_path, 'http://127.0.0.1:8000')]


def test_repeat_open_prefers_visible_window_when_browser_is_requested(monkeypatch, tmp_path):
    import json

    (tmp_path / 'runtime.json').write_text(json.dumps({'pid': 1234, 'url': 'http://127.0.0.1:8000'}))
    shown = []
    monkeypatch.setattr(runtime, 'show_status_window', lambda *args: shown.append(args) or True)
    monkeypatch.setattr(runtime.webbrowser, 'open', lambda *args: pytest.fail('should use the visible window'))
    runtime.reopen_existing(tmp_path, open_browser=True)
    assert len(shown) == 1


def test_run_server_opens_desktop_window_without_external_browser(monkeypatch, tmp_path):
    import threading
    import time

    shown = []
    browser_calls = []

    class DummyServer:
        def __init__(self):
            self.started = False
            self.should_exit = False

        def run(self):
            self.started = True
            deadline = time.monotonic() + 5
            while not self.should_exit and time.monotonic() < deadline:
                time.sleep(0.05)

    server = DummyServer()

    def fake_window(data, url):
        shown.append((data, url))
        server.should_exit = True
        return True

    monkeypatch.setattr(runtime, 'show_status_window', fake_window)
    monkeypatch.setattr(runtime, 'request_browser', lambda url: browser_calls.append(url))
    runtime.run_server(
        server,
        data=tmp_path,
        url='http://127.0.0.1:8123',
        title='测试',
        icon_path=tmp_path / 'app.ico',
        desktop=False,
        open_browser=True,
        lock=None,
        show_window=False,
        force_browser=False,
    )
    assert shown == [(tmp_path, 'http://127.0.0.1:8123')]
    assert browser_calls == []
