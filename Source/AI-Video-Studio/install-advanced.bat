@echo off
setlocal
title HyperFame Studio - Install Advanced MCP Capabilities
set "APP_DIR=%~dp0"
set "CORE_DIR=%APP_DIR%Core"
set "VENV=%LOCALAPPDATA%\AI Video Studio\.venv"
set "PYTHON=%VENV%\Scripts\python.exe"

if not exist "%PYTHON%" (
  echo ERROR: Studio environment not found. Run run.bat first.
  pause
  exit /b 1
)

echo Installing optional UI Automation, Browser Automation and OCR dependencies...
"%PYTHON%" -m pip install --disable-pip-version-check -r "%CORE_DIR%\requirements-advanced.txt"
if errorlevel 1 goto :failed

echo.
echo Installing Playwright Chromium...
"%PYTHON%" -m playwright install chromium
if errorlevel 1 (
  echo WARNING: Chromium installation failed. Browser tools will show setup guidance.
)
echo.
echo Advanced Python dependencies installed.
echo NOTE: OCR also requires the separate Tesseract OCR Windows application on PATH.
pause
exit /b 0

:failed
echo.
echo Advanced dependency installation failed. Copy the error above.
pause
exit /b 1
