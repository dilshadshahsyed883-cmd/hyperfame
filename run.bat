@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHONPATH=%ROOT%src"
python -m hyperfame
if errorlevel 1 (
  echo.
  echo HyperFame Studio exited with an error.
  pause
)
endlocal
