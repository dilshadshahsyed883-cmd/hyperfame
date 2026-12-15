# HyperFame Studio — Implementation Status

## Current source-code foundation

This status reflects committed source files, not a test or build report.

### Added
- Initial Python package under `src/hyperfame`.
- PySide6 desktop shell and module navigation.
- JSON settings store.
- Feature registry primitives.
- Optional HyperFrames feature gate.
- HyperFrames CLI discovery and allow-listed command adapter.
- HyperFrames project check, preview, render and process-stop controls.
- Windows `run.bat` launcher.

### Not yet ported
- Original AI Video Studio implementation.
- Original PowerShell MCP implementation.
- Scene Builder C Builder engine and media-selection workflow.
- Full native HyperFame timeline/editor.
- AI narration analysis and editorial planning.

The original source archives are required to port these modules faithfully. Navigation placeholders must not be mistaken for completed features.

## HyperFrames dependency policy

HyperFrames is optional. The base HyperFame application must launch without the HyperFrames CLI, Node.js or its browser runtime. Enabling the module activates only its own feature page and dependency checks.

## Workflow constraint

This implementation phase is source-only. Tests, application builds and executable packaging are intentionally not run as part of these commits.
