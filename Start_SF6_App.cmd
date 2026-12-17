@echo off
cd /d "%~dp0"
title SF6 Replay Analysis
if not exist ".venv\Scripts\python.exe" (
  echo Python environment not found. Run: uv sync --locked
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m sf6_analysis app
if errorlevel 1 pause
