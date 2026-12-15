# HyperFrames engine integration

## Architecture

HyperFame keeps its native JSON project and renderer-neutral timeline as the
authoring source of truth. The optional integration converts that timeline into
an editable HTML composition understood by the official HyperFrames runtime.

- Upstream repository: https://github.com/heygen-com/hyperframes
- Submodule: `vendor/HyperFrames`
- Pinned upstream revision: `3a8ff7f672d9ccc7424709f274f2520235af7ee9`
- Native bridge: `src/hyperfame/integrations/hyperframes/`
- Generated workspace: `.hyperfame/hyperframes/`

The upstream renderer, browser capture, seekable animation runtime, audio mix
and encoding pipeline are not cloned or reimplemented in Python.

## Native project synchronization

Use **Sync Current HyperFame Project** on the HyperFrames page. The bridge:

1. Validates the native timeline and referenced asset IDs.
2. Copies only referenced source media into the private engine workspace.
3. Writes an upstream-compatible `index.html` composition with clip timing,
   track ordering, source in-points, playback rate, opacity and volume.
4. Writes `hyperfame-sync.json` with source provenance and pinned revision.
5. Records the workspace in native project metadata.

Original media is not moved, renamed or modified. The native timeline remains
renderer-neutral and can still be used when HyperFrames is disabled.

Supported native clip kinds are video, image, audio and basic text/overlay
clips. Unsupported or missing media references fail with a visible error
instead of silently dropping timeline content.

## CLI and lifecycle

The adapter discovers a configured executable, a PATH installation, or a
prepared upstream submodule CLI (Node.js plus the upstream CLI distribution).
It does not install Node packages or build the upstream project automatically.

The UI exposes project check, attached preview, render and process stop.
Windows process cancellation uses `taskkill /T` for the launched CLI tree.
The CLI command allowlist prevents arbitrary shell command execution.

## Render configuration

The UI passes supported upstream CLI options for output format, quality,
frame rate, worker count and browser-GPU policy. The upstream CLI remains
responsible for render planning, Chrome capture, FFmpeg encoding and output
format behavior.

## Optional dependency boundary

No HyperFrames package is imported during ordinary application startup.
HyperFrames is enabled only through its feature gate and the dedicated
integration package. A missing CLI or Node.js installation is reported by
the module and does not make the native project/timeline features unavailable.

## Development limits

This integration commit is source-only. Tests, builds and EXE packaging are
intentionally not run. The submodule pointer and upstream source are unchanged.
