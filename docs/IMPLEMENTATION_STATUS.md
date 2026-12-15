# HyperFame Studio — Implementation Status

## Current source-code foundation

This status reflects committed source files, not a test or build report.

### Added
- Initial Python package under `src/hyperfame`.
- PySide6 desktop shell and module navigation.
- JSON settings store.
- Feature registry primitives.
- Optional HyperFrames feature gate.
- HyperFrames CLI discovery and allow-listed command adapter, including the prepared upstream submodule CLI path.
- Native timeline-to-HyperFrames HTML composition synchronization with staged media and a provenance manifest.
- HyperFrames project check, attached preview, configurable render and process-tree stop controls.
- Windows `run.bat` launcher.
- Versioned project creation, loading, path validation and atomic JSON persistence.
- Non-destructive media folder scanning with optional FFprobe metadata extraction.
- SRT and WebVTT transcript parsing with timestamped cues.
- Deterministic narration-to-media visual planning using transcript keywords, asset filenames and configurable image/video allocation. This is a local heuristic baseline, not an AI editorial model.
- Renderer-neutral timeline track and clip models with structural validation.
- Timeline operations for track/clip creation, frame snapping, move, trim, split and ripple delete.
- Initial PySide6 Projects, Media Library, Narration, Visual Plan and Timeline workspaces.
- Add scanned assets to projects and place selected assets onto native timeline tracks.
- Timeline UI actions for adding tracks, moving clips, trimming durations, splitting clips and removing clips.
- Apply a generated visual plan to the timeline, replacing only prior plan-generated clips.
- Official HyperFrames repository declared as an optional Git submodule pinned to `3a8ff7f672d9ccc7424709f274f2520235af7ee9`.

### Not yet ported
- Original AI Video Studio implementation.
- Original PowerShell MCP implementation.
- Scene Builder C Builder engine and media-selection workflow.
- Full native HyperFame timeline/editor.
- AI narration analysis and AI-assisted editorial planning (the current keyword planner is heuristic-only).

The original source archives are required to port AI Video Studio and PowerShell MCP faithfully. The complete Scene Builder source is required for a faithful C Builder migration. Their navigation pages remain placeholders and must not be mistaken for completed features.

## HyperFrames dependency policy

HyperFrames is optional. Its source is available as the `vendor/hyperframes` Git submodule, pinned to a specific upstream commit; users do not need to initialize that submodule to launch the base app. The base HyperFame application must launch without the HyperFrames CLI, Node.js or its browser runtime. Enabling the module activates only its own feature page and dependency checks.

## Workflow constraint

This implementation phase is source-only. Tests, application builds and executable packaging are intentionally not run as part of these commits.


See [HyperFrames engine integration](HYPERFRAMES_ENGINE.md) for native project conversion, CLI discovery and render lifecycle details.
