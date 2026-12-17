@echo off
chcp 65001 >nul
setlocal
title 检测站 · 报告中心
set "RC=%~dp0"
set "PY=%~dp0..\_env\Scripts\python.exe"
set "LOG=%~dp0..\data\report-center.log"
set "PORT=8790"
if defined REPORT_CENTER_PORT set "PORT=%REPORT_CENTER_PORT%"
if not exist "%PY%" set "PY=python"
if not exist "%RC%server.py" (
  echo [ERROR] not found: %RC%server.py
  pause
  exit /b 1
)

rem already running -> just open the page
curl -s -o nul --max-time 2 http://127.0.0.1:%PORT%/api/health >nul 2>&1
if not errorlevel 1 goto open

rem start minimized; output to log file so the console never blocks
rem FIX: pass PORT to the child process, otherwise server.py falls back to 8795
rem       and the MCP client (pointing at 8790) can never connect.
if not exist "%~dp0..\data" mkdir "%~dp0..\data"
set "REPORT_CENTER_PORT=%PORT%"
start "report-center" /min cmd /c ""%PY%" -u "%RC%server.py" --no-browser >> "%LOG%" 2>&1"

set /a n=0
:wait
set /a n+=1
if %n% gtr 40 goto fail
curl -s -o nul --max-time 1 http://127.0.0.1:%PORT%/api/health >nul 2>&1
if errorlevel 1 (
  ping -n 2 127.0.0.1 >nul
  goto wait
)
goto open

:fail
echo [ERROR] report center did not come up in 20s.
echo See log: %LOG%
pause
exit /b 1

:open
start "" http://127.0.0.1:%PORT%
exit /b 0
