# HyperFame Studio — Implementation Status

This status reflects committed source files, not a test or build report.

## Approved product direction

The approved target is one HyperFame desktop application with one unified Studio workspace based on the original AI Video Studio production workflow. The target is specified in the Unified Studio and Embedded Browser Preview architecture document.

Key decisions:

- No separate user-facing AI Video Studio, C Builder, HyperFrames or GPU Worker applications/workspaces.
- No visible multitrack Timeline Editor. Internal timing models may remain for project and engine interoperability.
- One embedded browser preview inside the HyperFame window, showing the active project's actual composition/assets.
- One Studio render/export flow with engine adapters for the existing AI Video Studio/FFmpeg workflow, optional HyperFrames and remote GPU Worker.
- PowerShell MCP is a background automation service controlled only under Settings → Automation Control.
- HyperFame-Web remains an independent FastAPI product.

These are approved requirements, not claims that the UI refactor or browser preview is complete.

## Current source-code foundation

### Added
- Original AI Video Studio PySide6 production workspace embedded through an isolated host.
- Original AI Video Studio services and engines integrated as package-relative modules: Project Scanner, Ratio Studio, Edge TTS, Groq transcription, NFL clip extraction and FFmpeg rendering.
- Original PowerShell MCP FastMCP server, capability manifest and registered tool implementations integrated as a native subpackage.
- Original Windows MCP controls retained for Codex STDIO registration, DPAPI key management, tunnel Doctor, manual Start/Stop and dashboard access.
- MCP audit logging omits PowerShell command bodies and browser URL query strings to avoid recording secrets.
- Initial Python package under src/hyperfame.
- PySide6 desktop shell and module navigation.
- JSON settings store.
- Feature registry primitives.
- Optional HyperFrames feature gate.
- HyperFrames CLI discovery and allow-listed command adapter.
- HyperFrames project check, attached preview, configurable render and process-tree stop controls.
- Windows run.bat launcher.
- Versioned project creation, loading, path validation and atomic JSON persistence.
- Non-destructive media folder scanning with optional FFprobe metadata extraction.
- SRT and WebVTT transcript parsing with timestamped cues.
- Deterministic narration-to-media visual planning using transcript keywords, asset filenames and configurable image/video allocation. This is a local heuristic baseline, not an AI editorial model.
- Renderer-neutral timing/clip models with structural validation and project synchronization support.
- Initial PySide6 Projects, Media Library, Narration, Visual Plan and Timeline workspaces.
- Native C Builder workspace with background media cataloguing, keyword groups, narration/transcript and ordered manifest ingestion, scene planning, supporting-media inserts, caption/style metadata, editing operations and active native Concat JSON import/export.
- Add scanned assets to projects and place selected assets onto native project structures.
- Apply a generated visual plan to project data, replacing only prior plan-generated items.
- Official HyperFrames repository declared as an optional Git submodule pinned to 3a8ff7f672d9ccc7424709f274f2520235af7ee9.

### Not yet implemented / remaining gaps
- Final unified Studio refactor: current shell still exposes separate navigation destinations and the AI Studio host embeds the original complete workspace.
- Settings-only PowerShell MCP placement: current shell still exposes a separate PowerShell MCP navigation destination.
- Removal of the visible multitrack Timeline Editor and its sample-driven workspace.
- Embedded browser preview controller/panel for the active HyperFame project's real composition and local assets.
- Shared active-project context across Studio tools and render adapters.
- Unified render/export queue across existing AI Studio/FFmpeg, HyperFrames and remote GPU Worker adapters.
- Full parity with the original Scene Builder/Concat C Builder engine and production workflows; see the C Builder Port document.
- Full native HyperFame project editing and live preview integration.
- AI narration analysis and AI-assisted editorial planning (the current keyword planner is heuristic-only).

The original AI Video Studio and PowerShell MCP source snapshot is retained under Source/AI-Video-Studio/ and integrated under src/hyperfame/modules/ai_video_studio/. The pinned Scene Builder source remains the reference for completing the remaining C Builder parity work.

## C Builder scope

C Builder is integrated as an isolated module under src/hyperfame/modules/c_builder/ and loaded when its navigation page is selected. The target is to expose its scene/composition functionality inside the single Studio workspace, not as a separate application. It reuses HyperFame's project, media and timing models; it does not replace the main application shell or the separate GPU Worker.

## HyperFrames dependency policy

HyperFrames is optional. Its source is available as the vendor/HyperFrames Git submodule, pinned to a specific upstream commit; users do not need to initialize that submodule to launch the base app. The base HyperFame application must launch without the HyperFrames CLI, Node.js or its browser runtime. Enabling the engine activates its own dependency checks.

HyperFrames preview should be presented inside the shared Studio browser preview, not as a separate creative application or external browser window. See the HyperFrames engine integration document.

## PowerShell MCP placement

The current original MCP service and controls are retained. The target UI exposes them only under Settings → Automation Control. The server and tunnel remain manual-start; the MCP integration is not a creative workspace or rendering engine.

See the AI Video Studio + PowerShell MCP integration document.

## Workflow constraint

This implementation status is based on committed source inspection. It is not a statement that the current code has passed tests, packaging or production rendering verification. The unified Studio/browser-preview work must add and run focused tests for navigation policy, active project sharing, preview lifecycle/path security, MCP settings placement and render adapter preflight.


---

## Unified Studio + Browser Preview branch update

**Working branch:** `agent/unified-studio-browser-preview`  
**Status:** implementation in progress; Windows GUI acceptance is not yet verified.

### Implemented in this branch

- Replaced the twelve-destination shell with app-level Projects, Studio, Settings and Logs navigation.
- Added a shared `ProjectContext` for project open/create/save notifications and recent-project restoration.
- Reused the original AI Video Studio production pages as panels inside Studio rather than displaying its second navigation shell.
- Moved the original FFmpeg export panel into the unified engine selector.
- Moved PowerShell MCP controls to Settings → Automation Control, with an enable/disable control. The original manual server/tunnel controls and DPAPI-backed credential implementation are retained.
- Integrated C Builder against the shared project context. Its visible editing surface is a scene list and scene properties; internal timing/track data remains for engine interoperability.
- Added an embedded Qt WebEngine preview panel with play/pause, seek, fullscreen and refresh controls.
- Added an ephemeral loopback-only preview server. Native media is served through opaque project asset IDs; synchronized HyperFrames files are confined to the project's generated workspace; byte-range requests are supported for media seeking.
- Added preview modes for native scene compositions, synchronized official HyperFrames compositions and the latest available AI Video Studio FFmpeg output.
- Added a single Studio Render & Export engine selector for AI Video Studio/FFmpeg, optional HyperFrames and the remote GPU Worker.
- Bound HyperFrames and GPU Worker UI hosts to the shared active project.
- Kept the official HyperFrames submodule, original GPU Worker bundle/client implementation and independent website outside the scope of this UI refactor.

### Verification added

- Added desktop tests for loopback preview serving, asset allow-listing, path traversal rejection, media byte ranges, shared project persistence and navigation policy.
- Added a GitHub Actions desktop smoke workflow to compile the package and run those tests.

**Test status:** the workflow has been added, but no successful workflow run or Windows desktop launch is claimed in this status update. Check the branch's Actions results before treating these changes as verified.

### Remaining work

- Execute the desktop smoke workflow and resolve any failures.
- Run the application on Windows and validate Qt WebEngine deployment, actual playback, seek, fullscreen, project switching and preview shutdown.
- Capture screenshots from the real Windows application.
- Finish a common render-job queue contract across all engines, including consistent preflight/capability reporting, progress, cancellation, errors and output history. The current engine selector hosts the original engine-specific controls; it is not yet a fully unified job queue.
- Complete C Builder parity with the original Scene Builder/Concat workflows and validate all scene, caption, typography and media operations against real projects.
- Validate the official HyperFrames synchronized preview against its pinned upstream runtime.
- Test GPU Worker ZIP round-trip compatibility against the original source package and a live worker; the worker itself must remain unchanged.
- Verify base application startup on Windows with HyperFrames and the remote GPU Worker unavailable.

This branch update records code changes and newly added tests, not production readiness or completion of every acceptance criterion.
