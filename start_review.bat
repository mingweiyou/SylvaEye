@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run setup_review.bat once to install the Python dependencies.
    pause
    exit /b 1
)
echo SylvaEye - keep the server window open for Step 4.
".venv\Scripts\python.exe" -m scripts.review --open
if errorlevel 1 pause
