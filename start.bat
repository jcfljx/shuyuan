@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================
echo   智能书源生成器 / Legado Book Source Generator
echo ============================================
echo.

rem ------------------------------------------------------------------
rem 1) 找一个真正可用的 Python。
rem    注意：本机 py 启动器可能指向不存在的 E:\python.exe，
rem    所以不能用 where py 判断，必须实际执行测试。
rem ------------------------------------------------------------------
set "PYTHON="
if defined LEGADO_PYTHON (
  call :check_python "%LEGADO_PYTHON%"
)
call :check_python "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
call :check_python "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
call :check_python "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
call :check_python "C:\Python312\python.exe"
call :check_python "C:\Python311\python.exe"
call :check_python "C:\Python310\python.exe"
call :check_python "%ProgramFiles%\Python312\python.exe"
call :check_python "%ProgramFiles%\Python311\python.exe"
call :check_python "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
rem PATH 上的 python 只在实际可用时才采用
python -c "import sys; print(sys.version)" >nul 2>nul
if not errorlevel 1 if not defined PYTHON set "PYTHON=python"

if not defined PYTHON (
  echo [错误] 未找到可用的 Python 3.10+。
  echo.
  echo 本机 py 启动器似乎指向了不存在的 E:\python.exe。
  echo 请安装 Python 3.12: https://www.python.org/downloads/
  echo 安装时勾选 "Add Python to PATH"，然后重新运行本脚本。
  echo 也可以设置环境变量 LEGADO_PYTHON 指向 python.exe 的完整路径。
  pause
  exit /b 1
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo [环境] Python: %PYTHON%
%PYTHON% --version
echo.

rem ------------------------------------------------------------------
rem 2) 创建虚拟环境；失败则退回 --without-pip，再失败则用 --target 安装
rem ------------------------------------------------------------------
set "VENV=%~dp0backend\.venv"
set "DEPS=%~dp0backend\.deps"
set "NEED_VENV=1"

if exist "%VENV%\Scripts\python.exe" set "NEED_VENV=0"
if "%NEED_VENV%"=="1" (
  echo [1/4] 创建 Python 虚拟环境...
  %PYTHON% -m venv "%VENV%"
  if errorlevel 1 (
    echo       常规创建失败，尝试 --without-pip...
    rmdir /s /q "%VENV%" >nul 2>nul
    %PYTHON% -m venv --without-pip "%VENV%"
  )
)

if exist "%VENV%\Scripts\python.exe" (
  call "%VENV%\Scripts\activate.bat"
  set "PYTHON=%VENV%\Scripts\python.exe"
  set "PIP_CMD=%VENV%\Scripts\python.exe -m pip"
  set "SITE=%VENV%\Lib\site-packages"
) else (
  echo       无法创建虚拟环境，改用项目内依赖目录 backend\.deps...
  set "PIP_CMD=%PYTHON% -m pip"
  set "PYTHONPATH=%DEPS%;%PYTHONPATH%"
  set "SITE=%DEPS%"
)

echo [2/4] 检查后端依赖...
"%PYTHON%" -c "import fastapi, uvicorn, httpx, bs4, lxml, pydantic, multipart" >nul 2>nul
if not errorlevel 1 (
  echo       依赖已就绪，跳过下载安装。
  goto deps_ready
)

%PIP_CMD% --version >nul 2>nul
if errorlevel 1 (
  echo       当前解释器没有 pip，尝试 ensurepip...
  %PYTHON% -m ensurepip --upgrade >nul 2>nul
)

%PIP_CMD% install -r "%~dp0backend\requirements.txt"
if errorlevel 1 (
  echo       默认源安装失败，改用清华镜像重试...
  %PIP_CMD% install -r "%~dp0backend\requirements.txt" -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn
)

if errorlevel 1 (
  echo       在线安装失败，尝试项目自带离线安装脚本（华为云镜像）...
  "%PYTHON%" "%~dp0scripts\offline_install.py" --target "%SITE%"
)

if errorlevel 1 (
  echo [错误] 依赖安装失败。请检查网络后手动执行：
  echo        %PIP_CMD% install -r backend\requirements.txt
  echo   或设置环境变量 LEGADO_PYTHON 后重试。
  pause
  exit /b 1
)

:deps_ready

rem ------------------------------------------------------------------
rem 3) 前端构建（仓库已带 dist 时可跳过）
rem ------------------------------------------------------------------
if not exist "%~dp0frontend\dist\index.html" (
  echo [3/4] 构建前端界面...
  where npm >nul 2>nul
  if errorlevel 1 (
    echo [错误] 未找到 Node.js/npm。请安装 Node.js 18+ 后重试。
    echo        https://nodejs.org/
    pause
    exit /b 1
  )
  pushd "%~dp0frontend"
  if not exist "node_modules" call npm install
  call npm run build
  if errorlevel 1 (
    popd
    echo [错误] 前端构建失败。
    pause
    exit /b 1
  )
  popd
) else (
  echo [3/4] 已存在前端构建产物，跳过构建。
)

rem ------------------------------------------------------------------
rem 4) 启动
rem ------------------------------------------------------------------
echo [4/4] 启动服务: http://127.0.0.1:8000
echo.
echo   按 Ctrl+C 停止服务。
echo.

start "" "http://127.0.0.1:8000"
cd /d "%~dp0backend"
"%PYTHON%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
cd /d "%~dp0"

pause
exit /b 0

:check_python
if defined PYTHON exit /b 0
if not exist "%~1" exit /b 0
"%~1" -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>nul
if not errorlevel 1 set "PYTHON=%~1"
exit /b 0
