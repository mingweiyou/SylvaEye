@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Backend virtual environment not found.
    echo Please complete the one-time setup in README.md first.
    pause
    exit /b 1
)

if not exist "frontend\node_modules\vite\bin\vite.js" (
    echo Frontend dependencies not found.
    echo Open a terminal in the frontend folder and run: npm install
    pause
    exit /b 1
)

powershell -NoProfile -Command "try { $h = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/health' -TimeoutSec 2; $o = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/openapi.json' -TimeoutSec 2; $s = $o.components.schemas.PatrolPlanRequest; if ($h.status -eq 'ok' -and $s.required -contains 'mission_mode' -and ($s.properties.mission_mode.enum -join ',') -eq 'wildfire,forest_health') { exit 0 } } catch { exit 1 }; exit 1" >nul 2>&1
if errorlevel 1 (
    start "SylvaEye Backend" /D "%~dp0" cmd /k ".venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
) else (
    echo Reusing the compatible backend at http://127.0.0.1:8000
)

for /l %%I in (1,1,20) do (
    powershell -NoProfile -Command "try { $h = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/health' -TimeoutSec 1; $o = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/openapi.json' -TimeoutSec 1; $s = $o.components.schemas.PatrolPlanRequest; if ($h.status -eq 'ok' -and $s.required -contains 'mission_mode' -and ($s.properties.mission_mode.enum -join ',') -eq 'wildfire,forest_health') { exit 0 } } catch { exit 1 }; exit 1" >nul 2>&1
    if not errorlevel 1 goto backend_ready
    timeout /t 1 /nobreak >nul
)

echo Backend API did not become ready with the current patrol contract at http://127.0.0.1:8000. If an older SylvaEye API owns port 8000, close its backend window and rerun this script. Check the SylvaEye Backend window for details.
pause
exit /b 1

:backend_ready
set "FRONTEND_PORT=5173"

start "SylvaEye Frontend" /D "%~dp0frontend" cmd /k "node node_modules\vite\bin\vite.js --config vite.config.ts --host 127.0.0.1 --port !FRONTEND_PORT! --strictPort"

for /l %%I in (1,1,20) do (
    powershell -NoProfile -Command "try { $p = Invoke-WebRequest -Uri 'http://127.0.0.1:!FRONTEND_PORT!' -TimeoutSec 1 -UseBasicParsing; $s = Invoke-RestMethod -Uri 'http://127.0.0.1:!FRONTEND_PORT!/api/v1/settings' -TimeoutSec 1; if ($p.StatusCode -eq 200 -and $s.mode) { exit 0 } } catch { exit 1 }; exit 1" >nul 2>&1
    if not errorlevel 1 goto frontend_ready
    timeout /t 1 /nobreak >nul
)

echo Frontend did not become ready. Check the SylvaEye Frontend window for details.
pause
exit /b 1

:frontend_ready
echo Choose a browser to open SylvaEye:
echo [1] Microsoft Edge
echo [2] Google Chrome
choice /c 12 /n /m "Select browser [1/2]: "
if errorlevel 2 goto launch_chrome
start "" "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" "http://127.0.0.1:!FRONTEND_PORT!/?sector=liangshan_4km"
goto launch_done

:launch_chrome
start "" "%ProgramFiles%\Google\Chrome\Application\chrome.exe" "http://127.0.0.1:!FRONTEND_PORT!/?sector=liangshan_4km"

:launch_done
endlocal
