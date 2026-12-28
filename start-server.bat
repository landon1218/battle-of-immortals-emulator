@echo off
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
if not exist re\items.json (
  echo Game data is missing. Run setup-data.bat first.
  pause
  exit /b 1
)
if not exist server\config.json copy server\config.example.json server\config.json >nul
%PY% server\main.py
pause
