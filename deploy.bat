@echo off
setlocal enabledelayedexpansion
title Hawky VPS Deployment Tool
color 0B

echo ========================================================
echo               HAWKY VPS DEPLOYMENT TOOL
echo ========================================================
echo.
echo [1/3] Uploading updated project files to VPS...
scp -i "D:\Hawky\REDACTED" -o StrictHostKeyChecking=no -r app Dockerfile docker-compose.yml requirements.txt REDACTED:/home/kaveesha/Hawky/

if %ERRORLEVEL% NEQ 0 (
    color 0C
    echo.
    echo [ERROR] Failed to upload files to VPS.
    pause
    exit /b 1
)

echo.
echo [2/3] Rebuilding and restarting Hawky Agent on VPS...
ssh -i "D:\Hawky\REDACTED" -o StrictHostKeyChecking=no REDACTED "cd /home/kaveesha/Hawky && docker compose build app && docker compose up -d app"

if %ERRORLEVEL% NEQ 0 (
    color 0C
    echo.
    echo [ERROR] Failed to rebuild/restart container on VPS.
    pause
    exit /b 1
)

echo.
echo ========================================================
echo            DEPLOYMENT COMPLETED SUCCESSFULLY!
echo ========================================================
echo.
echo Server IP:       http://REDACTED:8000
echo Live Monitor:    http://REDACTED:8000/logs
echo WAHA Dashboard:  http://REDACTED:3000/dashboard/
echo.
pause
