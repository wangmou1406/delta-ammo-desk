@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
title Delta Ammo Desk

set "PY=python"
where py >nul 2>nul && set "PY=py -3"

echo ============================================
echo   Delta Ammo Desk
echo   http://127.0.0.1:8765
echo   Close this window to stop the service.
echo ============================================
echo.
%PY% -m app.main
echo.
echo [service exited with code %errorlevel%]
pause
