<#
  Delta Ammo Desk 2.0.0 后端构建脚本（MSI / WiX 5）。

  三步：
    1. PyInstaller 打成免 Python 的 onedir（dist\DeltaAmmoDesk）
    2. 按 dist 目录生成 WiX 组件清单（packaging\appfiles.generated.wxs）
    3. wix build 出 dist\DeltaAmmoDesk-Setup-2.0.0.msi

  用法（仓库根即可）：
    powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_backend.ps1
    ... -SkipMsi          # 只打 exe
    ... -SkipPyInstaller  # 复用已有 dist，只重出 MSI
    ... -Version 2.0.1

  前置：
    dotnet tool install --global wix --version 5.0.2
    （脚本会自动补 WixToolset.UI.wixext / WixToolset.Firewall.wixext 5.0.2）
#>
param(
    [string]$Python = "",
    [string]$Version = "2.0.0",
    [string]$DistDir = "",
    [string]$WixExe = "",
    [switch]$SkipMsi,
    [switch]$SkipPyInstaller,
    [switch]$UpgradeDeps
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot          # packaging\ 的上一级 = 仓库根
$Packaging = $PSScriptRoot
Set-Location $Root

if (-not $DistDir) { $DistDir = Join-Path $Root "dist\DeltaAmmoDesk" }

if (-not $Python) {
    $venv = Join-Path $Root ".venv\Scripts\python.exe"
    if (Test-Path $venv) { $Python = $venv } else { $Python = "python" }
}
Write-Host "[build] python : $Python"
Write-Host "[build] version: $Version"
Write-Host "[build] dist   : $DistDir"

if (-not $SkipPyInstaller) {
    if ($UpgradeDeps) {
        Write-Host "[build] pip install -r requirements.txt"
        & $Python -m pip install --disable-pip-version-check --quiet -r (Join-Path $Root "requirements.txt")
        if ($LASTEXITCODE -ne 0) { throw "依赖安装失败" }
    }

    & $Python -m pip install --disable-pip-version-check --quiet pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 安装失败" }

    if (Test-Path $DistDir) { Remove-Item $DistDir -Recurse -Force }

    Write-Host "[build] PyInstaller ..."
    & $Python -m PyInstaller `
        --noconfirm --clean --onedir --console `
        --name DeltaAmmoDesk `
        --add-data "static;static" `
        --add-data "data/recipes.json;data" `
        --add-data "data/bullets.json;data" `
        --collect-submodules app `
        --collect-all granian `
        --hidden-import win32timezone `
        --hidden-import servicemanager `
        --hidden-import win32serviceutil `
        --hidden-import win32service `
        --hidden-import win32event `
        launcher.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 构建失败" }

    # 种子数据：首次运行要能建库；开发期的 db/config/guard 不能带进安装包
    $dataDir = Join-Path $DistDir "data"
    New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
    foreach ($f in @("recipes.json", "bullets.json")) {
        $src = Join-Path $Root "data\$f"
        if (Test-Path $src) { Copy-Item $src (Join-Path $dataDir $f) -Force }
    }
    Get-ChildItem $dataDir -Force | Where-Object {
        $_.Name -match "\.db($|-wal|-shm)$" -or $_.Name -in @("guard.json", "config.json", "install-state.json")
    } | Remove-Item -Force -Recurse -ErrorAction SilentlyContinue
}

$exe = Join-Path $DistDir "DeltaAmmoDesk.exe"
if (-not (Test-Path $exe)) { throw "没看到 $exe" }
Write-Host "[build] exe OK -> $exe"

if ($SkipMsi) {
    Write-Host "[build] 跳过 MSI（-SkipMsi）"
    return
}

# ---------------- 生成 WiX 组件清单 ----------------
function StableHex([string]$text) {
    $md5 = [System.Security.Cryptography.MD5]::Create()
    $hash = $md5.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($text))
    return ([System.BitConverter]::ToString($hash)).Replace("-", "").ToLower()
}
function StableGuid([string]$text) {
    $md5 = [System.Security.Cryptography.MD5]::Create()
    $b = $md5.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($text))
    $b[6] = ($b[6] -band 0x0F) -bor 0x30
    $b[8] = ($b[8] -band 0x3F) -bor 0x80
    $h = ([System.BitConverter]::ToString($b)).Replace("-", "")
    return "{" + $h.Substring(0,8) + "-" + $h.Substring(8,4) + "-" + $h.Substring(12,4) + "-" + $h.Substring(16,4) + "-" + $h.Substring(20,12) + "}"
}
$script:DirIds = @{}
function DirId([string]$full) {
    if ($script:DirIds.ContainsKey($full)) { return $script:DirIds[$full] }
    $rel = $full.Substring($DistDir.Length).TrimStart("\")
    $id = "d_" + (StableHex $rel).Substring(0, 24)
    $script:DirIds[$full] = $id
    return $id
}
function EmitDirs([string]$full, [int]$indent) {
    $out = New-Object System.Collections.Generic.List[string]
    $pad = " " * $indent
    foreach ($sub in (Get-ChildItem $full -Directory -Force | Sort-Object Name)) {
        $id = DirId $sub.FullName
        $child = EmitDirs $sub.FullName ($indent + 2)
        $name = [System.Security.SecurityElement]::Escape($sub.Name)
        if ($child.Count -eq 0) {
            $out.Add("$pad<Directory Id=`"$id`" Name=`"$name`" />")
        } else {
            $out.Add("$pad<Directory Id=`"$id`" Name=`"$name`">")
            $out.AddRange($child)
            $out.Add("$pad</Directory>")
        }
    }
    return ,$out
}

Write-Host "[build] 生成 components ..."
$lines = New-Object System.Collections.Generic.List[string]
$lines.Add("<?xml version=`"1.0`" encoding=`"utf-8`"?>")
$lines.Add("<Wix xmlns=`"http://wixtoolset.org/schemas/v4/wxs`">")
$lines.Add("  <Fragment>")
$lines.Add("    <DirectoryRef Id=`"INSTALLFOLDER`">")
foreach ($l in (EmitDirs $DistDir 6)) { $lines.Add($l) }
$lines.Add("    </DirectoryRef>")
$lines.Add("    <ComponentGroup Id=`"AppFiles`">")

$files = Get-ChildItem $DistDir -Recurse -File -Force | Sort-Object FullName
foreach ($f in $files) {
    if ($f.FullName -eq $exe) { continue }
    $rel = $f.FullName.Substring($DistDir.Length).TrimStart("\")
    $compId = "c_" + (StableHex $rel).Substring(0, 24)
    $fileId = "f_" + (StableHex ("file:" + $rel)).Substring(0, 24)
    $guid = StableGuid $rel
    $parent = Split-Path -Parent $f.FullName
    $dirId = if ($parent -eq $DistDir) { "INSTALLFOLDER" } else { DirId $parent }
    $source = [System.Security.SecurityElement]::Escape($f.FullName)
    $lines.Add("      <Component Id=`"$compId`" Directory=`"$dirId`" Guid=`"$guid`">")
    $lines.Add("        <File Id=`"$fileId`" Source=`"$source`" />")
    $lines.Add("      </Component>")
}
$lines.Add("    </ComponentGroup>")
$lines.Add("  </Fragment>")
$lines.Add("</Wix>")
$buildDir = Join-Path $Root "build"
New-Item -ItemType Directory -Path $buildDir -Force | Out-Null
$generated = Join-Path $buildDir "appfiles.generated.wxs"
[System.IO.File]::WriteAllLines($generated, $lines, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "[build] components -> $generated ($($files.Count) files)"

# ---------------- 找 WiX ----------------
if (-not $WixExe) {
    $cmd = Get-Command wix -ErrorAction SilentlyContinue
    if ($cmd) { $WixExe = $cmd.Source }
}
if (-not $WixExe) {
    $guess = Join-Path $env:USERPROFILE ".dotnet\tools\wix.exe"
    if (Test-Path $guess) { $WixExe = $guess }
}
if (-not $WixExe) {
    throw "没找到 wix.exe。先执行：dotnet tool install --global wix --version 5.0.2"
}
Write-Host "[build] wix     : $WixExe"
$extRoot = Join-Path $env:USERPROFILE ".wix\extensions"
foreach ($ext in @("WixToolset.UI.wixext", "WixToolset.Firewall.wixext")) {
    if (Test-Path (Join-Path $extRoot "$ext\5.0.2")) { continue }
    Write-Host "[build] 安装 WiX 扩展 $ext"
    & $WixExe extension add -g "$ext/5.0.2" 2>$null | Out-Null
}

$out = Join-Path $Root "dist\DeltaAmmoDesk-Setup-$Version.msi"
if (Test-Path $out) { Remove-Item $out -Force }
Write-Host "[build] wix build -> $out"
& $WixExe build `
    (Join-Path $Packaging "product.wxs") $generated `
    -d "SourceDir=$DistDir" -d "PackagingDir=$Packaging" -d "Version=$Version" `
    -culture zh-CN -loc (Join-Path $Packaging "firewall-zh.wxl") `
    -ext WixToolset.UI.wixext -ext WixToolset.Firewall.wixext `
    -o $out
if ($LASTEXITCODE -ne 0) { throw "wix build 失败" }
Write-Host "[build] MSI OK -> $out"
