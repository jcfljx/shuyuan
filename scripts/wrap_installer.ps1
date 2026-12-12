param(
    [Parameter(Mandatory=$true)][string]$Payload,
    [Parameter(Mandatory=$true)][string]$Output,
    [Parameter(Mandatory=$true)][string]$Version
)
$ErrorActionPreference = 'Stop'
$projectRoot = [System.IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw '未找到 Windows .NET Framework C# 编译器。' }
$payloadPath = [System.IO.Path]::GetFullPath($Payload)
$outputPath = [System.IO.Path]::GetFullPath($Output)
$buildDir = Join-Path $projectRoot 'build\setup-bootstrap'
New-Item -ItemType Directory -Path $buildDir -Force | Out-Null
New-Item -ItemType Directory -Path ([System.IO.Path]::GetDirectoryName($outputPath)) -Force | Out-Null
$digest = (Get-FileHash -LiteralPath $payloadPath -Algorithm SHA256).Hash.ToLower()
if ($Version -notmatch '^\d+\.\d+\.\d+(\.\d+)?$') { throw '版本号格式错误' }
$metadata = @"
using System.Reflection;
[assembly: AssemblyTitle("智能书源生成器安装")]
[assembly: AssemblyProduct("智能书源生成器")]
[assembly: AssemblyVersion("$Version")]
internal static partial class SetupBootstrap { private const string ExpectedSha256 = "$digest"; }
"@
$metadataFile = Join-Path $buildDir 'metadata.cs'
[System.IO.File]::WriteAllText($metadataFile, $metadata, [System.Text.UTF8Encoding]::new($false))
& $compiler /nologo /target:winexe /platform:anycpu /optimize+ /reference:System.Windows.Forms.dll `
    "/win32icon:$(Join-Path $projectRoot 'packaging\app.ico')" "/out:$outputPath" `
    "/resource:$payloadPath,InstallerPayload" (Join-Path $projectRoot 'packaging\setup_bootstrap.cs') $metadataFile
if ($LASTEXITCODE -ne 0) { throw '安装启动层编译失败' }
$hash = (Get-FileHash -LiteralPath $outputPath -Algorithm SHA256).Hash.ToLower()
[System.IO.File]::WriteAllText("$outputPath.sha256.txt", "$hash  $([System.IO.Path]::GetFileName($outputPath))`r`n", [System.Text.UTF8Encoding]::new($false))
