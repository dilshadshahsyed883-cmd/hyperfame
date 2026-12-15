# HyperFame Studio — Implementation Status

This status reflects committed source files, not a test or build report.

## Approved product direction

The approved target is one HyperFame desktop application with one unified Studio workspace based on the original AI Video Studio production workflow. The target is specified in the Unified Studio and Embedded Browser Preview architecture document.

Key decisions:

- No separate user-facing AI Video Studio, C Builder, HyperFrames or GPU Worker applications/workspaces.
- HyperFame-owned native editing and keyframe animation are the default for ordinary projects; HyperFrames is optional and reserved for advanced HTML-based composition/animation workflows.
- No visible multitrack Timeline Editor. Internal timing models and selected-object keyframe controls may remain for editing and engine interoperability.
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

### Remaining gaps after the unified Studio branch work
- Windows GUI acceptance: launch the actual desktop application and verify Qt WebEngine deployment, embedded playback, seek, fullscreen, project switching and shutdown.
- Complete C Builder parity with the original Scene Builder/Concat workflow, including remaining caption, overlay, transition, typography and media-management edge cases.
- Render native C Builder keyframes in the FFmpeg renderer. Keyframes are currently stored and previewed natively; the original AI Video Studio FFmpeg renderer does not yet guarantee interpretation of all native timeline/keyframe properties.
- Complete engine-wide capability/preflight reporting. The original FFmpeg export now checks for narration, transcript and media artifacts and warns that it does not render C Builder timeline/keyframes; HyperFrames requires a current sync before preview/render; the GPU adapter and worker validation reject unsupported projects.
- The original FFmpeg RenderWorker cancellation is not currently exposed. Pipeline cancellation is supported; HyperFrames and remote GPU jobs expose cancellation through their respective adapters.
- HyperFrames render progress is currently based on upstream process output and completion state; a normalized percentage is shown only when upstream reports a measurable value.
- A dedicated CI job now initializes only the original Scene Builder source submodule and tests the original Concat pack/restore ZIP round-trip. A live remote GPU Worker upload/render/download cycle remains to be verified without changing the worker implementation.
- Add granular MCP capability permission controls beyond the existing approval policy and allowlisted workflows.
- Test base application startup with HyperFrames and the remote GPU Worker unavailable.
- Retrieve and inspect the actual Windows application screenshot artifact after the Windows job passes.
- AI narration analysis and AI-assisted editorial planning remain future work; the current keyword planner is heuristic-only.

The original AI Video Studio and PowerShell MCP source snapshot is retained under Source/AI-Video-Studio/ and integrated under src/hyperfame/modules/ai_video_studio/. The pinned Scene Builder source remains the reference for completing the remaining C Builder parity work.

## C Builder scope

C Builder is integrated as an isolated module under src/hyperfame/modules/c_builder/ and loaded when its navigation page is selected. The target is to expose its scene/composition functionality inside the single Studio workspace, not as a separate application. It reuses HyperFame's project, media and timing models; it does not replace the main application shell or the separate GPU Worker.

## HyperFrames dependency policy

HyperFrames is optional and is not the default editing or animation system. HyperFame's own native editor and keyframe model handle ordinary projects. HyperFrames is reserved for users who explicitly choose its advanced HTML composition/animation capabilities. Its source is available as the vendor/HyperFrames Git submodule, pinned to a specific upstream commit; users do not need to initialize that submodule to launch or use the native editor. The base HyperFame application must launch without the HyperFrames CLI, Node.js or its browser runtime. Enabling the engine activates its own dependency checks.

HyperFrames preview should be presented inside the shared Studio browser preview, not as a separate creative application or external browser window. See the HyperFrames engine integration document.

## PowerShell MCP placement

The current original MCP service and controls are retained. The target UI exposes them only under Settings → Automation Control. The server and tunnel remain manual-start; the MCP integration is not a creative workspace or rendering engine.

See the AI Video Studio + PowerShell MCP integration document.

## Workflow constraint

This implementation status is based on committed source inspection. It is not a statement that the current code has passed tests, packaging or production rendering verification. The unified Studio/browser-preview work must add and run focused tests for navigation policy, active project sharing, preview lifecycle/path security, MCP settings placement and render adapter preflight.


---

## Unified Studio + Browser Preview branch implementation update

**Working branch:** `agent/unified-studio-browser-preview`  
**Status:** implementation in progress; the Windows GUI acceptance criteria are not yet verified.

### Implemented in this branch

- Replaced the separate creative destinations with Projects, Studio, Settings and Logs at the application level.
- Added one shared `ProjectContext` for project creation/opening, recent-project restoration and change notifications.
- Embedded the original AI Video Studio workflow as production panels in the unified Studio instead of showing a second application window.
- Connected the original AI Video Studio project setup/save workflow to the shared project metadata and refreshed preview after FFmpeg output.
- Integrated C Builder with the shared project. Its visible editor uses a scene list, scene ordering, scene properties and a selected-scene Motion & Keyframes panel; no multitrack editor is exposed.
- Added a renderer-neutral keyframe model with validation and linear, hold, ease-in, ease-out and ease-in-out interpolation.
- Added native browser-preview interpolation for position X/Y, scale X/Y, rotation, opacity and audio volume.
- Added an embedded Qt WebEngine panel with native scene playback/seek/fullscreen/refresh controls and FFmpeg rendered-output playback.
- Native preview assets are served by opaque project asset IDs from a loopback-only server with range support and path restrictions.
- Official HyperFrames preview now runs through the pinned upstream CLI using `preview --foreground --no-open --json`; its returned loopback Studio URL is loaded in the embedded browser. Generated composition HTML is not misrepresented as the official runtime.
- HyperFrames preview synchronization includes a native-project fingerprint so stale synchronized output is not selected; the generated workspace is checked against symlink/path escapes.
- Added one Studio Render & Export engine selector for the original AI Video Studio/FFmpeg workflow, optional HyperFrames and remote GPU Worker.
- Added a persistent renderer-neutral job registry and Unified Render Queue panel for FFmpeg, HyperFrames and remote GPU jobs. Progress is shown where exposed; status, errors and output paths are retained. Pipeline, HyperFrames and GPU jobs can be cancelled; the original FFmpeg render worker does not expose cancellation.
- Added FFmpeg production-artifact preflight and per-engine capability guidance. The original AI Video Studio renderer explicitly warns that it does not render C Builder native timeline/keyframe data.
- Bound prepared GPU ZIPs to the active project's renderer-input fingerprint; switching or editing projects disables stale bundle validation/upload.
- Moved PowerShell MCP controls into Settings → Automation Control. MCP/tunnel startup remains manual; disabling the integration stops the tunnel. Existing DPAPI credential protection is retained.
- Bound HyperFrames and GPU Worker UI hosts to the shared active project.
- The original GPU Worker bundle/client and independent website were not rewritten.

### Verification

- Added a Linux desktop smoke workflow and a dedicated original Concat pack/restore round-trip job. The latest completed run for commit `43a29f8` passed: desktop suite **23 passed, 1 skipped**; original Concat ZIP round-trip **1 passed**.
- Added a Windows startup job to the same desktop workflow. It tests the actual unified shell with optional engines unavailable and uploads a real application screenshot artifact. Its first run is still pending.
- Added tests for shared project persistence, loopback preview asset access/range requests/path traversal, rendered-output preview, HyperFrames sync freshness, no-open CLI arguments, native keyframe interpolation and navigation/editor boundaries.
**Not yet verified:** the new Windows startup job, Qt WebEngine playback/fullscreen on Windows, and live rendering against a deployed GPU Worker. The Linux startup smoke test now confirms the unified shell and original AI Video Studio host load when optional HyperFrames/GPU engines are unavailable.

### Remaining work
- Implement and test the native FFmpeg export path so exported videos interpret the native keyframe data; the current original AI Video Studio renderer does not yet guarantee this.
- Complete engine-wide capability/preflight reporting and make unsupported native properties explicit before each render. FFmpeg artifact preflight, HyperFrames sync freshness and GPU bundle validation are implemented; broader native-feature compatibility reporting remains.
- Finish C Builder parity for transitions, overlays, typography, captions, trimming and duration controls while keeping the UI scene/object-oriented.
- Add granular MCP capability permission controls; the current Settings panel reports the prompt-approval default and existing allowlisted workflow/security behavior.
- Validate the official HyperFrames Studio preview against the pinned upstream runtime on Windows.
- A dedicated CI job now verifies the original Concat ZIP pack/restore round-trip. Validate the live remote GPU Worker upload/render/download flow without modifying the worker.
- Run the new Windows startup job with optional HyperFrames and remote GPU Worker unavailable.
- Capture screenshots from the actual Windows application after GUI validation.
- Project edit notifications are now separate from project switches. C Builder keeps its media/narration state on saves, and stale background media scans are discarded after project changes.

This branch update records implementation and automated checks, not production readiness or completion of all acceptance criteria.
