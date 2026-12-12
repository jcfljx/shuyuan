# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 目录版（便携版）打包配置。

输出目录 dist/LegadoBookSourceGenerator/，不需要单文件解压，启动更稳定，
适合被杀毒软件拦截单文件 EXE 的机器。
"""

import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.dirname(os.path.abspath(SPECPATH))
BACKEND = os.path.join(ROOT, "backend")
PACKAGING = os.path.join(ROOT, "packaging")
FRONTEND = os.path.join(ROOT, "frontend", "dist")
sys.path.insert(0, BACKEND)

hiddenimports = []
for package in ("uvicorn", "anyio", "app", "playwright.sync_api"):
    hiddenimports += collect_submodules(package)

datas = [
    (FRONTEND, "frontend/dist"),
    (os.path.join(PACKAGING, "app.ico"), "."),
    (os.path.join(ROOT, "build", "desktop-ui", "LegadoGeneratorWindow.exe"), "."),
]
datas += collect_data_files("certifi")
datas += collect_data_files('playwright')

a = Analysis(
    [os.path.join(ROOT, "packaging", "launcher.py")],
    pathex=[BACKEND, PACKAGING],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tkinter"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LegadoBookSourceGenerator",
    icon=os.path.join(PACKAGING, "app.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="LegadoBookSourceGenerator",
)
