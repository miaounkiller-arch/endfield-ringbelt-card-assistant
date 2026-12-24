@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul

set "PY_CMD="
if exist "%~dp0.venv\Scripts\python.exe" set "PY_CMD="%~dp0.venv\Scripts\python.exe""

if not defined PY_CMD (
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3 -c "import sys" >nul 2>nul
    if not errorlevel 1 set "PY_CMD=py -3"
  )
)

if not defined PY_CMD (
  where python >nul 2>nul
  if not errorlevel 1 (
    python -c "import sys" >nul 2>nul
    if not errorlevel 1 set "PY_CMD=python"
  )
)

if not defined PY_CMD (
  for %%V in (313 312 311 310 39) do (
    if not defined PY_CMD if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "PY_CMD="%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe""
  )
)

if not defined PY_CMD (
  for /d %%D in ("%USERPROFILE%\.workbuddy\binaries\python\versions\3.*") do (
    if not defined PY_CMD if exist "%%~D\python.exe" set "PY_CMD="%%~D\python.exe""
  )
)

if not defined PY_CMD (
  echo [ERROR] No usable Python found. Install Python 3.9+ with "Add python.exe to PATH": https://www.python.org/downloads/
  echo If Python is installed from Microsoft Store, install the official version instead, or run ".venv\Scripts\python.exe bootstrap_env.py".
  pause
  exit /b 1
)

%PY_CMD% -X utf8 bootstrap_env.py %*
if errorlevel 1 pause
endlocal
