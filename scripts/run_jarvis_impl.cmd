@echo off
setlocal EnableExtensions
title BoboAI Launcher
for %%I in ("%~dp0..") do set "BOBOAI_ROOT=%%~fI"
set "PYTHONPATH=%BOBOAI_ROOT%\src"
set "PYTHONUTF8=1"
if not defined JARVIS_VISION_MODEL set "JARVIS_VISION_MODEL=qwen2.5vl:7b"
if exist "D:\JARVIS\models\ollama" set "OLLAMA_MODELS=D:\JARVIS\models\ollama"
set "CADDY_EXE=C:\Caddy\caddy.exe"
set "CADDY_CONFIG=C:\Caddy\Caddyfile"
cd /d "%BOBOAI_ROOT%" || exit /b 1
set "PYTHON=%BOBOAI_ROOT%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo [ERROR] Python environment not found: %PYTHON%
    echo         Create it with Python 3.12 and install the project dependencies.
    exit /b 1
)
if /I "%~1"=="--check" goto :check
if /I "%~1"=="--ruff" goto :ruff
if /I "%~1"=="--tests" goto :tests
if /I "%~1"=="--status" goto :status
if /I "%~1"=="--check-coding" goto :check_coding

echo.
echo ============================================================
echo  BoboAI - LOCAL AI ASSISTANT
echo ============================================================
echo  Project : %BOBOAI_ROOT%
echo  Python  : %PYTHON%
echo  Mode    : %*
echo ------------------------------------------------------------
echo  Starting application. Previous BoboAI processes are stopped
echo  by the lifecycle manager; shared Ollama/Caddy services remain.
echo.
"%PYTHON%" -m jarvis.lifecycle supervise %*
set "EXIT_CODE=%ERRORLEVEL%"
echo.
if "%EXIT_CODE%"=="0" (
    echo [OK] BoboAI session ended.
) else (
    echo [ERROR] BoboAI exited with code %EXIT_CODE%.
)
exit /b %EXIT_CODE%

:check
echo.
echo ============================================================
echo  BoboAI - QUALITY CHECKS
echo ============================================================
echo  Project : %BOBOAI_ROOT%
echo  Python  : %PYTHON%
echo.
call :ruff
set "RUFF_EXIT=%ERRORLEVEL%"
call :tests
set "TEST_EXIT=%ERRORLEVEL%"
echo.
echo ------------------------------------------------------------
if "%RUFF_EXIT%"=="0" (echo [PASS] Ruff) else (echo [FAIL] Ruff - exit %RUFF_EXIT%)
if "%TEST_EXIT%"=="0" (echo [PASS] Unit tests) else (echo [FAIL] Unit tests - exit %TEST_EXIT%)
if not "%RUFF_EXIT%"=="0" exit /b 1
if not "%TEST_EXIT%"=="0" exit /b 1
echo [PASS] ALL QUALITY CHECKS PASSED
exit /b 0

:ruff
echo [1/2] Ruff - lint src and tests
"%PYTHON%" -m ruff check src tests
set "CHECK_EXIT=%ERRORLEVEL%"
if not "%CHECK_EXIT%"=="0" echo [FAIL] Ruff reported issues or is not installed.
if "%CHECK_EXIT%"=="0" echo [PASS] Ruff
exit /b %CHECK_EXIT%

:tests
echo.
echo [2/2] Unit tests - unittest discovery
"%PYTHON%" -m unittest discover -s tests -v
set "CHECK_EXIT=%ERRORLEVEL%"
if not "%CHECK_EXIT%"=="0" echo [FAIL] Unit tests failed.
if "%CHECK_EXIT%"=="0" echo [PASS] Unit tests
exit /b %CHECK_EXIT%

:status
echo.
echo ============================================================
echo  BoboAI - ENVIRONMENT AND PROCESS STATUS
echo ============================================================
echo  Project : %BOBOAI_ROOT%
echo  Python  : %PYTHON%
if exist "%CADDY_EXE%" (echo  Caddy   : found) else (echo  Caddy   : not installed at %CADDY_EXE%)
if exist "%CADDY_CONFIG%" (echo  Config  : found) else (echo  Config  : not found at %CADDY_CONFIG%)
where ollama.exe >NUL 2>&1
if errorlevel 1 (echo  Ollama  : command not found in PATH) else (echo  Ollama  : command found)
echo.
"%PYTHON%" -m jarvis.lifecycle status
exit /b %ERRORLEVEL%

:check_coding
echo [BoboAI] Checking coding-model runtime...
"%PYTHON%" -m jarvis.launcher --check-coding
exit /b %ERRORLEVEL%
