@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -m pip install -e ".[test]"
if errorlevel 1 goto fail
if not exist "frontend\dist\index.html" (
    call npm.cmd --prefix frontend ci
    if errorlevel 1 goto fail
    call npm.cmd --prefix frontend run build
    if errorlevel 1 goto fail
)
call start_review.bat
exit /b
:fail
echo Setup failed. Check Python 3.11+ and your network.
pause
exit /b 1
