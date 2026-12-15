# HyperFame Studio migration plan

## Stage 1 — merged Python foundation

Status: Python application shell and shared project/media/narration/timeline foundations are committed. The uploaded AI Video Studio source snapshot is present under `Source/AI-Video-Studio/` and integrated as a native package under `src/hyperfame/modules/ai_video_studio/`. The original PowerShell MCP server and its manual controls are retained.

- Keep the existing AI Video Studio PySide6 desktop shell and production pipeline.
- Bring the PowerShell MCP server into the same Python application environment.
- Replace the separate Tkinter MCP control panel with a PySide6 Windows MCP page.
- Preserve manual Start/Stop behavior; do not auto-start the MCP server or authenticated tunnel.
- Preserve DPAPI key storage, Codex STDIO registration, tunnel Doctor, logs and dashboard access.
- Preserve a source-only development cadence until the user requests testing or builds.

## Stage 2 — source import and Scene Builder migration audit

- Import the original AI Video Studio and PowerShell MCP source archives without replacing the current foundation.
- Resolve their dependency overlap and preserve manual MCP/tunnel startup.
- Import the actual Scene Builder repository/source snapshot and inventory its editor modules.
- Map project format, timeline model, tracks, clips, media assets, preview, audio, transitions, effects and export paths.
- Identify which components can remain as HyperFrames web compositions and which need Python/PySide6 wrappers.
- Add compatibility tests before replacing any existing implementation.

## Stage 3 — native desktop timeline and preview

- Extend the committed renderer-neutral timeline model into a PySide6 timeline editor incrementally.
- Connect HyperFrames composition preview through a dedicated adapter rather than rewriting HyperFrames itself.
- Keep the existing rendering path available until the new path passes parity tests.
- Add multi-track editing, scrubbing, audio waveforms, keyframes, typography, transitions and project persistence in separate milestones.

## Stage 4 — rendering, packaging and regression

- Validate FFmpeg and GPU capability detection on the target Windows PC.
- Compare output timing, audio sync, resolution and frame rate against the existing application.
- Build a Windows executable and installer only after the desktop smoke tests pass.
- Run regression tests after each feature migration.

## Repository organization

The canonical repository layout and compatibility rules are documented in [the repository README](../../../../README.md) and [the documentation index](../README.md).

- Desktop Python dependencies and compatibility requirement files live under `HyperFame/Desktop/requirements/` and `HyperFame/Desktop/`.
- Desktop application code remains under `HyperFame/Desktop/src/hyperfame/`.
- The independent FastAPI website remains isolated under `HyperFame/HyperFame-Web/`.
- Imported source snapshots remain under `Source/`.
- The optional HyperFrames submodule remains under `HyperFame/Desktop/vendor/HyperFrames`; the original Scene Builder source submodule remains under `Source/Scene-Builder`.
- GPU Worker protocols and accepted ZIP format are not changed by repository organization.

## Scope boundary

The original AI Video Studio and PowerShell MCP source snapshot is already committed and integrated. The full Scene Builder source tree is separately required for C Builder parity. The official HyperFrames repository is an optional, pinned Git submodule at `HyperFame/Desktop/vendor/HyperFrames`; it is not a prerequisite for the base app.
