# HyperFame Studio — Python Desktop Edition

HyperFame Studio is being developed as a modular Windows desktop application. Work is committed directly to `main`.

## Current source foundation

The initial Python application shell is now in the repository:

- PySide6 desktop entry point and module navigation.
- JSON settings storage.
- Feature registry primitives.
- Optional HyperFrames feature page and feature gate.
- HyperFrames CLI discovery and an allow-listed process adapter.
- HyperFrames project check, preview, render and stop controls.
- Windows launcher: `run.bat`.

See [Implementation Status](docs/IMPLEMENTATION_STATUS.md) for what is present and what is still pending.

## Run the current Python shell

Install Python and the base desktop dependency:

```powershell
python -m pip install -r requirements.txt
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

The current navigation pages for AI Video Studio, C Builder and PowerShell MCP are placeholders until their actual source code is added. They are not represented as completed ports.

## HyperFrames integration

The optional HyperFrames architecture and upstream capability map are documented in:

- [HyperFrames Integration Specification](docs/HYPERFRAMES_INTEGRATION_SPEC.md)

The integration targets the official [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) repository. HyperFrames is kept behind its own adapter and can be disabled or unavailable without blocking the rest of HyperFame. Its official source is not yet vendored into this repository.

## Scene Builder MCP reference

- [Scene Builder MCP Tools Reference](docs/SCENE_BUILDER_MCP_TOOLS.md)

This catalogue is a migration reference; it does not mean the Scene Builder engine has already been ported.

## Development constraint

The current work is source-only. No tests, builds or EXE packaging are being run in this phase.
