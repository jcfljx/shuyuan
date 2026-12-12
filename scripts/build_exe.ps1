param([switch]$SingleFile)

# 默认生成便携目录版；-SingleFile 另外生成单文件版。
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$projectRoot = [System.IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
Set-Location -LiteralPath $projectRoot
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$python = Join-Path $projectRoot "backend\.venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) { $python = "python" }
if (-not (Test-Path -LiteralPath "frontend\dist\index.html")) {
    throw "请先在 frontend 目录执行 npm ci、npm run typecheck 和 npm run build。"
}

Write-Host "[1/3] 检查 PyInstaller 并编译桌面窗口..."
& $python -m PyInstaller --version
if ($LASTEXITCODE -ne 0) { throw "请先执行：$python -m pip install pyinstaller==6.11.1" }
& $python "scripts\create_app_icon.py"
if ($LASTEXITCODE -ne 0) { throw "程序图标生成失败" }
& (Join-Path $projectRoot "scripts\build_status_window.ps1")
if ($LASTEXITCODE -ne 0) { throw "桌面窗口编译失败" }

Write-Host "[2/3] 打包..."
if ($SingleFile) {
    & $python -m PyInstaller --noconfirm --clean --distpath "dist\single-file" `
        --workpath "build\pyinstaller-single" "packaging\legado_generator.spec"
    if ($LASTEXITCODE -ne 0) { throw "单文件版打包失败" }
    Write-Host "完成：dist\single-file\LegadoBookSourceGenerator.exe"
    exit 0
}

# PyInstaller 会清理自己的输出；限定在项目内的独立暂存目录，避开 dist/data。
$staging = [System.IO.Path]::GetFullPath((Join-Path $projectRoot "build\portable"))
if (-not $staging.StartsWith($projectRoot + [System.IO.Path]::DirectorySeparatorChar)) {
    throw "打包暂存路径超出项目目录"
}
& $python -m PyInstaller --noconfirm --clean --distpath $staging `
    --workpath "build\pyinstaller-folder" "packaging\legado_generator_folder.spec"
if ($LASTEXITCODE -ne 0) { throw "便携版打包失败" }

Write-Host "[3/3] 更新 dist 程序文件并生成便携压缩包..."
$release = Join-Path $staging "LegadoBookSourceGenerator"
$dist = Join-Path $projectRoot "dist"
New-Item -ItemType Directory -Path $dist -Force | Out-Null
# 仅更新程序与说明文件，不移动或打包用户的 data 和日志。
Copy-Item -LiteralPath (Join-Path $release "LegadoBookSourceGenerator.exe") -Destination $dist -Force
Copy-Item -LiteralPath (Join-Path $release "_internal") -Destination $dist -Recurse -Force
Copy-Item -LiteralPath "packaging\启动.bat", "packaging\使用说明.txt" -Destination $dist -Force
$archiveFiles = @(
    (Join-Path $dist "LegadoBookSourceGenerator.exe"),
    (Join-Path $dist "_internal"),
    (Join-Path $dist "启动.bat"),
    (Join-Path $dist "使用说明.txt")
)
Compress-Archive -LiteralPath $archiveFiles -DestinationPath (Join-Path $dist "智能书源生成器-便携版.zip") -Force
Write-Host "完成：dist\启动.bat；dist\智能书源生成器-便携版.zip（不含用户数据）"
