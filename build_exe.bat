@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% build_exe.py
if errorlevel 1 (
  echo.
  echo Build FAILED. See log above.
  pause
  exit /b 1
)
echo.
echo Done. Output: dist\
pause