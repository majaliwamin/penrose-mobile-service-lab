@echo off
rem Start the Penrose gateway (8766) and the identity service (8767) together.
rem Double-click this file. Each service opens in its own window.
setlocal
title Penrose launcher
set "ROOT=%~dp0"
cd /d "%ROOT%"

set "PY=%ROOT%.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

if exist "%ROOT%smtp_settings.cmd" (
    call "%ROOT%smtp_settings.cmd"
)
if "%PENROSE_SMTP_USERNAME%"=="" (
    set "PENROSE_SMTP_HOST="
    echo Mail login is empty: codes stay in the console and the log file.
) else (
    echo Codes will be sent by email to the address that registers.
)

echo Penrose Mobile Service Lab
echo Project: %ROOT%
echo Python:  %PY%
echo.

netstat -ano | findstr /C:"127.0.0.1:8766" | findstr /C:"LISTENING" >nul
if not errorlevel 1 (
    echo Gateway is already running on port 8766.
) else (
    start "Penrose gateway 8766" cmd /k ""%PY%" -m app.api.server --host 127.0.0.1 --port 8766"
    echo Started the gateway on http://127.0.0.1:8766
)

netstat -ano | findstr /C:"127.0.0.1:8767" | findstr /C:"LISTENING" >nul
if not errorlevel 1 (
    echo Identity service is already running on port 8767.
) else (
    start "Penrose identity 8767" cmd /k ""%PY%" -m app.identity_service.cli --host 127.0.0.1 --port 8767"
    echo Started the identity service on http://127.0.0.1:8767
)

echo.
echo Open http://127.0.0.1:8766 in your browser.
echo Verification codes go by email when smtp_settings.cmd has a mail server.
echo Without one they print in the identity 8767 window and in this file:
echo   %LOCALAPPDATA%\Penrose\MobileServiceLab\logs\penrose.log
echo.
echo Close a service window to stop that service.
pause
