@echo off
setlocal
title HyperFame Studio - AI Video + Windows MCP

set "APP_DIR=%~dp0"
set "CORE_DIR=%APP_DIR%Core"
set "APPDATA_ENV=%LOCALAPPDATA%\AI Video Studio\.venv"

if not exist "%CORE_DIR%\main.py" (
    echo ERROR: Core\main.py was not found.
    pause
    exit /b 1
)

if not exist "%CORE_DIR%\requirements.txt" (
    echo ERROR: Core\requirements.txt was not found.
    pause
    exit /b 1
)

if exist "%APPDATA_ENV%\Scripts\python.exe" (
    set "PYTHON_EXE=%APPDATA_ENV%\Scripts\python.exe"
) else (
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -m venv "%APPDATA_ENV%"
    ) else (
        where python >nul 2>nul
        if errorlevel 1 (
            echo ERROR: Python 3 was not found. Install Python 3 and enable "Add Python to PATH".
            pause
            exit /b 1
        )
        python -m venv "%APPDATA_ENV%"
    )
    if errorlevel 1 (
        echo ERROR: Could not create the AppData virtual environment.
        pause
        exit /b 1
    )
    set "PYTHON_EXE=%APPDATA_ENV%\Scripts\python.exe"
)

if not exist "%PYTHON_EXE%" (
    echo ERROR: Python environment was not created correctly.
    pause
    exit /b 1
)

if not exist "%LOCALAPPDATA%\AI Video Studio" mkdir "%LOCALAPPDATA%\AI Video Studio"

echo.
echo [1/3] Checking pip...
"%PYTHON_EXE%" -m pip install --upgrade pip
if errorlevel 1 goto :error

echo.
echo [2/3] Installing application requirements...
"%PYTHON_EXE%" -m pip install -r "%CORE_DIR%\requirements.txt"
if errorlevel 1 goto :error

echo.
echo [3/3] Starting HyperFame Studio...
cd /d "%CORE_DIR%"
"%PYTHON_EXE%" main.py
if errorlevel 1 goto :error

exit /b 0

:error
echo.
echo HyperFame Studio could not start. Review the error above.
pause
exit /b 1
