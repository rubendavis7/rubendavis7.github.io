@echo off
title Funding chat - public link
cd /d "%~dp0"
where cloudflared >nul 2>nul
if errorlevel 1 goto missing
echo This puts your chat on the internet. Anyone with the link can use it.
echo start.bat must already be running in its own window.
echo Your link is the https address ending in trycloudflare.com, shown below.
echo Close this window to take it offline.
echo.
cloudflared tunnel --url http://localhost:8000
pause
exit /b
:missing
echo Cloudflare Tunnel is not installed. Open PowerShell and run:
echo   winget install Cloudflare.cloudflared
echo Then double-click go-public.bat again.
pause
