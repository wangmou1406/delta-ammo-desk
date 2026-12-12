@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
title Delta Ammo Desk

set "PY=C:\Users\luoji\AppData\Local\Programs\Python\Python313\python.exe"
if not exist "%PY%" set "PY=python"

echo ============================================
echo   Delta Ammo Desk
echo   http://127.0.0.1:8765
echo   Close this window to stop the service.
echo ============================================
echo.
"%PY%" -m app.main
echo.
echo [service exited with code %errorlevel%]
pause
