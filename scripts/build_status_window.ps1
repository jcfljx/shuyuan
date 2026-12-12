$ErrorActionPreference = 'Stop'
$projectRoot = [System.IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$outputDir = Join-Path $projectRoot 'build\desktop-ui'
New-Item -ItemType Directory -Path $outputDir -Force | Out-Null
$outputFile = Join-Path $outputDir 'LegadoGeneratorWindow.exe'
$sourceFile = Join-Path $projectRoot 'packaging\status_window.cs'
if ((Test-Path -LiteralPath $outputFile) -and ((Get-Item -LiteralPath $outputFile).LastWriteTimeUtc -ge (Get-Item -LiteralPath $sourceFile).LastWriteTimeUtc)) { return }
& $compiler /nologo /target:winexe /platform:anycpu /optimize+ `
    /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll `
    "/win32icon:$(Join-Path $projectRoot 'packaging\app.ico')" "/out:$(Join-Path $outputDir 'LegadoGeneratorWindow.exe')" `
    (Join-Path $projectRoot 'packaging\status_window.cs')
if ($LASTEXITCODE -ne 0) { throw '启动窗口编译失败' }
