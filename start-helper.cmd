@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
set "DESK_OPEN="
if /i "%~1"=="browser" set "DESK_OPEN=--open"
where pythonw.exe >nul 2>&1
if not errorlevel 1 (
  start "" pythonw.exe "%~dp0server.py" %DESK_OPEN%
  exit /b 0
)
where pyw.exe >nul 2>&1
if not errorlevel 1 (
  start "" pyw.exe -3 "%~dp0server.py" %DESK_OPEN%
  exit /b 0
)
echo Python 3.10+ was not found.
pause
