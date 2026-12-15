# HyperFame Studio — Python Desktop Edition

This repository starts the Python desktop migration by combining the two supplied projects: the PySide6 AI Video Studio production workflow and the PowerShell MCP Windows automation server.

## Download the merged starter

Download `HyperFame_Studio_Python_MCP_Merged.zip` from this repository and extract it. Run `AI_Video_Studio/run.bat` on Windows. The installer creates/reuses `%LOCALAPPDATA%\\AI Video Studio\\.venv`.

Optional UI Automation, managed Chromium browser automation, and OCR dependencies can be installed with `AI_Video_Studio/install-advanced.bat`.

## Included

- Existing AI Video Studio project queue, media preparation, narration, transcription, clip extraction, FFmpeg assembly, preview and export.
- Integrated PowerShell MCP tools for Windows control, UI/browser automation, diagnostics and file management.
- A single PySide6 Windows MCP page for server registration, authenticated tunnel start/stop, Doctor, dashboard, and DPAPI key storage.
- Manual-only startup: the MCP server and tunnel do not auto-start.

## Important boundary

The two source archives do not contain the complete Scene Builder source tree or the HyperFrames upstream source. This is the first merged Python desktop foundation, not a completed native HyperFrames timeline rewrite. The next phase is to port the Scene Builder editor modules and connect the HyperFrames preview/render adapter.

See `AI_Video_Studio/Core/README.md` inside the ZIP for setup, features, and security notes.