"""Windows EXE 启动器。

双击 EXE 后：
1. 在用户可写目录（%LOCALAPPDATA%\\LegadoBookSourceGenerator）创建数据目录；
2. 启动只监听 127.0.0.1 的 FastAPI 服务；
3. 自动用默认浏览器打开界面。

关闭这个控制台窗口即可停止服务。
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import traceback
import subprocess
import tempfile
import time
from pathlib import Path

APP_TITLE = "智能书源生成器"


def resource_root() -> Path:
    """PyInstaller onefile 解包目录；开发模式下是项目根目录。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    here = Path(__file__).resolve().parent
    if (here / "backend").exists():
        return here
    if (here.parent / "backend").exists():
        return here.parent
    return here


def data_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "LegadoBookSourceGenerator"


def find_port(start: int = 8000, end: int = 8100) -> int:
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("8000-8100 端口都被占用，无法启动")


def prepare_environment() -> Path:
    root = resource_root()
    configured = os.environ.get("LEGADO_DATA_DIR")
    candidates = [Path(configured)] if configured else [data_root()]
    if getattr(sys, "frozen", False):
        # 绿色版/U 盘：用户目录不可写时退回 exe 旁边
        candidates.append(Path(sys.executable).resolve().parent / "data")
    data = candidates[0]
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            test_file = candidate / ".write_test"
            test_file.write_text("ok", encoding="utf-8")
            test_file.unlink(missing_ok=True)
            data = candidate
            break
        except OSError:
            continue
    else:
        raise RuntimeError("无法写入数据目录，请检查目录权限。")
    os.environ["LEGADO_PROJECT_ROOT"] = str(root)
    os.environ["LEGADO_DATA_DIR"] = str(data)
    runtime_temp = data / "cache" / "temp"
    runtime_temp.mkdir(parents=True, exist_ok=True)
    os.environ["TEMP"] = str(runtime_temp)
    os.environ["TMP"] = str(runtime_temp)
    tempfile.tempdir = None
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    # 开发模式下方便直接运行 launcher.py
    backend = root / "backend"
    if backend.exists() and str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    return data


def uninstall(data: Path, *, silent: bool) -> None:
    from desktop_runtime import InstanceLock, request_quit

    if os.name != "nt" or not getattr(sys, "frozen", False):
        raise RuntimeError("卸载命令仅适用于 Windows 安装版。")
    executable = Path(sys.executable).resolve().parent / "unins000.exe"
    if not executable.is_file():
        raise RuntimeError("未找到卸载程序，请从原安装目录运行。")
    request_quit(data)
    deadline = time.monotonic() + 20
    while True:
        probe = InstanceLock(data)
        available = probe.acquired
        probe.close()
        if available:
            break
        if time.monotonic() > deadline:
            raise RuntimeError("程序仍在退出，请稍后重试卸载。")
        time.sleep(0.2)
    arguments = [str(executable)]
    if silent:
        arguments += ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
    subprocess.Popen(arguments, env=os.environ.copy(), cwd=str(data))


def main() -> int:
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument("--port", type=int, default=0, help="指定端口（默认自动选择）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开桌面窗口和浏览器（自动化检查使用）")
    parser.add_argument("--open-browser", action="store_true", help="启动后额外在默认浏览器中打开网页界面")
    parser.add_argument("--desktop", action="store_true", help="启用托盘图标运行（安装版默认）")
    parser.add_argument("--no-tray", action="store_true", help="不显示托盘（自动化检查使用）")
    parser.add_argument("--quit", action="store_true", help="退出当前用户数据目录对应的实例")
    parser.add_argument("--no-error-dialog", action="store_true", help="只记录启动错误，不弹窗（自动化检查使用）")
    parser.add_argument("--uninstall", action="store_true", help="使用可写临时目录卸载安装版")
    parser.add_argument("--silent-uninstall", action="store_true", help="静默卸载，保留书源和设置")
    parser.add_argument("--show-window", action="store_true", help="显示桌面主窗口（可与 --no-browser 同用）")
    args = parser.parse_args()
    desktop = not args.no_tray and args.desktop
    lock = None
    log_stream = None
    try:
        data = prepare_environment()
        if sys.stdout is None or sys.stderr is None:
            log_path = data / "launcher.log"
            if log_path.exists() and log_path.stat().st_size > 2_000_000:
                log_path.replace(data / "launcher.previous.log")
            log_stream = log_path.open("a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stdout or log_stream
            sys.stderr = sys.stderr or log_stream
        from desktop_runtime import InstanceLock, reopen_existing, request_quit, run_server
        # 安装包同时提供可替换的托盘库源码，优先加载该副本。
        tray_sources = resource_root() / "third_party"
        if tray_sources.is_dir():
            sys.dont_write_bytecode = True
            sys.path.insert(0, str(tray_sources))
        if args.uninstall or args.silent_uninstall:
            uninstall(data, silent=args.silent_uninstall)
            return 0
        if args.quit:
            if os.name == "nt":
                request_quit(data)
            return 0
        if os.name == "nt":
            lock = InstanceLock(data)
            if not lock.acquired:
                reopen_existing(data, open_browser=not args.no_browser, show_window=args.show_window)
                return 0
            (data / "runtime.json").unlink(missing_ok=True)
            if desktop:
                lock.mark_installed()
        port = args.port or find_port()
        url = f"http://127.0.0.1:{port}"
        print(f"{APP_TITLE}\n界面地址: {url}\n数据目录: {data}")
        print("右键托盘图标可退出程序。" if desktop else "关闭本窗口即可停止服务。")
        import uvicorn
        from app.main import app
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info", timeout_graceful_shutdown=5))
        icon_path = resource_root() / "app.ico"
        if not icon_path.exists():
            icon_path = resource_root() / "packaging" / "app.ico"
        run_server(server, data=data, url=url, title=APP_TITLE,
                   icon_path=icon_path, desktop=desktop,
                   open_browser=not args.no_browser, lock=lock,
                   show_window=args.show_window, force_browser=args.open_browser)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        if (desktop or getattr(sys, "frozen", False)) and os.name == "nt" and not args.quit and not args.no_error_dialog:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"启动失败：{exc}\n请查看用户数据目录中的 launcher.log。", APP_TITLE, 0x10)
        return 1
    finally:
        if lock:
            lock.close()
        if log_stream:
            log_stream.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
