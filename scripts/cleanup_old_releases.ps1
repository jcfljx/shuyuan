param(
    [Parameter(Mandatory=$true)][string]$KeepVersion,
    [switch]$Apply
)
# 只清理本工具的发布/编译副本；源码、书源 JSON、配置和数据备份不在清理范围内。
$ErrorActionPreference = 'Stop'
$root = [System.IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
$latest = Join-Path $root "dist\installer\智能书源生成器-安装包-$KeepVersion.exe"
if ($KeepVersion -notmatch '^\d+\.\d+\.\d+$') { throw '必须指定保留的正式版本号。' }
if ($Apply -and -not (Test-Path -LiteralPath $latest)) { throw '新版安装包不存在，拒绝清理旧版本。' }
$downloads = @((Join-Path $env:USERPROFILE 'Downloads'))
try {
    $folders = Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders'
    if ($folders.'{374DE290-123F-4565-9164-39C4925E467B}') {
        $downloads += [Environment]::ExpandEnvironmentVariables($folders.'{374DE290-123F-4565-9164-39C4925E467B}')
    }
} catch { }
$downloads = @($downloads | ForEach-Object { [System.IO.Path]::GetFullPath($_) } | Select-Object -Unique)
$allowedRoots = @($root) + $downloads
$targets = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)

function AssertOwnedPath([string]$Path) {
    $full = [System.IO.Path]::GetFullPath((Resolve-Path -LiteralPath $Path).ProviderPath)
    $owner = $allowedRoots | Where-Object { $full.StartsWith($_.TrimEnd('\') + '\', [System.StringComparison]::OrdinalIgnoreCase) } | Select-Object -First 1
    if (-not $owner) { throw "清理路径超出项目或已确认的下载目录：$full" }
    $cursor = Get-Item -LiteralPath $full -Force
    while ($cursor.FullName -ne $owner) {
        if ($cursor.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "拒绝清理重解析路径：$($cursor.FullName)" }
        $cursor = Get-Item -LiteralPath ([System.IO.Path]::GetDirectoryName($cursor.FullName)) -Force
    }
    return $full
}

function AddTarget([string]$Path) {
    if (Test-Path -LiteralPath $Path) { [void]$targets.Add((AssertOwnedPath $Path)) }
}

$oldHashes = [System.Collections.Generic.HashSet[string]]::new()
$installerDir = Join-Path $root 'dist\installer'
foreach ($file in Get-ChildItem -LiteralPath $installerDir -File -ErrorAction SilentlyContinue) {
    if ($file.Name -match '^智能书源生成器-安装包-(\d+\.\d+\.\d+)\.exe(?:\.sha256\.txt)?$' -and $Matches[1] -ne $KeepVersion) {
        if ($file.Extension -eq '.exe') { [void]$oldHashes.Add((Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash) }
        AddTarget $file.FullName
    }
}
foreach ($name in @('_internal','LegadoBookSourceGenerator.exe','智能书源生成器-便携版.zip','启动.bat','启动日志.txt','使用说明.txt')) {
    AddTarget (Join-Path $root "dist\$name")
}
foreach ($name in @('portable','pyinstaller-folder','pyinstaller-single','pyinstaller-desktop','installer-program','installer-payload','desktop-ui','setup-bootstrap','packaging-data')) {
    AddTarget (Join-Path $root "build\$name")
}
foreach ($name in @('.exe-test-data-installer','.exe-test-data-maintenance','.test-data')) { AddTarget (Join-Path $root $name) }

$downloadMatches = @()
foreach ($folder in $downloads) {
    if (-not (Test-Path -LiteralPath $folder)) { continue }
    foreach ($file in Get-ChildItem -LiteralPath $folder -File -Recurse -Depth 2 -ErrorAction SilentlyContinue) {
        $owned = $false
        if ($file.Name -match '^智能书源生成器-安装包-(\d+\.\d+\.\d+)\.exe(?:\.sha256\.txt)?$') {
            $owned = $Matches[1] -ne $KeepVersion
        } elseif ($file.Name -eq '智能书源生成器-便携版.zip') { $owned = $true }
        elseif ($file.Extension -eq '.exe' -and $oldHashes.Count) {
            try { $owned = $oldHashes.Contains((Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash) } catch { }
        }
        if ($owned) { AddTarget $file.FullName; $downloadMatches += $file.FullName }
    }
}

# 覆盖安装可能残留旧的前端哈希文件，按新构建清单逐文件删除。
$installedFrontend = Join-Path $root 'dist\installer\智能书源生成器\_internal\frontend\dist'
$sourceFrontend = Join-Path $root 'frontend\dist'
if ((Test-Path -LiteralPath $installedFrontend) -and (Test-Path -LiteralPath $sourceFrontend)) {
    foreach ($file in Get-ChildItem -LiteralPath $installedFrontend -File -Recurse) {
        $relative = [System.IO.Path]::GetRelativePath($installedFrontend, $file.FullName)
        if (-not (Test-Path -LiteralPath (Join-Path $sourceFrontend $relative))) { AddTarget $file.FullName }
    }
}

if ($Apply) {
    $staged = Join-Path $root 'build\installer-program\LegadoBookSourceGenerator\LegadoBookSourceGenerator.exe'
    $installed = Join-Path $root 'dist\installer\智能书源生成器\LegadoBookSourceGenerator.exe'
    if (-not (Test-Path -LiteralPath $staged) -or -not (Test-Path -LiteralPath $installed)) { throw '尚未核对新版安装程序，拒绝删除发布副本。' }
    if ((Get-FileHash -LiteralPath $staged).Hash -ne (Get-FileHash -LiteralPath $installed).Hash) { throw '原安装目录尚未更新为新构建，拒绝清理。' }
}
$manifest = @($targets | Sort-Object | ForEach-Object { [pscustomobject]@{Path=$_; Directory=(Get-Item -LiteralPath $_ -Force).PSIsContainer} })
$manifestPath = Join-Path $root 'data\cleanup-old-releases.json'
if ($Apply) {
    $manifest | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $manifestPath -Encoding utf8
    foreach ($entry in $manifest) {
        $verified = AssertOwnedPath $entry.Path
        Write-Output "删除已核对的旧副本：$verified"
        if ($entry.Directory) { Remove-Item -LiteralPath $verified -Recurse -Force }
        else { Remove-Item -LiteralPath $verified -Force }
    }
} else { $manifest | ConvertTo-Json -Depth 3 }
Write-Output "旧副本数量：$($manifest.Count)；下载目录匹配数：$($downloadMatches.Count)；保留版本：$KeepVersion；书源及设置不在清理清单内。"
