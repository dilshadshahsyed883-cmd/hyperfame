# HyperFame Studio migration plan

## Stage 1 — merged Python foundation

Status: implemented in the separately delivered `HyperFame_Studio_Python_MCP_Merged.zip` bundle.

- Keep the existing AI Video Studio PySide6 desktop shell and production pipeline.
- Bring the PowerShell MCP server into the same Python application environment.
- Replace the separate Tkinter MCP control panel with a PySide6 Windows MCP page.
- Preserve manual Start/Stop behavior; do not auto-start the MCP server or authenticated tunnel.
- Preserve DPAPI key storage, Codex STDIO registration, tunnel Doctor, logs and dashboard access.
- Run Python compilation, MCP safe-operation tests and config-helper tests.

## Stage 2 — Scene Builder migration audit

- Import the actual Scene Builder repository/source snapshot and inventory its editor modules.
- Map project format, timeline model, tracks, clips, media assets, preview, audio, transitions, effects and export paths.
- Identify which components can remain as HyperFrames web compositions and which need Python/PySide6 wrappers.
- Add compatibility tests before replacing any existing implementation.

## Stage 3 — native desktop timeline and preview

- Implement a PySide6 timeline model and editor incrementally.
- Connect HyperFrames composition preview through a dedicated adapter rather than rewriting HyperFrames itself.
- Keep the existing rendering path available until the new path passes parity tests.
- Add multi-track editing, scrubbing, audio waveforms, keyframes, typography, transitions and project persistence in separate milestones.

## Stage 4 — rendering, packaging and regression

- Validate FFmpeg and GPU capability detection on the target Windows PC.
- Compare output timing, audio sync, resolution and frame rate against the existing application.
- Build a Windows executable and installer only after the desktop smoke tests pass.
- Run regression tests after each feature migration.

## Scope boundary

The two initial ZIPs contain AI Video Studio and PowerShell MCP. They do not contain the full Scene Builder source tree or HyperFrames upstream source, so Stage 2 requires those sources before a truthful feature-by-feature conversion can begin.