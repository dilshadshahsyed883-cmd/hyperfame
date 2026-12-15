# HyperFame Studio — Implementation Status

This status reflects committed source files, not a test or build report.

## Current source-code foundation

### Added
- Original AI Video Studio PySide6 production workspace embedded through an isolated host.
- Original AI Video Studio services and engines integrated as package-relative modules: Project Scanner, Ratio Studio, Edge TTS, Groq transcription, NFL clip extraction and FFmpeg rendering.
- Original PowerShell MCP FastMCP server, capability manifest and registered tool implementations integrated as a native subpackage.
- Original Windows MCP controls retained for Codex STDIO registration, DPAPI key management, tunnel Doctor, manual Start/Stop and dashboard access.
- MCP audit logging omits PowerShell command bodies and browser URL query strings to avoid recording secrets.
- Initial Python package under `src/hyperfame`.
- PySide6 desktop shell and module navigation.
- JSON settings store.
- Feature registry primitives.
- Optional HyperFrames feature gate.
- HyperFrames CLI discovery and allow-listed command adapter.
- HyperFrames project check, attached preview, configurable render and process-tree stop controls.
- Windows `run.bat` launcher.
- Versioned project creation, loading, path validation and atomic JSON persistence.
- Non-destructive media folder scanning with optional FFprobe metadata extraction.
- SRT and WebVTT transcript parsing with timestamped cues.
- Deterministic narration-to-media visual planning using transcript keywords, asset filenames and configurable image/video allocation. This is a local heuristic baseline, not an AI editorial model.
- Renderer-neutral timeline track and clip models with structural validation.
- Timeline operations for track/clip creation, frame snapping, move, trim, split and ripple delete.
- Initial PySide6 Projects, Media Library, Narration, Visual Plan and Timeline workspaces.
- Native C Builder workspace with background media cataloguing, keyword groups, narration/transcript and ordered manifest ingestion, timeline generation, supporting-media inserts, caption/style metadata, timeline editing and active native Concat JSON import/export.
- Add scanned assets to projects and place selected assets onto native timeline tracks.
- Timeline UI actions for adding tracks, moving clips, trimming durations, splitting clips and removing clips.
- Apply a generated visual plan to the timeline, replacing only prior plan-generated clips.
- Official HyperFrames repository declared as an optional Git submodule pinned to `3a8ff7f672d9ccc7424709f274f2520235af7ee9`.

### Not yet ported
- Full parity with the original Scene Builder/Concat C Builder engine and production workflows; the current native port covers the subset documented in [C Builder Port](../modules/C_BUILDER_PORT.md).
- Full native HyperFame timeline/editor.
- AI narration analysis and AI-assisted editorial planning (the current keyword planner is heuristic-only).

The original AI Video Studio and PowerShell MCP source snapshot is retained under `source_import/AI_Video_Studio/` and integrated under `src/hyperfame/modules/ai_video_studio/`. The pinned Scene Builder source remains the reference for completing the remaining C Builder parity work.

## C Builder scope

C Builder is integrated as an isolated module under `src/hyperfame/modules/c_builder/` and loaded when its navigation page is selected. It reuses HyperFame's project, media and timeline models; it does not replace the main application shell or the separate GPU Worker. The implementation is a renderer-neutral editing workflow, not a video renderer. See [C Builder Port](../modules/C_BUILDER_PORT.md) for detailed supported features and explicit migration gaps.

## HyperFrames dependency policy

HyperFrames is optional. Its source is available as the `vendor/hyperframes` Git submodule, pinned to a specific upstream commit; users do not need to initialize that submodule to launch the base app. The base HyperFame application must launch without the HyperFrames CLI, Node.js or its browser runtime. Enabling the module activates only its own feature page and dependency checks.

See [HyperFrames engine integration](../integrations/HYPERFRAMES_ENGINE.md) for native project conversion, CLI discovery and render lifecycle details.

## Workflow constraint

This implementation phase is source-only. Tests, application builds and executable packaging are intentionally not run as part of these commits.
