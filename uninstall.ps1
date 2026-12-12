#Requires -Version 5.1
<#  Delta Ammo Desk —— 卸载 / 还原脚本
    做：删开机自启 → 还原电源计划与注册表 → 可选删 .venv / data
    用法：uninstall.bat，或 powershell -NoProfile -ExecutionPolicy Bypass -File .\uninstall.ps1 -RemoveVenv #>
param([switch]$RemoveVenv, [switch]$RemoveData)
$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
$Root = $PSScriptRoot
$StatePath = Join-Path $Root 'data\install-state.json'
function Say($m, $c = 'Gray') { Write-Host $m -ForegroundColor $c }
function Ok($m) { Say ('  [OK]  ' + $m) 'Green' }
function Warn($m) { Say ('  [!!]  ' + $m) 'Yellow' }
function Info($m) { Say ('  [..]  ' + $m) 'DarkGray' }

Say ''
Say '  Delta Ammo Desk 卸载 / 还原' 'Cyan'

$state = $null
if (Test-Path $StatePath) {
  try { $state = Get-Content $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json }
  catch { Warn 'install-state.json 读不出来，只能做通用清理' }
} else { Warn '没找到 install-state.json，只能做通用清理（自启项仍会删）' }

# 1. 开机自启
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$name = 'DeltaAmmoDesk'
try {
  $v = (Get-ItemProperty -Path $key -Name $name -ErrorAction SilentlyContinue).$name
  if ($v) { Remove-ItemProperty -Path $key -Name $name -Force; Ok '已删除开机自启' }
  else { Info '开机自启本来就没有' }
} catch { Warn ('删自启失败：' + $_.Exception.Message) }

# 2. 还原电源计划
if ($state -and $state.powerBefore) {
  try {
    & powercfg /setactive $state.powerBefore | Out-Null
    if ($LASTEXITCODE -eq 0) { Ok ('电源计划已还原：' + $state.powerBefore) }
    else { Warn '电源计划还原失败（原方案可能已被删除）' }
  } catch { Warn ('电源计划还原出错：' + $_.Exception.Message) }
} else { Info '没有记录原电源方案，跳过' }

# 3. 还原注册表项
function Restore-Reg($path, $name, $old) {
  if ($null -eq $old) {
    Remove-ItemProperty -Path $path -Name $name -ErrorAction SilentlyContinue | Out-Null
  } else {
    if (-not (Test-Path $path)) { New-Item -Path $path -Force | Out-Null }
    New-ItemProperty -Path $path -Name $name -Value $old -PropertyType DWord -Force | Out-Null
  }
}
if ($state -and $state.regBefore) {
  $map = @{
    'GameConfigStore/GameDVR_Enabled' = 'HKCU:\System\GameConfigStore|GameDVR_Enabled'
    'GameDVR/AppCaptureEnabled' = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\GameDVR|AppCaptureEnabled'
    'ContentDeliveryManager/SubscribedContent-338389Enabled' = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager|SubscribedContent-338389Enabled'
  }
  foreach ($k in $state.regBefore.PSObject.Properties.Name) {
    if (-not $map.ContainsKey($k)) { continue }
    $parts = $map[$k].Split('|')
    try { Restore-Reg $parts[0] $parts[1] $state.regBefore.$k; Ok ('已还原 ' + $k) }
    catch { Warn ('还原 ' + $k + ' 失败：' + $_.Exception.Message) }
  }
} else { Info '没有注册表备份，跳过' }

# 3.5 状态文件同步：卸载后要让 install-state.json 反映现状
if ($state -and (Test-Path $StatePath) -and -not $RemoveData) {
  try {
    $state | Add-Member -NotePropertyName uninstalledAt -NotePropertyValue (Get-Date -Format 'yyyy-MM-ddTHH:mm:ss') -Force
    $state | Add-Member -NotePropertyName autostart -NotePropertyValue 'off' -Force
    $state | Add-Member -NotePropertyName optimize -NotePropertyValue $false -Force
    $state | Add-Member -NotePropertyName applied -NotePropertyValue @() -Force
    ($state | ConvertTo-Json -Depth 6) | Set-Content $StatePath -Encoding UTF8
    Ok '安装状态已更新：标记为已卸载'
  } catch { Warn ('状态文件写不回去：' + $_.Exception.Message) }
}

# 4. 可选删除文件
if ($RemoveVenv) {
  $venv = Join-Path $Root '.venv'
  if (Test-Path $venv) { Remove-Item $venv -Recurse -Force; Ok '.venv 已删除' }
} else { Info '.venv 保留（加 -RemoveVenv 可删）' }
if ($RemoveData) {
  $data = Join-Path $Root 'data'
  if (Test-Path $data) {
    $ans = Read-Host '  这会删掉行情库、配置和账号，确定吗？输入 yes 继续'
    if ($ans -eq 'yes') { Remove-Item $data -Recurse -Force; Ok 'data 已删除' } else { Info '已取消' }
  }
} else { Info 'data 目录保留（加 -RemoveData 可删）' }

Say ''
Say '卸载完成。' 'Green'
Say ''