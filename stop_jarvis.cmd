@echo off
setlocal EnableExtensions
title Stop BoboAI
set "PYTHONPATH=%~dp0src"
set "PYTHONUTF8=1"
cd /d "%~dp0" || exit /b 1
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo ERROR: Python environment not found.
    pause
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -m jarvis.lifecycle stop
set "BOBOAI_EXIT=%ERRORLEVEL%"
if not "%BOBOAI_EXIT%"=="0" pause
exit /b %BOBOAI_EXIT%
