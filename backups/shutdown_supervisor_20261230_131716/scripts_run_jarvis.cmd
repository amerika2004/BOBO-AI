
@echo off
setlocal EnableExtensions

title BoboAI Launcher

for %%I in ("%~dp0..") do set "BOBOAI_ROOT=%%~fI"

set "PYTHONPATH=%BOBOAI_ROOT%\src"
set "PYTHONUTF8=1"
set "CADDY_EXE=C:\Caddy\caddy.exe"
set "CADDY_CONFIG=C:\Caddy\Caddyfile"

cd /d "%BOBOAI_ROOT%"

echo ========================================
echo             BOBOAI LAUNCHER
echo ========================================

if not exist "%BOBOAI_ROOT%\.venv\Scripts\python.exe" (
    echo ERROR: Python environment not found.
    pause
    exit /b 1
)

if not exist "%CADDY_EXE%" (
    echo ERROR: Caddy executable not found.
    pause
    exit /b 1
)

if not exist "%CADDY_CONFIG%" (
    echo ERROR: Caddyfile not found.
    pause
    exit /b 1
)

echo.
echo [1/2] Starting Caddy...

tasklist /FI "IMAGENAME eq caddy.exe" 2>NUL | find /I "caddy.exe" >NUL

if errorlevel 1 (
    start "BoboAI Caddy" /B "%CADDY_EXE%" run --config "%CADDY_CONFIG%"
    timeout /t 3 /nobreak >NUL
) else (
    echo Caddy is already running.
)

echo.
echo [2/2] Starting BoboAI...
echo.

"%BOBOAI_ROOT%\.venv\Scripts\python.exe" -m jarvis.launcher %*

echo.
echo BoboAI stopped.
pause
exit /b %ERRORLEVEL%
