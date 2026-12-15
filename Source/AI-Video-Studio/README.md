# HyperFame Studio — Python Desktop Edition

This package merges the two supplied projects into one Windows desktop application:

- **AI Video Studio:** PySide6 project workspace, media preparation pipeline, Edge TTS, Groq transcription, clip extraction, FFmpeg assembly, preview and export.
- **PowerShell MCP:** Windows desktop/UI/browser automation, system diagnostics, file management and authenticated tunnel controls.

## Run

Extract the ZIP and double-click `run.bat`. The app uses a private environment at `%LOCALAPPDATA%\AI Video Studio\.venv` and does not auto-start the MCP server or tunnel.

Run `install-advanced.bat` for optional UI Automation, Chromium browser automation and OCR dependencies.

See `Core/README.md` for the combined feature list, setup, security notes, and current Scene Builder/HyperFrames integration boundary.
