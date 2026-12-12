# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：生成单文件 Windows EXE。

构建（在项目根目录执行）：
    python -m PyInstaller --noconfirm --clean packaging/legado_generator.spec
输出：
    dist/LegadoBookSourceGenerator.exe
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
    a.binaries,
    a.datas,
    [],
    name="LegadoBookSourceGenerator",
    icon=os.path.join(PACKAGING, "app.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
