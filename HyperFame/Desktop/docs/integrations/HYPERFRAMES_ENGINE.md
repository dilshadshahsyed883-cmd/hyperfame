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

## Alternative authoring mode: CLI / JSON

The **Segments** page has an authoring selector: **MCP** (existing default) or
**CLI / JSON**. It remembers the selection in application settings. Existing
MCP tools, server configuration, project format and rendering behavior remain
unchanged. Both modes use the same local HyperFrames CLI for preview and
rendering.

For CLI / JSON, ask your AI assistant to produce a JSON object containing a
HyperFrames nested composition. No AI API or MCP connection is required to
import an existing JSON document. The AI assistant itself is external; this
mode does not send prompts or API requests.

Example blueprint (timing is in seconds, dimensions are inherited from the
active Studio project):

```json
{
  "compositionId": "intro-title",
  "start": 2,
  "duration": 2,
  "html": "<template><div id=\"root\" data-composition-id=\"intro-title\"><div id=\"title\" class=\"clip\" data-start=\"0\" data-duration=\"2\" data-track-index=\"0\" style=\"display:grid;place-items:center;color:white;font-size:72px;font-family:Arial,sans-serif\">INTRODUCTION</div></div></template>"
}
```

Optional string fields: `css` and `javascript`. Use the project's existing
workspace assets (or prepare them separately); this JSON does not download
media or install packages, and it never accepts arbitrary CLI commands.
Only import compositions whose HTML, CSS and JavaScript you trust. Duplicate
IDs and invalid timing are refused; this workflow is for new compositions.

1. Open a project in Studio, then HyperFrames → Segments.
2. Select **CLI / JSON**, then **Import JSON** and confirm the trusted file.
3. Preview the imported segment using **Open in Chrome**.
4. Choose the segment and use **Render Selected**. The existing render
   queue, validation and timeline insertion handle the result.

For unattended authoring while the Studio project is not being edited, the
same importer is available directly from the Desktop source directory:

```powershell
$env:PYTHONPATH = "src"
python -m hyperfame.integrations.hyperframes.json_cli --project "C:\Projects\Demo" --json "C:\Projects\intro.json" --trust-composition
```

It returns JSON and an exit status. After importing, use the regular
HyperFrames preview/render pipeline; the importer itself does not render.

Multiple compositions can be imported in one operation: select several JSON
files in the file picker, or use one JSON array (or a JSON object with a
`segments` array). Each entry follows the single-composition schema. The
importer reports successful imports, existing IDs skipped without overwriting,
and invalid entries separately. The command-line `--json` option also accepts
multiple paths separated by spaces.
