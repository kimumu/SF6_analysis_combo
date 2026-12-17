@echo off
setlocal
cd /d "%~dp0"
title SF6 - Record latest replay
if not exist ".venv\Scripts\python.exe" (
  echo Python environment not found. Run: uv sync --locked
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -u -m sf6_analysis.capture.latest
if errorlevel 1 (
  pause
  exit /b 1
)
echo Video saved in "%USERPROFILE%\Videos\Captures\SF6"
pause
