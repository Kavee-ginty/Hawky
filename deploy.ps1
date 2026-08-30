Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "     Deploying Hawky Updates to VPS       " -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host ""

$keyPath = "D:\Hawky\REDACTED"
$vpsHost = "REDACTED"
$remoteDir = "/home/kaveesha/Hawky"

Write-Host "[1/3] Uploading updated application files..." -ForegroundColor Yellow
scp -i "$keyPath" -o StrictHostKeyChecking=no -r app Dockerfile docker-compose.yml requirements.txt "${vpsHost}:${remoteDir}/"

if ($LASTEXITCODE -ne 0) {
    Write-Host "❌ Failed to upload files via SCP. Please check your connection." -ForegroundColor Red
    exit 1
}

Write-Host "[2/3] Rebuilding and restarting containers on VPS..." -ForegroundColor Yellow
ssh -i "$keyPath" -o StrictHostKeyChecking=no "$vpsHost" "cd $remoteDir && docker compose build app && docker compose up -d app"

if ($LASTEXITCODE -ne 0) {
    Write-Host "❌ Failed to restart containers on VPS." -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "==========================================" -ForegroundColor Green
Write-Host "  ✅ Deploy Complete! Hawky is updated.   " -ForegroundColor Green
Write-Host "==========================================" -ForegroundColor Green
Write-Host "Monitor Logs: http://REDACTED:8000/logs" -ForegroundColor Cyan
