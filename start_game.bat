@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting Family Night (ليلة العائلة)...
start "" http://localhost:8080/host
where py >nul 2>nul
if %errorlevel%==0 (
    py server.py 8080
) else (
    python server.py 8080
)
pause
