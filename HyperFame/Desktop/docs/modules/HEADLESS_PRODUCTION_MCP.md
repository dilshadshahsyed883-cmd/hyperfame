# HyperFame Headless Production MCP

## Goal

Provide headless production editing through HyperFame's existing project and
timeline model. This module does not import PySide6, create a GUI, or introduce
a second timeline format.

- Integration package: `src/hyperfame/modules/headless_production/`
- Core model: `hyperfame.core.timeline.TimelineDocument`
- Persistence: Agent 1's shared `ProjectService` and `RevisionService`
- Source semantics: Scene Builder `upstream/src/crates/concat-mcp/`
- Integration hook: `register_tools(registry, services)`

## Registration contract

The integration follows Agent 1's shared MCP contract:

```python
registry.register(name, description, handler, input_schema)
```

The handler receives one argument dictionary and returns JSON-compatible
content. The module uses Agent 1's shared `projects`, `workspace`, and
`revisions` services for authorized project access, persistence and
optimistic concurrency. It returns the names actually registered and appends
them to the shared capability list. It does not modify Agent 1's registry
implementation. The hook is wired into `headless_mcp.server.create_registry()` immediately
after Agent 1's core registration. The shared stdio server exposes 109 unique tools: 30 core tools, 33 available headless-engine tools, and these 46 production tools. Both modules use
the same registry, project sessions, workspace authorization and revision
service; there is no second MCP server or project store.

## Tool inventory — 46 assigned tools

### Timeline, clips and native editing (30)

1. `timeline_read`
2. `clips_select`
3. `timeline_validate`
4. `batch_edit`
5. `edit_apply`
6. `edit_undo`
7. `edit_redo`
8. `clip_add`
9. `clips_add_sequence`
10. `clip_trim`
11. `clips_split`
12. `clips_move`
13. `clips_remove`
14. `clip_update`
15. `clip_mask`
16. `compositing_inspect`
17. `framing_plan`
18. `mask_geometry`
19. `clip_stabilize`
20. `clip_frame`
21. `timeline_background`
22. `clip_transform`
23. `clip_speed`
24. `title_add`
25. `captions_add`
26. `keyframe_set`
27. `keyframe_clear`
28. `effect_layer_add`
29. `effect_key_set`
30. `track_add`

### Presets, templates, overlays, effects (11)

31. `preset_catalogue`
32. `smart_template_library`
33. `caption_preset_library`
34. `overlay_preset_library`
35. `overlay_gradient_edit`
36. `overlay_asset_prepare`
37. `sfx_library`
38. `caption_configure`
39. `effects_list`
40. `template_list`
41. `template_instantiate`

### C Builder Headless (2)

42. `c_builder_headless_inspect`
43. `c_builder_headless_generate`

### Analysis and editing plans (3)

44. `editing_quality`
45. `text_placement_plan`
46. `recipe_plan`

## Batch-only operations

These are operation values inside `batch_edit.operations`, not additional
standalone Headless tools:

- `bulk_animation`
- `bulk_transition`
- `bulk_effects`
- `bulk_adjustment`
- `bulk_color_grade`
- `bulk_canvas`

Their provider hooks receive the operation and the in-memory candidate project
and timeline. They must not persist independently; the batch service commits
once after every operation validates.

The `batch_edit` tool accepts a `bulk_color_grade` operation. For example:

```json
{
  "action": "bulk_color_grade",
  "mode": "apply",
  "clipIds": ["<clip-id>"],
  "presetId": "concat.adjust",
  "settings": {
    "temperature": 5600,
    "tint": 8,
    "saturation": 18,
    "exposure": 0.5,
    "contrast": 12,
    "luma.0.x": 0,
    "luma.0.y": 0,
    "luma.1.x": 1,
    "luma.1.y": 1
  }
}
```

Use `mode: "reset"` to remove all adjustment, curve and cinematic LUT effects
from the targeted clips, or `mode: "remove"` with a `presetId` to remove one
effect. Run the normal `batch_edit` dry-run first, then commit with its
`candidateRevision`.
## Current implementation boundary

Implemented in the first integration slice:

- Native timeline read, clip selection and structural validation.
- Native clip and track creation, movement, trimming, splitting, removal and
  property updates.
- Titles, captions, transforms, masks, speed, keyframes, effect layers and
  timeline background metadata.
- Compositing-stack inspection, basic framing calculation, mask geometry,
  structural quality report and protected-region title placement.
- Atomic batch dry-run and commit with expected revision plus candidate
  revision checks.
- File lock, atomic project persistence, rollback-by-candidate-copy, and
  persisted undo/redo snapshots.
- A module-level `register_tools(registry, services)` hook. It registers all
  46 assigned tool names; no placeholder handlers are advertised.
- A native read-only `effects_list` provider with imported package parameter
  metadata and a separate GPU-verification flag.
- Native `template_list` and `template_instantiate` providers for version-1
  Concat template bundles stored in the per-user HyperFame Templates folder.
  Instantiation validates every placeholder, copies bundled media/fonts and
  supplied slot files, converts through HyperFame's existing Concat bridge,
  creates a fresh native project ID and never starts a render.
- Nested compound clip groups in native project metadata, including membership
  validation, group move, retime, update, ungroup and group-scoped removal.
  These remain `batch_edit.operations` commands, not extra standalone tools.
- Deterministic generated IDs for batch dry-run/commit, so the candidate revision
  from dry-run matches the committed project revision.

The local catalogue and library tools now use native Python implementations:
caption presets, smart editing recipes, overlay preset/collection management,
CC0 overlay asset materialization, generated SFX preparation/favourites and
caption configuration. These use HyperFame's project model and per-user
application-data library; they do not require Scene Builder to be installed.
All 56 CC0 overlay PNGs are bundled and the complete 56-item overlay metadata
catalogue is exposed. All 50 upstream SFX WAV files are bundled; SHA-256 is
validated when an asset is prepared. Six additional local SFX are synthesized
as PCM WAV. The effect catalogue exposes all 201 upstream effect entries:
35 full TOML manifests plus 166 normalized metadata records, alongside ten
embedded cinematic LUT records. It reports catalogue completeness and does
not claim GPU verification.

The current framing and quality helpers are structural calculations only.
They do not claim perceptual analysis, preview verification, stabilization
rendering, or GPU verification. Clip stabilization stores a renderer-neutral
request; it does not process pixels.

All 46 assigned Agent 2 tool names are registered in the shared 109-tool MCP
server (30 core tools, 33 available headless-engine tools and 46 production tools).
Template bundles use the existing Concat-to-HyperFame bridge and are kept in
the per-user `Templates` library; unsupported or malformed bundles are
skipped by discovery and rejected during instantiation.

Batch-only operations implemented natively include explicit `bulk_adjustment`
(`set`, `canvas`, `fit`, `fill`), `bulk_canvas` (`apply`, `remove`),
`bulk_effects` (explicit `concat.*` preset apply/remove), and
`bulk_transition` (explicit `concat.*` preset apply/remove at an adjacent
cut). Basic motion indices 6–8 and 37–44 are translated into native keyframes,
including explicit in/out phases.
Random/favorites, particle catalogues, smart/unified motion and other catalogue
selection modes still require the upstream providers. Canvas preset settings
are preserved as editable native metadata; pixel-level rendering is not
claimed.
`bulk_color_grade` applies the manifest-backed `concat.adjust`, `concat.curves`
or cinematic `concat.lut-*` controls to explicit image/video clip targets in
the same revision-bound batch transaction. It validates numeric ranges from
the bundled effect definitions, supports curve coordinates as flat keys
(`luma.0.x`, `luma.0.y`, `luma.1.x`, `luma.1.y`; likewise `red`, `green`
and `blue`), merges partial slider changes with the existing effect settings,
and supports `remove` or `reset`. The native browser preview reports these
effects as pending; this operation does not claim pixel-level preview or GPU
render verification.

### C Builder Headless implementation

The two C Builder tools now have a native Python adapter in
`headless_production/c_builder.py`:

- Reuses `scan_media_folder`, the C Builder manifest loader, narration parser,
  existing keyword planner, Concat bridge and HyperFame project model.
- Supports the legacy `Narration/<story>.mp3` plus matching JSON sidecar layout.
- Supports version-1 `concat.cbuilder.project` manifests in the project root,
  including ordered narration sections and supporting placements.
- Produces stable source-compatible `asset-<24 hex>` IDs bound to canonical path,
  media kind, size and modification timestamp.
- Returns paged media inventory and narration cues plus a native Concat
  `timelineTemplate`.
- Validates revision, source inventory identity, unique media/track/clip IDs,
  media references, source ranges, exact declared asset usage and complete
  narration continuity before import.
- Imports the validated document into a native HyperFame project through the
  existing Concat bridge. It does not launch the GUI or render/export.
- Archives used visual sources only. Main Clips and Supporting clips preserve
  their own `used/` folder layout; other visual sources use the project-root
  `used/` folder. Destinations are collision-safe.
- Uses an atomic journal and project backup to roll back interrupted media
  moves; inspection attempts recovery before returning a new inventory.

Known C Builder gaps: full upstream Rust `ProjectPackage` semantics are not yet
ported. The adapter supports ordered sections and supporting placements, plus
the legacy MP3/JSON folder workflow. It now parses project analysis, planning
profiles, video-speed rules, typography, captions and sound-effect placements.
Supported planning fields are mapped to native preferences; fields such as
`ratioBySeconds`, pins, media selection and interior curve anchors are retained
and reported as not translated. Project-intro semantics and the full
learned-intelligence/music-source pipeline remain incomplete. This is a
directory-based project package; ZIP import is not claimed.

## Revision and transaction model

- Every mutation requires `expectedRevision`.
- Project reads, optimistic revision validation and saves use Agent 1's shared
  `ProjectService` and `RevisionService`.
- `batch_edit` defaults to dry-run and returns a deterministic content-based
  `candidateRevision` (save timestamps are excluded from this candidate token).
- Commit requires the exact `expectedCandidateRevision` returned by dry-run.
- Batch edits run against a deep-copied candidate; a failed operation leaves the
  persisted project untouched.
- A per-project exclusive lock prevents concurrent headless writes.
- Undo/redo snapshots are stored under `.hyperfame/headless-edit-history.json`.
- History is capped at 50 snapshots in each direction.

## Safety and compatibility notes

- The module is headless and imports no Qt types. The C Builder package exposes
  its GUI host lazily so the headless import path stays Qt-free.
- It uses HyperFame's existing timeline document and project JSON.
- Media files are referenced, not modified, by timeline edits.
- C Builder source archival is implemented with collision-safe destinations,
  a project backup and an atomic recovery journal.
- Remaining work includes project-intro semantics, translating planning fields
  not yet mapped to native preferences, remaining preset families and broader
  source-semantic parity. Video speeds, typography, captions and sound-effect
  placements are parsed and applied to the native timeline.
