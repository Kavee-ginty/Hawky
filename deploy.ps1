$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    scp -o StrictHostKeyChecking=yes -r app Dockerfile docker-compose.yml requirements.txt hawky:Hawky/
    if ($LASTEXITCODE -ne 0) { throw 'Upload failed. Check the hawky SSH alias and verified host key.' }
    ssh -o StrictHostKeyChecking=yes hawky 'cd ~/Hawky && docker compose config --quiet && docker compose up -d --build'
    if ($LASTEXITCODE -ne 0) { throw 'Deployment failed. Check the server configuration.' }
    Write-Host 'Hawky updated.'
} finally {
    Pop-Location
}
