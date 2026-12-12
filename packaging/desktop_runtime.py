"""Windows 单实例、退出信号和托盘；不增加 HTTP 控制接口。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
import time
import webbrowser
import subprocess
import sys

INSTALL_MUTEX = r"Local\LegadoBookSourceGenerator.Installed"


def optional_taskbar_filter(native, taskbar_message):
    """低权限会话可能不允许修改消息筛选；仅该可选通知可跳过。"""
    def apply(window, message, action, change):
        try:
            return native(window, message, action, change)
        except PermissionError as exc:
            if exc.winerror != 5 or message != taskbar_message:
                raise
            logging.getLogger(__name__).warning("当前会话不允许设置任务栏重启消息筛选，跳过此可选设置。")
            return False
    return apply


def instance_name(data: Path) -> str:
    digest = hashlib.sha256(str(data.resolve()).casefold().encode("utf-8")).hexdigest()[:24]
    return "Local\\LegadoBookSourceGenerator." + digest


def kernel_api():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenEventW.restype = wintypes.HANDLE
    kernel.SetEvent.argtypes = [wintypes.HANDLE]
    kernel.SetEvent.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


class InstanceLock:
    def __init__(self, data: Path):
        self.data = data
        self.kernel = kernel_api()
        self.mutex = self.kernel.CreateMutexW(None, False, instance_name(data))
        if not self.mutex:
            raise ctypes.WinError(ctypes.get_last_error())
        self.acquired = ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
        self.event = None
        self.installed_mutex = None
        if self.acquired:
            self.event = self.kernel.CreateEventW(None, True, False, instance_name(data) + ".Quit")
            if not self.event:
                self.close()
                raise ctypes.WinError(ctypes.get_last_error())

    def mark_installed(self):
        self.installed_mutex = self.kernel.CreateMutexW(None, False, INSTALL_MUTEX)
        if not self.installed_mutex:
            raise ctypes.WinError(ctypes.get_last_error())

    def quit_requested(self) -> bool:
        return bool(self.event and self.kernel.WaitForSingleObject(self.event, 0) == 0)

    def close(self):
        for field in ("event", "installed_mutex", "mutex"):
            handle = getattr(self, field, None)
            if handle:
                self.kernel.CloseHandle(handle)
                setattr(self, field, None)


def request_quit(data: Path) -> bool:
    kernel = kernel_api()
    handle = kernel.OpenEventW(2, False, instance_name(data) + ".Quit")
    if not handle:
        return False
    try:
        return bool(kernel.SetEvent(handle))
    finally:
        kernel.CloseHandle(handle)


def show_status_window(data: Path, url: str) -> bool:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1] / "build/desktop-ui"))
    window = root / "LegadoGeneratorWindow.exe"
    if os.name != "nt" or not window.is_file():
        logging.getLogger(__name__).warning("启动窗口不可用，操作地址：%s", url)
        return False
    subprocess.Popen([str(window), url, str(data), sys.executable], env=os.environ.copy())
    return True


def request_browser(url: str) -> None:
    # Shell 请求可能被系统阻塞，不让它影响服务监控和退出信号。
    def open_page():
        try:
            accepted = webbrowser.open(url)
            logging.getLogger(__name__).info("浏览器打开请求：%s，地址：%s", accepted, url)
        except Exception:
            logging.getLogger(__name__).exception("无法自动打开浏览器，操作地址：%s", url)
    threading.Thread(target=open_page, daemon=True, name="open-browser").start()


def reopen_existing(data: Path, *, open_browser: bool, show_window: bool = False) -> None:
    # 首次启动还在初始化时，等待已有实例发布已就绪地址。
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            state = json.loads((data / "runtime.json").read_text(encoding="utf-8"))
            url = state["url"]
            if url.startswith("http://127.0.0.1:") and state.get("pid"):
                if open_browser or show_window:
                    if not show_status_window(data, url):
                        if open_browser:
                            webbrowser.open(url)
                return
        except (OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(0.1)
    raise RuntimeError("已有实例仍在启动，请稍后重试；可查看数据目录中的 launcher.log。")


def run_server(server, *, data: Path, url: str, title: str, icon_path: Path,
               desktop: bool, open_browser: bool, lock: InstanceLock | None,
               show_window: bool = False, force_browser: bool = False) -> None:
    icon = None
    finished = threading.Event()
    cancelled = threading.Event()
    failures = []
    state_path = data / "runtime.json"
    state_path.unlink(missing_ok=True)

    def stop(*_):
        server.should_exit = True
        if icon is not None:
            icon.stop()

    if desktop:
        try:
            import pystray
            from PIL import Image
            if os.name == "nt":
                from pystray._util import win32
                win32.ChangeWindowMessageFilterEx = optional_taskbar_filter(
                    win32.ChangeWindowMessageFilterEx, win32.WM_TASKBARCREATED
                )

            icon = pystray.Icon("LegadoBookSourceGenerator", Image.open(icon_path), title, menu=pystray.Menu(
                pystray.MenuItem("打开主窗口", lambda *_: show_status_window(data, url), default=True),
                pystray.MenuItem("打开数据和日志目录", lambda *_: os.startfile(str(data))),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出程序", stop),
            ))
        except ImportError:
            logging.getLogger(__name__).warning("未安装托盘依赖，改为独立桌面窗口模式。")
            icon = None

    def serve():
        try:
            server.run()
        except BaseException as exc:
            failures.append(exc)
        finally:
            finished.set()

    worker = threading.Thread(target=serve, daemon=True, name="local-web-service")

    def monitor():
        deadline = time.monotonic() + 30
        while not server.started:
            if finished.wait(0.1):
                stop()
                return
            if time.monotonic() > deadline:
                failures.append(RuntimeError("本地服务启动超时，请查看日志。"))
                stop()
                return
        state_path.write_text(json.dumps({
            "pid": os.getpid(), "url": url, "desktop": desktop,
            "tray_visible": bool(icon is not None and icon.visible),
        }, ensure_ascii=False), encoding="utf-8")
        if show_window or open_browser:
            window_opened = show_status_window(data, url)
            # 默认仅打开原生桌面主窗口，不再自动弹出外部浏览器；
            # 仅当用户显式请求 --open-browser 或桌面窗口不可用时回退浏览器。
            if force_browser or (open_browser and not window_opened):
                request_browser(url)
        while not finished.wait(0.2):
            if lock and lock.quit_requested():
                stop()
                return
        stop()

    watcher = threading.Thread(target=monitor, daemon=True, name="service-monitor")
    try:
        if icon is not None:
            def setup(tray):
                if cancelled.is_set():
                    return
                try:
                    tray.visible = True
                    worker.start()
                    watcher.start()
                except Exception as exc:
                    failures.append(exc)
                    stop()
            try:
                icon.run(setup=setup)
            except BaseException:
                cancelled.set()
                # 释放库内部等候 ready 的非 daemon setup 线程，避免启动失败后残留。
                try:
                    icon._mark_ready()
                except Exception:
                    pass
                raise
        else:
            worker.start()
            watcher.start()
            while worker.is_alive():
                worker.join(0.3)
    except KeyboardInterrupt:
        stop()
    finally:
        stop()
        if worker.ident is not None:
            worker.join(15)
        if watcher.ident is not None:
            watcher.join(2)
        state_path.unlink(missing_ok=True)
    if worker.is_alive():
        raise RuntimeError("服务尚未完全停止，请查看日志。")
    if failures:
        raise RuntimeError(f"本地服务启动失败：{failures[0]}") from failures[0]
