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

### Not yet implemented / remaining gaps
- Final unified Studio refactor: current shell still exposes separate navigation destinations and the AI Studio host embeds the original complete workspace.
- Settings-only PowerShell MCP placement: current shell still exposes a separate PowerShell MCP navigation destination.
- Removal of the visible multitrack Timeline Editor and its sample-driven workspace.
- Embedded browser preview controller/panel for the active HyperFame project's real composition and local assets.
- Shared active-project context across Studio tools and render adapters.
- Unified render/export queue across existing AI Studio/FFmpeg, HyperFrames and remote GPU Worker adapters.
- Full parity with the original Scene Builder/Concat C Builder engine and production workflows; see the C Builder Port document.
- Complete native simple-editing workflow and selected-object keyframe editor (position, scale, rotation, opacity, interpolation and easing); the existing timing models are only a foundation, not proof that this editor is implemented.
- Live preview integration for native project edits and keyframe animation.
- AI narration analysis and AI-assisted editorial planning (the current keyword planner is heuristic-only).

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

> The baseline gap list above predates this branch implementation update; the implementation and remaining-work details below are the current status.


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

- Linux desktop smoke: **23 passed, 1 skipped**. Original Concat ZIP pack/restore round-trip: **1 passed**.
- Windows startup: **2 passed** on `windows-latest`, with optional HyperFrames and GPU Worker unavailable. The actual unified window launched and the screenshot artifact was uploaded and inspected. Workflow run: `49660712698`; artifact: `16936638026`.
- Added tests for shared project persistence, loopback preview asset access/range requests/path traversal, rendered-output preview, HyperFrames sync freshness, no-open CLI arguments, native keyframe interpolation and navigation/editor boundaries.
**Not yet verified:** actual project playback, seek and fullscreen through Qt WebEngine on Windows; a live HyperFrames render; and live rendering against a deployed GPU Worker. Linux and Windows startup smoke tests both confirm the unified shell loads with optional rendering engines unavailable.

### Remaining work
- Implement and test the native FFmpeg export path so exported videos interpret the native keyframe data; the current original AI Video Studio renderer does not yet guarantee this.
- Complete engine-wide capability/preflight reporting and make unsupported native properties explicit before each render. FFmpeg artifact preflight, HyperFrames sync freshness and GPU bundle validation are implemented; broader native-feature compatibility reporting remains.
- Finish C Builder parity for transitions, overlays, trimming and duration controls while keeping the UI scene/object-oriented. Typography and caption editing now use the shared Creative Assets workflows; native FFmpeg text layers are rasterized through Qt for rounded backgrounds and automatic wrapping.
- Add granular MCP capability permission controls; the current Settings panel reports the prompt-approval default and existing allowlisted workflow/security behavior.
- Validate the official HyperFrames Studio preview against the pinned upstream runtime on Windows, including playback, seek and fullscreen.
- A dedicated CI job now verifies the original Concat ZIP pack/restore round-trip. Validate the live remote GPU Worker upload/render/download flow without modifying the worker.
- Windows startup with optional engines unavailable and screenshot capture are verified; full embedded preview playback remains pending.
- Project edit notifications are now separate from project switches. C Builder keeps its media/narration state on saves, and stale background media scans are discarded after project changes.

This branch update records implementation and automated checks, not production readiness or completion of all acceptance criteria.




## Creative Assets — Issue #9

### Added on \`agent/creative-assets\`
- Source-backed Creative Assets catalogue with enforced counts for 56 sound effects, 37 font families / 52 font files / 37 licenses, 32 general text presets, 9 GPU caption presets, 21 filter looks, 10 LUTs and 56 transparent overlays.
- SHA-256 asset manifest generation, including synthesized WAV hashes and license/source metadata.
- Offline SFX browser, deterministic upstream waveform synthesis, persistent favorites, user WAV Mine library and project-owned sound copies.
- Render-only transition-SFX manifest projection with reserved ID and project-local cache validation; source project data is not mutated during projection.
- Bundled font installation with the upstream Inter/Hanken/Noto script fallback stack; custom TTF/OTF fonts are supported for local preview and project-local native FFmpeg rendering, while remote GPU preflight rejects non-portable custom fonts.
- General text preset import/title creation, nine GPU caption styles, staged non-destructive SRT preview, SRT/word-timing export, GPU caption request/artifact validation, custom caption preset CRUD and apply-to-selected/all actions.
- C Builder embeds the source-backed Creative Assets panel for its font library, title presets, caption presets, custom fonts and SRT workflows; its typography inspector now exposes weight, italic, alignment, stroke, shadow, background, opacity, spacing, line height, width and entrance/exit animation presets.
- Native FFmpeg text rendering resolves project-owned font faces by family, weight and italic style. Transparent Qt-rendered overlays provide word wrapping, explicit line breaks, rounded text backgrounds, background alpha/padding, outline, shadow, alignment, opacity, letter spacing and line height while preserving clip keyframes and transforms.
- Native non-destructive Adjust + LUT grading stages, independent LUT intensity, selective clear that preserves manual effects, and a separate read-only view of the 21 source filter looks.
- Project-owned PNG overlays on a dedicated top video track.
- Shared project undo/redo support for Creative Assets edits and regression tests.

### Remaining issue #9 limitations
- The four combined preset labels (Cinematic, Sports Vibrant, Dark Documentary and Natural HD) are known, but their exact LUT/filter recipes are not present in the pinned source files. They are listed but Apply remains disabled until the exact values are supplied.
- Browser preview does not emulate the GPU Adjust/LUT renderer; final render remains authoritative.
- Remote GPU rendering rejects user-installed custom fonts that are not portable; local preview and project-local native FFmpeg rendering can use project-installed TTF/OTF files.
- Remote asset shelves are optional and are not required for offline operation.
- Regression tests have been added; execution status is pending CI.

## Sectioned narration background integration

- The existing Edge TTS engine now generates script sections as independent MP3 files on the production background worker.
- Script markers such as `[[CLIP_INSERT:S1C2;GAP_MS=1000]]` attach a supporting-clip ID and an audio gap to the preceding narration section.
- Section generation supports bounded parallelism, per-section progress, cancellation, and atomic manifest updates.
- FFmpeg assembles the original MP3 section streams and generated silence with audio stream copy into the existing `Narration/narration.mp3` output path.
- Groq transcription runs sequentially per section, saves timestamped section JSON, and rebuilds `Analysis/transcript.json` using measured MP3 timeline offsets. The Production Queue now includes a background Retry Failed Transcripts control that preserves narration audio and valid transcripts.
- The current unified Production Queue continues to monitor the parent production job and receives section-level progress through the existing worker signals.
- Runtime settings can be supplied in the legacy project configuration under `narration_settings`: `rate`, `pitch`, `volume`, `default_gap_ms`, and `parallel_sections`. Defaults are 0, 0, 0, 1000 ms, and 3 sections.
- This is a source integration update. No Windows GUI acceptance or live Edge TTS/Groq/FFmpeg run is claimed here.

## Sectioned narration recovery controls

- Added a **Retry Failed Transcripts** action to the Production Queue. It uses the selected queued project, or the active project when no queue row is selected.
- Recovery runs on a dedicated Qt background worker. Progress and cancellation are visible in the Production Queue; the job is also recorded in the persistent Unified Render Queue as a Groq job.
- Only missing or invalid section transcript files are sent to Groq. Valid transcript JSON and all generated narration audio are reused.
- Cancellation is cooperative: it is checked between sections and immediately after each in-flight Groq request returns.
- Four additional tools are registered in the existing PowerShell MCP server:
  - `hyperfame_narration_sections_status` — inspect section audio, transcript status and clip insertion metadata.
  - `hyperfame_narration_retry_failed_transcripts` — start transcript recovery in the background.
  - `hyperfame_narration_transcription_job_status` — poll status, progress events and result paths.
  - `hyperfame_narration_cancel_transcription_job` — request cancellation.
- MCP jobs are held in server memory for the current MCP process. The Groq API key is read from HyperFame's existing encrypted settings and is never passed as an MCP argument or written to the job record.
- No automatic MCP tunnel startup was added; existing Settings → Automation Control and explicit connection controls remain unchanged.
- Source integration only. No test suite, package build, live Groq request or Windows GUI acceptance run is claimed.



## Timeline Planner JSON and three-stage Studio update

**Committed on main:** implementation added for the simplified three-stage workflow and JSON-driven Timeline Planner.

### Added
- Studio now has three primary tabs: Timeline Planner, Preview, and Export & Queue.
- Production Tools and Creative Assets are retained as supporting tabs inside the Planner stage; HyperFrames and GPU Worker remain renderer choices inside Export & Queue.
- Added the versioned `hyperfame.timeline` JSON interchange module at `src/hyperfame/core/timeline_json.py`.
- Timeline JSON can be imported, created from an empty native model, and exported as a portable file.
- Canonical JSON serializes the native renderer-neutral timeline tracks and clips. The compact scene-list form is accepted and converted to native clips.
- Media references are validated against the active project's media inventory before import. Source files are never copied or moved by timeline JSON import/export.
- The Timeline Planner now displays visual scene cards and keeps the existing native scene inspector/edit actions connected to the shared project model.
- Added configurable automatic requirements for visual scenes, narration and duration bounds/tolerance.
- Added four manual approval checks: story flow, visual relevance, narration/captions and final review.
- Manual approvals are fingerprinted against relevant project content and reset when that content changes.
- Added the detailed contract in `docs/modules/TIMELINE_JSON_SCHEMA.md`.

### Boundaries / not claimed
- The canonical timeline remains the active project's JSON timeline object; the standalone JSON file is an import/export representation, not a parallel editing database.
- Visual cards currently represent visual clips; audio, captions and overlays remain in the same native timeline JSON and are edited through their existing project tools.
- This is a source-code update. No Windows GUI acceptance, package build, executable packaging or production-render verification is claimed in this update.

- The Timeline Planner is the default landing view inside Studio. The C Builder media scan now persists the complete scanned asset inventory in the active project so timeline JSON can resolve stable asset IDs before media is placed on scenes.
