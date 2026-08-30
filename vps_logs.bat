@echo off
setlocal enabledelayedexpansion
title Hawky VPS Live Logs
color 0A

echo ========================================================
echo             STREAMING HAWKY VPS LIVE LOGS
echo ========================================================
echo Press Ctrl + C at any time to stop streaming.
echo.

ssh -i "D:\Hawky\REDACTED" -o StrictHostKeyChecking=no -t REDACTED "docker logs -f hawky_agent"

pause
