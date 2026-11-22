@echo off
title ClassPulse (Ex2)
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.11+ is not installed or not in PATH.
  pause
  exit /b 1
)
python -m src.run
pause
