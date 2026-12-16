@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem Python discovery stays relative to the plugin.  Media/db paths are read by
rem standalone.py from the environment (WAXA_PORT, WAXA_OUTPUT_DIR,
rem WAXA_STUDIO_DB, WAXA_USER_DIR, WAXA_ASSETS_DB), which avoids fragile
rem nested quoting for paths containing spaces or shell metacharacters.
set "PY=%WAXA_PYTHON%"
if not defined PY if exist "%~dp0..\..\venv\Scripts\python.exe" set "PY=%~dp0..\..\venv\Scripts\python.exe"
if not defined PY set "PY=python"

echo Starting Waxa Studio Standalone Server...
"%PY%" "%~dp0standalone.py" %*
if errorlevel 1 pause
