@echo off
setlocal
cd /d "%~dp0.."
set "OLLAMA="
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" set "OLLAMA=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
if not defined OLLAMA if exist "%ProgramFiles%\Ollama\ollama.exe" set "OLLAMA=%ProgramFiles%\Ollama\ollama.exe"
if not defined OLLAMA if exist "%ProgramFiles(x86)%\Ollama\ollama.exe" set "OLLAMA=%ProgramFiles(x86)%\Ollama\ollama.exe"
if not defined OLLAMA (
  where ollama >nul 2>nul
  if not errorlevel 1 set "OLLAMA=ollama"
)
if not defined OLLAMA (
  echo [ERROR] Ollama was not found.
  echo Please run the one-click Ollama installer in this folder first.
  pause
  exit /b 1
)
echo Starting Ollama...
start "" /min "%OLLAMA%" serve
timeout /t 3 /nobreak >nul
echo Pulling qwen2.5:3b-instruct...
"%OLLAMA%" pull qwen2.5:3b-instruct
if errorlevel 1 (
  echo [ERROR] Model download failed. Check your network and Ollama service.
  pause
  exit /b 1
)
echo.
echo Done. Return to the program folder and start start.bat.
pause
exit /b 0
