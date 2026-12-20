Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "       Starting Hawky WhatsApp Agent & Bridge           " -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host ""

Write-Host "[1/2] Starting Python Agent Backend on port 8000..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"

Write-Host "[2/2] Starting WhatsApp Bridge on port 3000..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "node bridge/server.js"

Start-Sleep -Seconds 3

Write-Host ""
Write-Host "Opening QR Dashboard in browser: http://localhost:3000" -ForegroundColor Green
Start-Process "http://localhost:3000"

Write-Host ""
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "  Services are running! Keep the windows open.          " -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan
