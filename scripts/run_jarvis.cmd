@echo off
setlocal EnableExtensions
title BoboAI Launcher
for %%I in ("%~dp0..") do set "BOBOAI_ROOT=%%~fI"
set "PYTHONPATH=%BOBOAI_ROOT%\src"
set "PYTHONUTF8=1"
if not defined JARVIS_VISION_MODEL set "JARVIS_VISION_MODEL=qwen2.5vl:7b"
if exist "D:\JARVIS\models\ollama" set "OLLAMA_MODELS=C:\JARVIS\models\ollama"
set "CADDY_EXE=C:\Caddy\caddy.exe"
set "CADDY_CONFIG=C:\Caddy\Caddyfile"
cd /d "%BOBOAI_ROOT%" || exit /b 1
if not exist "%BOBOAI_ROOT%\.venv\Scripts\python.exe" (
    echo ERROR: Python environment not found.
    exit /b 1
)
if /I "%~1"=="--check-coding" goto :check_coding
if /I "%~1"=="--check" goto :check
echo Starting BoboAI. Existing project processes will be closed first.
"%BOBOAI_ROOT%\.venv\Scripts\python.exe" -m jarvis.lifecycle supervise %*
exit /b %ERRORLEVEL%

:check
echo Python: found
if exist "%CADDY_EXE%" (echo Caddy: found) else (echo Caddy: missing)
if exist "%CADDY_CONFIG%" (echo Caddy config: found) else (echo Caddy config: missing)
where ollama.exe >NUL 2>&1
if errorlevel 1 (echo Ollama command: not in PATH) else (echo Ollama command: found)
"%BOBOAI_ROOT%\.venv\Scripts\python.exe" -m jarvis.lifecycle status
exit /b %ERRORLEVEL%

:check_coding
"%BOBOAI_ROOT%\.venv\Scripts\python.exe" -m jarvis.launcher --check-coding
exit /b %ERRORLEVEL%
