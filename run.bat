@echo off
setlocal
cd /d "%~dp0"

echo ========================================================
echo   Canglan Atlas - LLM Grand Strategy Sandbox Launcher
echo ========================================================
echo.

if exist "frontend\dist\index.html" goto START_SERVER

echo [1/2] frontend\dist not found, building frontend...
pushd frontend
if not exist "node_modules" (
    call npm install
    if errorlevel 1 goto BUILD_FAIL
)
call npm run build
if errorlevel 1 goto BUILD_FAIL
popd

:START_SERVER
echo [Starting] Local URL: http://127.0.0.1:8000/
echo [Starting] LAN URL:   http://<LAN-IP>:8000/  (use this machine's IPv4 address)
echo [Tip] Allow inbound TCP 8000 in Windows Firewall. Local OpenAI-compatible LLM defaults to :8080 (optional). Press Ctrl+C to stop.
echo.

start "" /b cmd /c "ping -n 3 127.0.0.1 >nul & start http://127.0.0.1:8000/"
python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
echo.
echo [Stopped] Server exited with code %errorlevel%.
pause
exit /b 0

:BUILD_FAIL
popd
echo [ERROR] Frontend build failed. Please check Node.js / npm.
pause
exit /b 1
