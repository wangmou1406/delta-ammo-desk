@echo off
chcp 936 >nul
setlocal EnableExtensions EnableDelayedExpansion
title 倒子弹助手 · 一键安装（CMD）
set "PYTHONIOENCODING=gbk"

rem ---------------- 参数 ----------------
set "PORT=8765"
set "OPTIMIZE=1"
set "AUTOSTART=1"
set "LAUNCH=1"
set "MIRROR=0"
set "AUTOPY=0"
set "NOPAUSE=0"

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

:parse
if "%~1"=="" goto parsed
if /i "%~1"=="-Port" (
    set "PORT=%~2"
    shift
    shift
    goto parse
)
if /i "%~1"=="-Root" (
    set "ROOT=%~2"
    if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
    shift
    shift
    goto parse
)
if /i "%~1"=="-NoOptimize" (
    set "OPTIMIZE=0"
    shift
    goto parse
)
if /i "%~1"=="-NoAutostart" (
    set "AUTOSTART=0"
    shift
    goto parse
)
if /i "%~1"=="-NoLaunch" (
    set "LAUNCH=0"
    shift
    goto parse
)
if /i "%~1"=="-Mirror" (
    set "MIRROR=1"
    shift
    goto parse
)
if /i "%~1"=="-AutoPython" (
    set "AUTOPY=1"
    shift
    goto parse
)
if /i "%~1"=="-NoPause" (
    set "NOPAUSE=1"
    shift
    goto parse
)
echo [X] 不认识的参数：%~1
goto usage

:parsed
echo.
echo   ==========================================
echo     倒子弹助手 · 一键安装
echo   ==========================================
echo     目录：%ROOT%
echo     端口：%PORT%
echo.

if not exist "%ROOT%\requirements.txt" (
    echo [X] 这里不像项目目录：没找到 requirements.txt
    goto fail
)

rem ---------------- 1/6 Python ----------------
echo [1/6] 找 Python
set "PY="
set "CHK=import sys;raise SystemExit(0 if min((3,10),sys.version_info[:2])==(3,10) else 1)"

py -3 -c "%CHK%" >nul 2>&1
if not errorlevel 1 (
    set "PY=py -3"
    goto gotpy
)
python -c "%CHK%" >nul 2>&1
if not errorlevel 1 (
    set "PY=python"
    goto gotpy
)
python3 -c "%CHK%" >nul 2>&1
if not errorlevel 1 (
    set "PY=python3"
    goto gotpy
)

if "%AUTOPY%"=="0" (
    echo   [!]  没找到 Python 3.10+。装一个再来，或加 -AutoPython 让我用 winget 装。
    goto fail
)
echo   [..] 没找到 Python，用 winget 装 3.13…
where winget >nul 2>&1
if errorlevel 1 (
    echo   [X] 这台机器没有 winget，请手动装 Python 3.10+ 后重跑
    goto fail
)
winget install -e --id Python.Python.3.13 --silent --accept-package-agreements --accept-source-agreements
py -3 -c "%CHK%" >nul 2>&1
if errorlevel 1 (
    echo   [X] winget 装完还是找不到 py，重开一个命令行窗口再试
    goto fail
)
set "PY=py -3"

:gotpy
%PY% -c "import sys;print('  [OK]  ',sys.executable,'Python',sys.version.split()[0])"

rem ---------------- 2/6 虚拟环境 ----------------
echo [2/6] 建虚拟环境 .venv
set "PYV=%ROOT%\.venv\Scripts\python.exe"
set "PYW=%ROOT%\.venv\Scripts\pythonw.exe"
if exist "%PYV%" (
    echo   [OK]  已有 .venv，直接复用
    goto venvok
)
%PY% -m venv "%ROOT%\.venv"
if errorlevel 1 (
    echo   [X] 建虚拟环境失败
    goto fail
)
echo   [OK]  .venv 已创建

:venvok
if not exist "%PYV%" (
    echo   [X] .venv 里没有 python.exe，删掉 .venv 重跑
    goto fail
)

rem ---------------- 3/6 依赖 ----------------
echo [3/6] 装依赖（第一次要几分钟）
set "PIPARGS=--disable-pip-version-check --no-input"
if "%MIRROR%"=="1" (
    set "PIPARGS=%PIPARGS% -i https://pypi.tuna.tsinghua.edu.cn/simple"
    echo   [..] 走清华源
)
"%PYV%" -m pip install --upgrade pip %PIPARGS% >nul 2>&1
"%PYV%" -m pip install -r "%ROOT%\requirements.txt" %PIPARGS%
if errorlevel 1 (
    echo   [X] 依赖没装完，看上面 pip 的报错
    goto fail
)
echo   [OK]  依赖装好

echo   [..] 试装可选加速引擎 granian（失败不影响使用）
"%PYV%" -m pip install granian %PIPARGS% >nul 2>&1
if errorlevel 1 (
    echo   [!]  granian 没装上，回落到 uvicorn
) else (
    echo   [OK]  granian 已装
)

rem ---------------- 4/6 配置 ----------------
echo [4/6] 生成默认配置
pushd "%ROOT%"
"%PYV%" -c "from app import config;cfg=config.load();cfg['server']['port']=int(__import__('sys').argv[1]);config.save(cfg);config.ensure_files();print('  [OK]  配置就绪（data\\config.json + data\\config\\*.json）')" %PORT%
if errorlevel 1 (
    popd
    echo   [X] 生成配置失败
    goto fail
)
popd

rem ---------------- 5/6 自启 + 6/6 优化 ----------------
if "%AUTOSTART%"=="0" if "%OPTIMIZE%"=="0" (
    echo [5/6] 按参数跳过开机自启与系统优化
    goto aftertweaks
)
echo [5/6] 开机自启与 Windows 优化（可逆，卸载会还原）
"%PYV%" "%ROOT%\tools\da_install.py" apply --root "%ROOT%" --port %PORT% --optimize %OPTIMIZE% --autostart %AUTOSTART%
if errorlevel 1 (
    echo   [!]  自启或优化有失败项，看上面哪一条
)

:aftertweaks

rem ---------------- 启动 ----------------
echo.
echo   ==========================================
echo     安装完成
echo     打开：http://127.0.0.1:%PORT%/
echo     账号：admin    密码：admin123（登录后到「参数设置 - 账号安全」改掉）
echo   ==========================================
echo.
echo   自启：登录 Windows 后自动后台运行；要停就在任务管理器结束 pythonw.exe
echo   卸载/还原：双击 uninstall.cmd

if "%LAUNCH%"=="0" (
    echo   [..] 按 -NoLaunch 跳过启动
    goto done
)

echo   [..] 启动服务…
start "" "%PYV%" -m app.main --no-browser
for /l %%i in (1,1,20) do (
    curl -s -m 1 -o nul "http://127.0.0.1:%PORT%/login" >nul 2>&1
    if not errorlevel 1 goto ready
    ping -n 2 127.0.0.1 >nul
)
echo   [!]  服务还没响应，手动打开 http://127.0.0.1:%PORT%/
goto done

:ready
start "" "http://127.0.0.1:%PORT%/"

:done
if "%NOPAUSE%"=="0" pause
endlocal
exit /b 0

:usage
echo.
echo   用法：install.cmd [-Port 8765] [-Root 目录] [-Mirror] [-AutoPython]
echo                    [-NoOptimize] [-NoAutostart] [-NoLaunch]
goto done

:fail
echo.
echo   安装没走完，看上面最后几行。
if "%NOPAUSE%"=="0" pause
endlocal
exit /b 1
