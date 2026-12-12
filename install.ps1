#Requires -Version 5.1
<#
  Delta Ammo Desk / 倒子弹助手 —— 一键安装脚本
  做的事：建虚拟环境 → 装依赖 → 生成默认配置 → 写开机自启 → 可选 Windows 优化 → 启动并打开网页

  用法：双击 install.bat，或在 PowerShell 里执行
        powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1

  参数：
    -Port 8765        网页端口
    -NoOptimize       不改进系统设置（电源计划 / 后台录制 / 提示推送）
    -NoAutostart      不设开机自启
    -NoLaunch         装完不启动
    -Mirror           依赖走清华源
    -AutoPython       没装 Python 时用 winget 自动装
    -Root <目录>      指定项目根目录（默认脚本所在目录）
#>
param(
  [int]$Port = 8765,
  [string]$Root = "",
  [switch]$NoOptimize,
  [switch]$NoAutostart,
  [switch]$NoLaunch,
  [switch]$Mirror,
  [switch]$AutoPython
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

$Script:Root = if ($Root -and $Root.Trim()) { (Resolve-Path $Root).Path.TrimEnd('\') } else { $PSScriptRoot }
$Script:StatePath = Join-Path $Script:Root 'data\install-state.json'
$Script:T0 = Get-Date

function Say($msg, $color = 'Gray') { Write-Host $msg -ForegroundColor $color }
function Head($t) { Say ''; Say ('== ' + $t + ' ==') 'Cyan' }
function Ok($t)   { Say ('  [OK]  ' + $t) 'Green' }
function Warn($t) { Say ('  [!!]  ' + $t) 'Yellow' }
function Info($t) { Say ('  [..]  ' + $t) 'DarkGray' }
function Fail($t) { Say ('  [XX]  ' + $t) 'Red'; exit 1 }
function Step($i, $n, $t) { Say ''; Say ("[$i/$n] $t") 'White' }

Say ''
Say '  ==========================================' 'DarkCyan'
Say '    Delta Ammo Desk  倒子弹助手 · 一键安装'     'White'
Say '  ==========================================' 'DarkCyan'
Say ('    目录: ' + $Script:Root) 'DarkGray'
Say ''

# ---------- 0. 目录检查 ----------
if (-not (Test-Path (Join-Path $Script:Root 'app\main.py'))) {
  Fail '当前目录里没有 app\main.py。请把 install.ps1 放在项目根目录（和 app、static 同级）再运行。'
}
if (-not (Test-Path (Join-Path $Script:Root 'tools'))) {
  New-Item -ItemType Directory -Path (Join-Path $Script:Root 'tools') -Force | Out-Null
}

# ---------- 1. 找 Python ----------
Step 1 6 '检查 Python（需要 3.10 以上）'
$Script:PyExe = $null; $Script:PyArgs = @(); $Script:PyVer = $null

function Probe-Python($name, $extra) {
  $cmd = Get-Command $name -ErrorAction SilentlyContinue
  if (-not $cmd) { return $null }
  try {
    $out = & $name @extra -c "import sys;print('%d.%d.%d' % sys.version_info[:3])" 2>$null
    if ($LASTEXITCODE -eq 0 -and $out) {
      $ver = ($out | Select-Object -Last 1).ToString().Trim()
      return @{ Name = $name; Args = $extra; Ver = $ver }
    }
  } catch {}
  return $null
}

foreach ($c in @(@('py', @('-3')), @('python', @()), @('python3', @()))) {
  $r = Probe-Python $c[0] $c[1]
  if ($r) {
    if ([version]$r.Ver -ge [version]'3.10') {
      $Script:PyExe = $r.Name; $Script:PyArgs = $r.Args; $Script:PyVer = $r.Ver; break
    }
    Warn ('发现 ' + $r.Name + ' ' + $r.Ver + '，版本太旧（要 3.10+），继续找')
  }
}

if (-not $Script:PyExe) {
  if ($AutoPython) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
      Fail '没找到 Python，也没有 winget。请手动安装 Python 3.12/3.13 后重跑。'
    }
    Info '用 winget 安装 Python 3.13（可能要几分钟）…'
    & winget install --id Python.Python.3.13 -e --accept-source-agreements --accept-package-agreements --silent
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
    foreach ($c in @(@('py', @('-3')), @('python', @()))) {
      $r = Probe-Python $c[0] $c[1]
      if ($r -and [version]$r.Ver -ge [version]'3.10') {
        $Script:PyExe = $r.Name; $Script:PyArgs = $r.Args; $Script:PyVer = $r.Ver; break
      }
    }
  }
  if (-not $Script:PyExe) {
    Warn '没有找到 Python 3.10+。'
    Say '        装法一（推荐）：终端执行  winget install Python.Python.3.13  然后重跑' 'Yellow'
    Say '        装法二：python.org 下载 3.12/3.13，安装时勾选 Add python.exe to PATH' 'Yellow'
    Say '        装法三：重跑本脚本时加参数 -AutoPython，让脚本自己装' 'Yellow'
    Fail '缺少 Python，安装中止。'
  }
}
Ok ($Script:PyExe + ' ' + $Script:PyVer)

# ---------- 2. 虚拟环境 ----------
Step 2 6 '准备虚拟环境 .venv（不动系统 Python）'
$Script:Venv = Join-Path $Script:Root '.venv'
$Script:Vpy  = Join-Path $Script:Venv 'Scripts\python.exe'
if (Test-Path $Script:Vpy) {
  Ok '已有 .venv，直接复用'
} else {
  Info '创建 .venv …'
  & $Script:PyExe @($Script:PyArgs) -m venv $Script:Venv
  if (-not (Test-Path $Script:Vpy)) { Fail '虚拟环境创建失败（.venv\Scripts\python.exe 不存在）' }
  Ok '.venv 已创建'
}

# ---------- 3. 依赖 ----------
Step 3 6 '安装依赖（首次约 1-3 分钟，看网速）'
$pipBase = @('-m', 'pip', 'install', '--disable-pip-version-check')
if ($Mirror) { $pipBase += @('-i', 'https://pypi.tuna.tsinghua.edu.cn/simple') }
Info '升级 pip …'
& $Script:Vpy @pipBase '--upgrade' 'pip' '--quiet'
Info '安装 requirements.txt …'
& $Script:Vpy @pipBase '-r' (Join-Path $Script:Root 'requirements.txt')
if ($LASTEXITCODE -ne 0) {
  Fail '依赖安装失败。常见原因：没联网、公司代理拦截、Python 是精简版。可加 -Mirror 换清华源重试。'
}
Ok '依赖装好'
Info '尝试安装可选加速引擎 granian（失败不影响使用）…'
try {
  & $Script:Vpy @pipBase 'granian>=2.0' '--quiet'
  if ($LASTEXITCODE -eq 0) { Ok 'granian 已装（多线程引擎）' } else { Warn 'granian 没装上，回退 uvicorn（功能一样）' }
} catch { Warn 'granian 没装上，回退 uvicorn（功能一样）' }

# ---------- 4. 生成默认配置 ----------
Step 4 6 '生成默认配置与数据目录'
Push-Location $Script:Root
try {
  & $Script:Vpy -c "from app import config; cfg = config.load(); config.save(cfg); config.ensure_files(); print('config ready')"
  if ($LASTEXITCODE -ne 0) { Warn '配置初始化返回非 0，首次启动时也会自动生成' }
  else { Ok '配置就绪（data\config.json + data\config\*.json）' }
  # 把 -Port 写进配置（端口实际读自 server.port）
  $portCode = "from app import config; cfg = config.load(); cfg['server']['port'] = $Port; config.save(cfg); print('port = ' + str(cfg['server']['port']))"
  & $Script:Vpy -c $portCode
  if ($LASTEXITCODE -eq 0) { Ok ('端口已写入配置：' + $Port) } else { Warn '端口没写进配置，将沿用默认 8765' }
} catch { Warn ('配置初始化出错：' + $_.Exception.Message) }
finally { Pop-Location }

# ---------- 5. 开机自启 ----------
Step 5 6 '设置开机自启（后台静默，不弹黑框）'
$Script:Vbs = Join-Path $Script:Root 'tools\run-hidden.vbs'
$Script:AuKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$Script:AuName = 'DeltaAmmoDesk'

function Write-RunVbs {
  $vbs = @()
  $vbs += 'Option Explicit'
  $vbs += 'Dim sh, root'
  $vbs += 'Set sh = CreateObject("WScript.Shell")'
  $vbs += ('root = "' + $Script:Root + '"')
  $vbs += 'sh.CurrentDirectory = root'
  $vbs += 'Dim cmd'
  $vbs += ('cmd = """" & root & "\.venv\Scripts\pythonw.exe"" -m app.main --no-browser"')
  $vbs += 'sh.Run cmd, 0, False'
  Set-Content -Path $Script:Vbs -Value $vbs -Encoding ASCII
}

$AutoState = 'skipped'
if ($NoAutostart) {
  Info '按 -NoAutostart 跳过'
} else {
  try {
    Write-RunVbs
    if (-not (Test-Path $Script:AuKey)) { New-Item -Path $Script:AuKey -Force | Out-Null }
    $old = (Get-ItemProperty -Path $Script:AuKey -Name $Script:AuName -ErrorAction SilentlyContinue).$Script:AuName
    $val = 'wscript.exe "' + $Script:Vbs + '"'
    New-ItemProperty -Path $Script:AuKey -Name $Script:AuName -Value $val -PropertyType String -Force | Out-Null
    Ok '开机自启已写入（注册表 HKCU\...\Run\DeltaAmmoDesk）'
    $AutoState = 'on'
  } catch {
    Warn ('开机自启写入失败：' + $_.Exception.Message)
    $AutoState = 'failed'
    $old = $null
  }
}

# ---------- 6. Windows 优化 ----------
Step 6 6 'Windows 优化（可逆，卸载脚本会还原）'
$State = [ordered]@{
  installedAt = (Get-Date).ToString('s')
  root        = $Script:Root
  port        = $Port
  autostart   = $AutoState
  optimize    = (-not $NoOptimize)
  powerBefore = $null
  regBefore   = @{}
  applied     = @()
}

if ($NoOptimize) {
  Info '按 -NoOptimize 跳过系统优化'
} else {
  # 1) 电源计划 -> 高性能
  try {
    $cur = (& powercfg /getactivescheme) -join ' '
    if ($cur -match '([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})') {
      $State.powerBefore = $Matches[1]
    }
    & powercfg /setactive SCHEME_MIN | Out-Null
    if ($LASTEXITCODE -eq 0) {
      Ok '电源计划 → 高性能'
      $State.applied += 'power:high'
    } else { Warn '电源计划切换失败（可能被组策略锁定）' }
  } catch { Warn ('电源计划切换出错：' + $_.Exception.Message) }

  # 2) 关闭 GameDVR 后台录制（游戏掉帧的主因之一）
  function Set-Reg($path, $name, $value) {
    if (-not (Test-Path $path)) { New-Item -Path $path -Force | Out-Null }
    $old = (Get-ItemProperty -Path $path -Name $name -ErrorAction SilentlyContinue).$name
    New-ItemProperty -Path $path -Name $name -Value $value -PropertyType DWord -Force | Out-Null
    return $old
  }
  try {
    $k1 = 'HKCU:\System\GameConfigStore'
    $k2 = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\GameDVR'
    $State.regBefore['GameConfigStore/GameDVR_Enabled'] = Set-Reg $k1 'GameDVR_Enabled' 0
    $State.regBefore['GameDVR/AppCaptureEnabled'] = Set-Reg $k2 'AppCaptureEnabled' 0
    Ok '已关闭后台录制（GameDVR）'
    $State.applied += 'gamedvr:off'
  } catch { Warn ('关闭 GameDVR 失败：' + $_.Exception.Message) }

  # 3) 关闭「提示与技巧 / 建议」推送
  try {
    $k3 = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager'
    $State.regBefore['ContentDeliveryManager/SubscribedContent-338389Enabled'] = Set-Reg $k3 'SubscribedContent-338389Enabled' 0
    Ok '已关闭系统提示推送'
    $State.applied += 'tips:off'
  } catch { Warn ('关闭提示推送失败：' + $_.Exception.Message) }
}

# 保存安装状态，供 uninstall.ps1 还原
try {
  $dir = Split-Path $Script:StatePath -Parent
  if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
  $State | ConvertTo-Json -Depth 6 | Set-Content -Path $Script:StatePath -Encoding UTF8
  Info ('安装状态已记录：' + $Script:StatePath)
} catch { Warn ('安装状态没写成功：' + $_.Exception.Message) }

# ---------- 完成 ----------
$url = 'http://127.0.0.1:' + $Port + '/'
Say ''
Say '  ==========================================' 'Green'
Say '    安装完成'                                      'Green'
Say ('    打开：' + $url)                               'White'
Say '    账号：admin    密码：admin123（登录后到「参数设置 → 账号安全」改掉）' 'Yellow'
Say '  ==========================================' 'Green'
Say ''
Say '  自启：已在登录 Windows 后自动后台运行；停止它可在任务管理器结束 pythonw.exe。' 'DarkGray'
Say '  卸载/还原：右键「以 PowerShell 运行」uninstall.ps1，或执行 uninstall.bat' 'DarkGray'
Say ''

if ($NoLaunch) {
  Info '按 -NoLaunch 跳过启动'
} else {
  Info '启动服务 …'
  if (Test-Path $Script:Vbs) {
    Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + $Script:Vbs + '"') -WindowStyle Hidden
  } else {
    Start-Process -FilePath $Script:Vpy -ArgumentList '-m', 'app.main' -WorkingDirectory $Script:Root -WindowStyle Hidden
  }
  Start-Sleep -Seconds 4
  try { Start-Process $url | Out-Null; Ok ('已打开浏览器：' + $url) }
  catch { Warn ('没能自动打开浏览器，请手动访问 ' + $url) }
}
Say ''
