# 构建前端（Windows）
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$buildTemp = Join-Path (Get-Location).Path ".tmp\frontend-build"
New-Item -ItemType Directory -Path $buildTemp -Force | Out-Null
$env:TEMP = $buildTemp
$env:TMP = $buildTemp
if (-not (Test-Path "frontend\node_modules")) {
    Push-Location frontend
    npm.cmd ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "前端依赖安装失败" }
    Pop-Location
}
Push-Location frontend
try {
    npm.cmd run typecheck
    if ($LASTEXITCODE -ne 0) { throw "前端类型检查失败" }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw "前端构建失败" }
} finally {
    Pop-Location
}
