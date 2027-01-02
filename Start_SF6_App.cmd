@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title SF6 Replay Analysis
set "PYTHON=.venv\Scripts\python.exe"
if not exist "%PYTHON%" if exist "python.local.txt" set /p "PYTHON="<"python.local.txt"
if not exist "%PYTHON%" (
  echo Python environment not found. Run: uv sync --locked
  pause
  exit /b 1
)
"%PYTHON%" -B -X utf8 -m sf6_analysis app %*
if errorlevel 1 pause
