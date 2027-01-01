@echo off
setlocal EnableExtensions
if /I "%~1"=="--desktop-voice" goto :desktop
if "%~1"=="" goto :web
call "%~dp0scripts\run_jarvis_impl.cmd" %*
exit /b %ERRORLEVEL%

:web
call "%~dp0scripts\run_jarvis_impl.cmd" --no-voice
set "BOBOAI_EXIT=%ERRORLEVEL%"
if not "%BOBOAI_EXIT%"=="0" pause
exit /b %BOBOAI_EXIT%

:desktop
call "%~dp0scripts\run_jarvis_impl.cmd"
exit /b %ERRORLEVEL%
