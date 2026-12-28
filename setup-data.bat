@echo off
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
set "CLIENT=%~1"
if "%CLIENT%"=="" set /p "CLIENT=Drag your client folder here and press Enter: "
set "CLIENT=%CLIENT:"=%"
%PY% tools\setup_data.py "%CLIENT%"
pause
