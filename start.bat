@echo off
title Hawky WhatsApp PM Agent Launcher
echo ========================================================
echo         Starting Hawky WhatsApp Agent & Bridge
echo ========================================================
echo.

echo [1/2] Starting Python Agent Backend on port 8000...
start "Hawky Backend (FastAPI)" cmd /k "python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"

echo [2/2] Starting WhatsApp Bridge on port 3000...
start "Hawky WhatsApp Bridge" cmd /k "node bridge/server.js"

echo.
echo Waiting 3 seconds for services to initialize...
timeout /t 3 >nul

echo.
echo Opening QR Dashboard in your default browser...
start http://localhost:3000

echo.
echo ========================================================
echo   Services are running! Keep the opened windows open.
echo   QR Dashboard: http://localhost:3000
echo   Agent API:    http://localhost:8000
echo ========================================================
