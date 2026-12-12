# 开发环境辅助脚本（PowerShell）
# 一键启动本地测试小说站 + 后端 + 浏览器。

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

$python = $env:LEGADO_PYTHON
if (-not $python) {
    $candidates = @(
        "C:\Users\$env:USERNAME\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe",
        ".\backend\.venv\Scripts\python.exe",
        "python"
    )
    foreach ($candidate in $candidates) {
        if ($candidate -eq "python" -or (Test-Path $candidate)) { $python = $candidate; break }
    }
}

if ((Test-Path ".\pylibs") -and -not $env:PYTHONPATH) {
    $env:PYTHONPATH = (Resolve-Path ".\pylibs")
}

Write-Host "启动本地测试小说站 (18080)..."
Start-Process -FilePath $python -ArgumentList "fixtures/server.py", "--port", "18080" -WorkingDirectory (Get-Location) -WindowStyle Hidden
Start-Sleep -Seconds 1

Write-Host "启动后端 (8000)，测试模式已开启..."
$env:LEGADO_TEST_MODE = "1"
$env:LEGADO_TEST_HOSTS = "127.0.0.1:18080,localhost:18080"
Start-Process -FilePath $python -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" -WorkingDirectory (Join-Path (Get-Location) "backend")
Start-Sleep -Seconds 2

Start-Process "http://127.0.0.1:8000"
Write-Host "已启动。关闭窗口不会停止后台进程；可使用 Get-Process python | Stop-Process 结束。"
