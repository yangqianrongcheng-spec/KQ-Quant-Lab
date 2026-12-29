@echo off
setlocal
cd /d "%~dp0"
py -3.12 scripts\setup_env.py --model
if errorlevel 1 (
  echo Setup failed. Confirm that CPython 3.12 is installed and check the error above.
  pause
  exit /b 1
)
