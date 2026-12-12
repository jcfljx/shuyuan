param(
    [string]$InnoSetupDir = "",
    [switch]$SkipFrontend,
    [switch]$SmokeTest
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$projectRoot = [System.IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
Set-Location -LiteralPath $projectRoot
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$python = Join-Path $projectRoot "backend\.venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) { throw "请先安装 backend 依赖并创建 .venv。" }
$compilerCandidates = @()
if ($InnoSetupDir) { $compilerCandidates += (Join-Path $InnoSetupDir "ISCC.exe") }
if ($env:INNO_SETUP_DIR) { $compilerCandidates += (Join-Path $env:INNO_SETUP_DIR "ISCC.exe") }
$compilerCandidates += (Join-Path $projectRoot "Inno Setup 7\ISCC.exe")
$compilerCandidates += "${env:ProgramFiles}\Inno Setup 7\ISCC.exe"
$compilerCandidates += "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
$compiler = $compilerCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $compiler) { throw "未找到 Inno Setup；可用 -InnoSetupDir 指定安装目录。" }

Write-Host "[1/4] 检查桌面打包依赖..."
& $python -c "import pystray, PIL, PyInstaller, playwright.sync_api"
if ($LASTEXITCODE -ne 0) { throw "请先执行：$python -m pip install -r packaging/requirements-desktop.txt pyinstaller==6.11.1" }
if (-not $SkipFrontend) { & (Join-Path $projectRoot "scripts\build_frontend.ps1") }
if (-not (Test-Path -LiteralPath "frontend\dist\index.html")) { throw "前端尚未构建。" }
& $python "scripts\create_app_icon.py"
if ($LASTEXITCODE -ne 0) { throw "程序图标生成失败" }
& (Join-Path $projectRoot 'scripts\build_status_window.ps1')

Write-Host "[2/4] 构建无控制台的安装版程序..."
# PyInstaller 只在此独立暂存目录清理输出，绝不使用用户 data。
$staging = [System.IO.Path]::GetFullPath((Join-Path $projectRoot "build\installer-program"))
if (-not $staging.StartsWith($projectRoot + [System.IO.Path]::DirectorySeparatorChar)) { throw "暂存目录超出项目范围" }
$previousDataDir = $env:LEGADO_DATA_DIR
try {
    $env:LEGADO_DATA_DIR = Join-Path $projectRoot "build\packaging-data"
    & $python -m PyInstaller --noconfirm --clean --distpath $staging `
        --workpath "build\pyinstaller-desktop" "packaging\legado_generator_desktop.spec"
    if ($LASTEXITCODE -ne 0) { throw "安装版程序构建失败" }
} finally { $env:LEGADO_DATA_DIR = $previousDataDir }

Write-Host "[3/4] 编译安装包..."
$version = (& $python -c "import sys;sys.path.insert(0,'backend');from app import __version__;print(__version__)").Trim()
$payloadOutput = Join-Path $projectRoot "build\installer-payload"
New-Item -ItemType Directory -Path $payloadOutput -Force | Out-Null
& $compiler "/DAppVersion=$version" "--output-dir=$payloadOutput" "--output-filename=setup-payload" "packaging\installer.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup 编译失败" }
& (Join-Path $projectRoot 'scripts\wrap_installer.ps1') `
    -Payload (Join-Path $payloadOutput 'setup-payload.exe') `
    -Output (Join-Path $projectRoot "dist\installer\智能书源生成器-安装包-$version.exe") -Version $version
Write-Host "[4/4] 完成：dist\installer\智能书源生成器-安装包-$version.exe"
if ($SmokeTest) {
    & $python "scripts\smoke_installer.py"
    if ($LASTEXITCODE -ne 0) { throw "安装包隔离检查失败" }
}
