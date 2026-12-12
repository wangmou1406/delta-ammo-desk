@echo off
chcp 936 >nul
setlocal EnableExtensions EnableDelayedExpansion
title 倒子弹助手 · 卸载 / 还原
set "PYTHONIOENCODING=gbk"

set "REMOVEVENV=0"
set "REMOVEDATA=0"
set "NOPAUSE=0"
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

:parse
if "%~1"=="" goto parsed
if /i "%~1"=="-Root" (
    set "ROOT=%~2"
    if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
    shift
    shift
    goto parse
)
if /i "%~1"=="-RemoveVenv" (
    set "REMOVEVENV=1"
    shift
    goto parse
)
if /i "%~1"=="-RemoveData" (
    set "REMOVEDATA=1"
    shift
    goto parse
)
if /i "%~1"=="-NoPause" (
    set "NOPAUSE=1"
    shift
    goto parse
)
echo [X] 不认识的参数：%~1
goto done

:parsed
echo.
echo   ==========================================
echo     倒子弹助手 · 卸载 / 还原
echo   ==========================================
echo     目录：%ROOT%
echo.

set "PYV=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PYV%" set "PYV=python"

if exist "%ROOT%\tools\da_install.py" (
    "%PYV%" "%ROOT%\tools\da_install.py" restore --root "%ROOT%"
) else (
    echo   [!]  找不到 tools\da_install.py，只删开机自启
    reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v DeltaAmmoDesk /f >nul 2>&1
    if errorlevel 1 (
        echo   [..] 没有开机自启项
    ) else (
        echo   [OK]  已删除开机自启
    )
)

if "%REMOVEVENV%"=="1" (
    if exist "%ROOT%\.venv" (
        rd /s /q "%ROOT%\.venv"
        echo   [OK]  已删除 .venv
    )
) else (
    echo   [..] .venv 保留（加 -RemoveVenv 可删）
)

if "%REMOVEDATA%"=="1" (
    if exist "%ROOT%\data" (
        rd /s /q "%ROOT%\data"
        echo   [OK]  已删除 data（数据库与配置一起没了）
    )
) else (
    echo   [..] data 目录保留（加 -RemoveData 可删）
)

echo.
echo   卸载完成。
echo.
if "%NOPAUSE%"=="0" pause
endlocal
exit /b 0

:done
if "%NOPAUSE%"=="0" pause
endlocal
exit /b 0
