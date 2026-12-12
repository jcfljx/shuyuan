# 运行后端测试（前端构建产物存在时会一并检查）
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

$python = $env:LEGADO_PYTHON
if (-not $python) {
    if (Test-Path ".\pylibs") {
        $python = "C:\Users\$env:USERNAME\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
    } else {
        $python = ".\backend\.venv\Scripts\python.exe"
    }
}
if ((Test-Path ".\pylibs") -and -not $env:PYTHONPATH) {
    $env:PYTHONPATH = (Resolve-Path ".\pylibs")
}
$env:PYTHONIOENCODING = "utf-8"

Push-Location backend
try {
    & $python -m pytest
} finally {
    Pop-Location
}
