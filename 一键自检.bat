@echo off
setlocal
cd /d "%~dp0"
if not exist "logs" mkdir "logs"
set "LOG=logs\selfcheck-%RANDOM%-%RANDOM%.log"
call start.bat check >"%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
type "%LOG%"
echo.
echo Log saved: "%LOG%"
pause
exit /b %RC%
