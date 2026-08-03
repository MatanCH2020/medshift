@echo off
REM Kept ASCII-only on purpose: a .bat carrying a UTF-8 BOM makes cmd.exe echo
REM stray characters before the first command runs.
chcp 65001 >nul
title MedShift Installer
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
if errorlevel 1 (
  echo.
  echo Installation failed. Please send a screenshot to support.
  pause
)
