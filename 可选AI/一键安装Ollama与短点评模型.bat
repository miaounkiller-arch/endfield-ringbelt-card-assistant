@echo off
setlocal
cd /d "%~dp0"
if not exist "downloads" mkdir "downloads"
set "INSTALLER=downloads\OllamaSetup.exe"
if exist "%INSTALLER%" (
  echo Using cached installer: "%INSTALLER%"
) else (
  echo Downloading official Ollama installer...
  curl.exe -L --fail --retry 3 --connect-timeout 30 -o "%INSTALLER%" "https://ollama.com/download/OllamaSetup.exe"
  if errorlevel 1 (
    echo [ERROR] Download failed.
    echo You can download OllamaSetup.exe manually from https://ollama.com/download
    echo and put it at: "%INSTALLER%"
    pause
    exit /b 1
  )
)
echo.
echo Installing Ollama. Approve the Windows UAC prompt if shown...
"%INSTALLER%"
if errorlevel 1 (
  echo [ERROR] Ollama installer failed.
  pause
  exit /b 1
)
set "OLLAMA="
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" set "OLLAMA=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
if not defined OLLAMA if exist "%ProgramFiles%\Ollama\ollama.exe" set "OLLAMA=%ProgramFiles%\Ollama\ollama.exe"
if not defined OLLAMA if exist "%ProgramFiles(x86)%\Ollama\ollama.exe" set "OLLAMA=%ProgramFiles(x86)%\Ollama\ollama.exe"
if not defined OLLAMA (
  where ollama >nul 2>nul
  if not errorlevel 1 set "OLLAMA=ollama"
)
if not defined OLLAMA (
  echo [ERROR] Installer finished but ollama.exe was not found.
  echo Close this window, open a new one, and run this script again.
  pause
  exit /b 1
)
echo Starting Ollama...
start "" /min "%OLLAMA%" serve
timeout /t 5 /nobreak >nul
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
