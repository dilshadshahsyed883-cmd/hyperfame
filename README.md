# HyperFame Studio — Python Desktop Edition

This repository is the starting point for the Python desktop migration. The first merged starter combines the two supplied projects: the PySide6 AI Video Studio production workflow and the PowerShell MCP Windows automation server.

## Starter bundle

The merged source bundle is delivered separately as `HyperFame_Studio_Python_MCP_Merged.zip` in the development handoff. Extract it on Windows and run `AI_Video_Studio/run.bat`. The launcher creates/reuses `%LOCALAPPDATA%\\AI Video Studio\\.venv`.

Run `AI_Video_Studio/install-advanced.bat` for optional UI Automation, managed Chromium browser automation, and OCR dependencies.

## Included in the merged starter

- Existing AI Video Studio project queue, media preparation, narration, transcription, clip extraction, FFmpeg assembly, preview and export.
- PowerShell MCP tools for Windows control, UI/browser automation, diagnostics and file management.
- A unified PySide6 Windows MCP page for server registration, authenticated tunnel start/stop, Doctor, dashboard, and DPAPI key storage.
- Manual-only startup: the MCP server and tunnel do not auto-start.

## Scene Builder MCP reference

The repository includes a catalogue of Scene Builder MCP tools, grouped by capability with their declared purposes and integration notes:

- [Scene Builder MCP Tools Reference](docs/SCENE_BUILDER_MCP_TOOLS.md)

This is a reference for migration/integration work; it does not claim that the Scene Builder engine has already been ported into the Python application.

## HyperFrames integration specification

The Python desktop architecture, verified upstream HyperFrames capabilities, HTML composition contract, CLI/SDK/Player/Studio/Engine/Producer integration, rendering formats, phased implementation plan and acceptance criteria are documented here:

- [HyperFrames Integration Specification](docs/HYPERFRAMES_INTEGRATION_SPEC.md)

The specification is based on the official [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) repository and records the upstream revision audited. **HyperFrames is an optional feature/module inside HyperFame Studio, not the foundation or mandatory engine for the whole app.** The existing AI Video Studio/FFmpeg workflow must continue to work when HyperFrames is disabled or unavailable. The HyperFrames module provides its own composition, animation, preview, validation and rendering workflow behind a dedicated adapter.

## Important boundary

The supplied starter archives do not contain the complete Scene Builder source tree or the HyperFrames upstream source. HyperFrames is not currently vendored or required to launch the base application. The current Python foundation is not yet a completed HyperFrames feature module or native timeline rewrite. Follow the integration specification and migration plan; do not replace the existing AI Video Studio/FFmpeg workflow with HyperFrames.

See `Core/README.md` inside the merged ZIP for setup, features, and security notes.
