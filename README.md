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
- Native timeline synchronization into an editable official HyperFrames HTML composition.
- Configurable HyperFrames render controls, preview and process-tree stop management.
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

## Desktop UI shell

The modular PySide6 interface provides twelve destinations: Home, Projects, AI Video Studio, C Builder, HyperFrames, PowerShell MCP, Media Library, Narration & Script, Timeline Editor, Render & Export, Settings and Logs. It uses a centralized dark theme, reusable components, and a shared local preview/timeline workspace. C Builder and HyperFrames have isolated native workspaces; other shell pages may still use sample/local-only interactions where backend wiring is not yet implemented.

The AI Video Studio and PowerShell MCP destinations embed the already-integrated original production workspace and Windows MCP controls. The HyperFrames destination hosts its isolated official-engine workflow; the engine starts only when explicitly launched from that page. The MCP server and authenticated tunnel retain manual start/stop behavior; the UI does not auto-start them. The Render & Export destination also includes a Scene Builder GPU Worker tab for original-format ZIP preparation, worker validation, resumable upload, job management and MP4 download.

## Application modules

- **AI Video Studio:** original PySide6 production workflow, engines, pipeline and settings, embedded in the new shell.
- **PowerShell MCP:** original Windows automation MCP server and manual control panel, embedded in the AI Video Studio workspace.
- **C Builder:** native PySide6 narration-led media catalogue and timeline-generation workspace, including transcript/manifest ingestion, supporting inserts, caption metadata, timeline editing and a partial native Concat JSON bridge. See [C Builder Port](docs/C_BUILDER_PORT.md) for supported workflows and remaining gaps.
- **HyperFrames:** optional official rendering engine with native project synchronization, staged media, configurable rendering, preview and process controls. It is not required to launch the base application.
- **GPU Worker:** optional remote integration with the original Scene Builder CUDA/NVENC worker. HyperFame converts supported projects and uses the pinned original ZIP packager; the GPU runtime remains deployed separately. See [GPU Worker Integration](docs/GPU_WORKER_INTEGRATION.md).

## HyperFrames integration

The optional HyperFrames architecture and upstream capability map are documented in:

- [HyperFrames Integration Specification](docs/HYPERFRAMES_INTEGRATION_SPEC.md)
- [HyperFrames Engine Integration](docs/HYPERFRAMES_ENGINE.md)

The official [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) repository is included as an optional Git submodule at `vendor/hyperframes`, pinned to upstream commit `3a8ff7f672d9ccc7424709f274f2520235af7ee9`. The original Scene Builder source is also pinned at `vendor/scenebuilder` for its unchanged Concat project ZIP packager. Neither submodule is required to launch the base app. Initialize them when needed with `git submodule update --init --recursive`. The Python HyperFrames adapter can also target a separately installed HyperFrames CLI.

## Scene Builder MCP reference

- [Scene Builder MCP Tools Reference](docs/SCENE_BUILDER_MCP_TOOLS.md)

This catalogue is a migration reference. The C Builder module is a partial native port; it does not imply that the separate GPU renderer, web application or MCP tools have been ported into the desktop engine.

## Development constraint

The current work is source-only. No tests, builds or EXE packaging are being run in this phase.
