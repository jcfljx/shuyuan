# -*- mode: python ; coding: utf-8 -*-
"""安装版：无控制台窗口，托盘管理本地服务。"""
import os
import importlib.metadata
import pystray
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.dirname(os.path.abspath(SPECPATH))
BACKEND = os.path.join(ROOT, "backend")
hiddenimports = []
for package in ("uvicorn", "anyio", "app", "pystray", "playwright.sync_api"):
    hiddenimports += collect_submodules(package)

# 托盘库源码及授权随包提供，允许使用者查看、替换和修改 LGPL 库。
extra_datas = [(os.path.dirname(pystray.__file__), "third_party/pystray")]
for name in ("pystray", "Pillow", "six", "playwright", "pyee", "greenlet"):
    distribution = importlib.metadata.distribution(name)
    for entry in distribution.files or []:
        if os.path.basename(str(entry)).upper().startswith(("LICENSE", "COPYING")):
            extra_datas.append((str(distribution.locate_file(entry)), "third_party/licenses/" + name))

a = Analysis(
    [os.path.join(ROOT, "packaging", "launcher.py")],
    pathex=[BACKEND, os.path.join(ROOT, "packaging")], binaries=[],
    datas=[(os.path.join(ROOT, "frontend", "dist"), "frontend/dist"),
           (os.path.join(ROOT, "packaging", "app.ico"), "."),
           (os.path.join(ROOT, "build", "desktop-ui", "LegadoGeneratorWindow.exe"), ".")] + collect_data_files("certifi") + collect_data_files('playwright') + extra_datas,
    hiddenimports=hiddenimports, hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=["pytest", "tkinter"], noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="LegadoBookSourceGenerator",
    icon=os.path.join(ROOT, "packaging", "app.ico"), console=False,
    debug=False, strip=False, upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="LegadoBookSourceGenerator")
