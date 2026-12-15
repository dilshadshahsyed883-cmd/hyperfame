# HyperFame Studio — Python Desktop Edition

HyperFame Studio is being developed as a modular Windows desktop application. Development proceeds in isolated feature branches so parallel module work stays separated.

## Current source foundation

The initial Python application shell is now in the repository:

- PySide6 desktop entry point and module navigation.
- JSON settings storage and feature registry primitives.
- Native project creation/open/save with versioned JSON metadata.
- Non-destructive media inventory with optional FFprobe metadata.
- SRT/WebVTT narration transcript import.
- Deterministic narration-to-media visual shortlist with configurable image/video mix.
- Add selected media assets to timeline tracks and apply generated visual plans to the native timeline.
- Timeline controls for adding tracks, moving, trimming, splitting and removing clips.
- Renderer-neutral multi-track timeline data model with move, trim, split, frame snapping and ripple-delete operations.
- Optional HyperFrames feature page and feature gate.
- HyperFrames CLI discovery and an allow-listed process adapter.
- HyperFrames project check, preview, render and stop controls.
- Windows launcher: `run.bat`.

The original AI Video Studio and PowerShell MCP are integrated as native packages. See [Implementation Status](docs/IMPLEMENTATION_STATUS.md) for current scope.

## Run the current Python shell

Install Python and the base desktop dependency:

```powershell
python -m pip install -r requirements.txt -r requirements-ai-video-studio.txt -r requirements-powershell-mcp.txt
```

Launch from the repository root:

```powershell
.\run.bat
```

Or run directly:

```powershell
$env:PYTHONPATH = "src"
python -m hyperfame
```

## Application modules

- **AI Video Studio:** existing video-production workflow to be imported from its source archive.
- **C Builder:** Scene Builder media selection and timeline workflow to be ported.
- **PowerShell MCP:** Windows automation server and its desktop controls to be integrated.
- **HyperFrames:** optional feature module. It is not required to launch HyperFame or use the base application workflow.

The AI Video Studio, C Builder and PowerShell MCP navigation pages remain placeholders until their original source code is added. They are not represented as completed ports.

## HyperFrames integration

The optional HyperFrames architecture and upstream capability map are documented in:

- [HyperFrames Integration Specification](docs/HYPERFRAMES_INTEGRATION_SPEC.md)

The official [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) repository is included as an optional Git submodule at `vendor/hyperframes`, pinned to upstream commit `3a8ff7f672d9ccc7424709f274f2520235af7ee9`. It is not required to launch the base app. Initialize it only when working on the HyperFrames module with `git submodule update --init --recursive`. The Python adapter can also target a separately installed HyperFrames CLI.

## Scene Builder MCP reference

- [Scene Builder MCP Tools Reference](docs/SCENE_BUILDER_MCP_TOOLS.md)

This catalogue is a migration reference; it does not mean the Scene Builder engine has already been ported.

## Development constraint

The current work is source-only. No tests, builds or EXE packaging are being run in this phase.
