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
