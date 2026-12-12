@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
where python >nul 2>nul
if errorlevel 1 set PY=C:\Users\luoji\AppData\Local\Programs\Python\Python313\python.exe
if not defined PY set PY=python
"%PY%" build_exe.py
if errorlevel 1 (
  echo.
  echo Build FAILED. See log above.
  pause
  exit /b 1
)
echo.
echo Done. Output: dist\
pause