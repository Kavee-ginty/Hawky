@echo off
ssh -o StrictHostKeyChecking=yes -t hawky "docker logs -f hawky_agent"
exit /b %errorlevel%
