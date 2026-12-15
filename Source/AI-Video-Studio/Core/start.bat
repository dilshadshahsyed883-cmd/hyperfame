@echo off
setlocal
cd /d "%~dp0"
title AI Video Studio - First Run

set "APP_DATA=%LOCALAPPDATA%\AI Video Studio"
set "VENV_DIR=%APP_DATA%\.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

if not defined LOCALAPPDATA (
  echo Windows LOCALAPPDATA folder could not be detected.
  pause
  exit /b 1
)

if not exist "%APP_DATA%" mkdir "%APP_DATA%"

set "PYTHON_CMD="
where py >nul 2>nul
if %errorlevel%==0 set "PYTHON_CMD=py -3"
if not defined PYTHON_CMD (
  where python >nul 2>nul
  if %errorlevel%==0 set "PYTHON_CMD=python"
)
if not defined PYTHON_CMD (
  echo Python 3.10 or newer was not found.
  echo Install Python from https://www.python.org/downloads/ and enable Add Python to PATH.
  pause
  exit /b 1
)

if not exist "%VENV_PY%" (
  echo Creating the application's private Python environment in:
  echo "%VENV_DIR%"
  %PYTHON_CMD% -m venv "%VENV_DIR%"
  if errorlevel 1 goto error
)

echo Checking UI dependencies...
"%VENV_PY%" -m pip install --upgrade pip
if errorlevel 1 goto error
"%VENV_PY%" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 goto error

echo Starting AI Video Studio...
"%VENV_PY%" "%~dp0main.py"
if errorlevel 1 goto error
exit /b 0

:error
echo.
echo Startup failed. Check the message above.
pause
exit /b 1
