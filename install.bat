@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo   Delta Ammo Desk - one click installer
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
if errorlevel 1 (
  echo Install failed. Read the message above.
) else (
  echo Done. The page should be open in your browser.
)
pause