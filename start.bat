@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul

rem 1) Bundled Python runtime shipped in the portable zip (no system Python needed)
set "PY_CMD="
if exist "%~dp0runtime\python.exe" (
  "%~dp0runtime\python.exe" -c "import sys" >nul 2>nul
  if not errorlevel 1 set "PY_CMD="%~dp0runtime\python.exe""
)

rem 2) Project virtual environment
if not defined PY_CMD if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" -c "import sys" >nul 2>nul
  if not errorlevel 1 set "PY_CMD="%~dp0.venv\Scripts\python.exe""
)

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
  echo [ERROR] No usable Python found: runtime\python.exe is missing or broken, and no system Python 3.9+ was detected.
  echo         Zero-install fix: download the portable zip from GitHub Releases, extract it completely, then double-click start.bat.
  echo         The portable zip already bundles Python in runtime\, so the target PC needs neither Python nor internet.
  echo         Alternative: install Python 3.9+ from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  echo         If runtime\ exists but is broken, delete the runtime\ folder and extract the portable zip again.
  pause
  exit /b 1
)

%PY_CMD% -X utf8 bootstrap_env.py %*
if errorlevel 1 pause
endlocal
