@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

rem 便携模式：数据放在本文件夹，避免用户目录权限/杀毒软件问题
set "LEGADO_DATA_DIR=%~dp0data"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

rem 去掉“来自 Internet”的阻止标记，降低 SmartScreen/杀毒误拦概率
powershell -NoProfile -ExecutionPolicy Bypass -Command "Unblock-File -LiteralPath '%~dp0LegadoBookSourceGenerator.exe'" >nul 2>nul

start "" "%~dp0LegadoBookSourceGenerator.exe"
