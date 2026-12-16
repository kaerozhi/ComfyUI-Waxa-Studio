@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PY=D:\AI\ComfyUI\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

set "PORT=8199"
set "OUT_DIR=D:\AI\Output"
set "DB_PATH=D:\AI\Kaero\default\comfyui-waxa-tools\waxa_studio.db"

echo Starting Waxa Studio Standalone Server on port %PORT%...
"%PY%" "%~dp0standalone.py" --host 0.0.0.0 --port %PORT% --output-dir "%OUT_DIR%" --db "%DB_PATH%" %*
pause
