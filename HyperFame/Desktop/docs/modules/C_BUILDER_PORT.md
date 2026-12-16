# C Builder port — source inventory and status

## Source architecture reviewed

Reference: https://github.com/dilshadshahsyed883-cmd/scenebuilder

The source repository contains several separate systems:

- Native Concat desktop editor under upstream/src/ (Rust/Slint), including project/media panes, timeline editing, voiceover and captions.
- C Builder media catalogue and narration-led timeline planner in the native editor.
- Python GPU worker under cloud_render/scenebuilder/, including project validation, timeline interpretation, captions, composition, transitions, filters, animation, CUDA video processing and audio muxing.
- Separate FastAPI/web, MCP and offline project-bundle workflows.

The HyperFame target already provides project persistence, media scanning, subtitle parsing, a renderer-neutral timeline model and editing operations. C Builder reuses those contracts instead of duplicating the HyperFame core.

## Implemented in this port

| Source workflow | Python C Builder implementation |
| --- | --- |
| Project selection, identity and folder discovery | Shared HyperFame project selection; editable project title/metadata, project-relative default export folder, and configurable output folder |
| Media library | Background scans, metadata, image/video/audio inventory, searchable media-type filters, cached image/video/audio previews, filename keyword groups, asset selection and per-group enable/weight controls |
| Headless inventory extension | Read-only `media_inventory` tool with stable asset IDs, used/unused/library-only/missing status, SHA-256 verified duplicate groups, and project/file-revision-bound pagination |
| Narration input | SRT, WebVTT, common JSON segment formats, and ordered `concat.cbuilder.project` v1 manifests with multiple audio sections |
| Script workflow | Editable script with approximate paragraph timing |
| Narration duration fallback | FFprobe duration when no timestamped transcript is supplied |
| Visual planning | Seeded deterministic keyword/filename matching, overall image/video allocation, opening/ending video distribution preferences, per-type duration bounds, repeat limits and consecutive-run caps |
| Intro | Disabled/automatic modes, selected opening video, minimum/maximum/target duration controls, and separate intro narration/music tracks |
| Audio | Body narration split at supporting inserts, continuous body music with lower gain during supporting clips, and separate intro narration/music tracks with gain |
| Captions | Editable cue table, SRT export, text clips with font, size, fill, outline and placement metadata |
| Scene controls | Fit mode, background color, opacity and transition metadata |
| Production workflow | Readiness preflight; Preview Plan, Preview Intro and Preview Video; deterministic Reroll; explicit confirmation before Apply to Native Timeline; preview builds are non-persistent and stale previews are rejected |\n| Timeline | Apply generated plans to the native timeline, insert supporting media at narration-clock anchors, pause/split body tracks, move, trim, split, remove, add typed tracks, and save |
| Native Concat bridge | Import/export the active timeline from native `concat.json` v1; retain the original native document and clip payloads so unsupported native fields survive round-trip |
| Project compatibility | Writes existing hyperfame.project.json schema; preserves unrelated clips |

Supporting inserts are limited to 500 per generation and use a narration-clock anchor and editable source in/out range. The assembler pauses body narration at each insert, splits and remaps visual/caption clips around the inserted duration, and leaves body music continuous. Intro narration and intro music are separate opening tracks. All media scans run off the UI thread. The media inventory does not copy, move, rename or delete source files. Timeline clip properties include editable track assignment, source in-point, playback rate, gain and opacity. Transcript cue rows can be edited before planning and exported as SRT.

## Not yet ported

These features are intentionally not represented as complete:

- Full native Concat project-bundle compatibility beyond the active-timeline JSON import/export bridge.
- AI-authored complete native timeline plans and MCP contact-sheet visual review. A text metadata inventory and revision-bound paging are now available through the HyperFame-specific `media_inventory` extension.
- Persistent media scan cache, learned keyword rules, selection-budget redistribution and journaled used/ archival.
- Full native project-bundle packaging and media relocation/copying.
- Switching between multiple native Concat timelines inside HyperFame; import edits the active timeline while preserving inactive timelines for export.
- Editing native effects, keyframes, masks and text/shape styling in HyperFame; existing native fields are retained but not exposed as editable controls.
- Word-level supporting placement anchors and the V2 timeline-input contract.
- Native audio recording, microphone selection, voiceover take management and waveform playback.
- ASR/karaoke word alignment, caption batch processing, advanced subtitle formats and full caption preset renderer.
- Pixel-accurate scene preview and actual typography rasterization.
- Advanced effect parity and pixel-perfect final-render equivalence; browser previews use HyperFame's shared native preview server and may differ from final export for unsupported effects.\n- Native transition/effect/animation parity, keyframe curves, masks, particles, color grading, overlays and SFX.
- FFmpeg export, CUDA/NVDEC/NVENC rendering, resumable GPU jobs and cloud-worker submission.
- Full C Builder Headless MCP parity: AI-authored timeline generation, MCP contact-sheet visual previews and native project-generation workflow. The separate HyperFame `media_inventory` extension does not claim this full parity.

Keyword groups can be enabled or disabled and assigned a 0–100 planning weight. Project-specific intro folders are discovered from common project and sibling Scene Builder layouts and can also be selected manually. The current local planner is a transparent heuristic. It is not an embedded AI model and does not infer scene content from image pixels.

## Dependencies

| Dependency | Status / purpose |
| --- | --- |
| Python + PySide6 | Required; PySide6 is already in the base HyperFame requirements |
| FFprobe | Optional; improves video/audio metadata, validates supporting-video source ranges, and enables duration-based narration fallback |
| FFmpeg | Optional for local video-frame thumbnails and audio-waveform previews; not used as a replacement export/render engine |
| Pillow | Not required; Qt image handling is used for local previews |
| CUDA, CuPy, NVDEC, NVENC | Not required for C Builder editing; required only for the separate GPU rendering path |
| AI provider credentials | Not configured; AI-authored timeline planning is not implemented here |

No additional Python package was added to the base requirements.

## Integration and constraints

- Host: src/hyperfame/modules/c_builder/host.py.
- Engine: src/hyperfame/modules/c_builder/engine.py.
- Native Concat bridge: src/hyperfame/modules/c_builder/concat_bridge.py.
- Integration point: the shared-project C Builder workspace in src/hyperfame/modules/c_builder/host.py.
- Shared project/timeline contracts remain in src/hyperfame/core/.
- Focused production-planning tests are included under tests/test_cbuilder_production_planning.py; CI results are authoritative for test status.

The Scene Builder repository contains AGPL-3.0-or-later upstream Concat code and separately permission-restricted original components. This implementation uses HyperFame's existing APIs and a new Python implementation; it does not vendor the native Concat editor or its CUDA renderer. Review the applicable source licence before importing any original source files directly.


## Issue #8 — production planning and timeline generation

Implemented on `agent/issue-8-production-planning`:

- Planning preferences are validated and persisted with the HyperFame project.
- The planner creates continuous narration-clock visual slots within configured image/video duration bounds.
- A fixed random seed produces a reproducible plan; Reroll increments the seed.
- Opening/ending video distribution preferences bias slot placement while preserving the overall image/video allocation.
- Per-asset repeat limits and consecutive image/video run caps are enforced.
- Intro mode can be disabled or automatic; intro target and min/max duration are project settings.
- Preview generation runs against a deep copy and does not save or mutate the active project.
- Apply rechecks the input fingerprint and original timeline before asking for confirmation, then writes to the native HyperFame timeline.
- Readiness validation reports missing transcript timing, invalid media selections, missing narration/music, inactive keyword groups and output-path problems.
- Background music is represented as contiguous native audio clips, with the configured lower volume applied while supporting clips are on screen.

Preview behavior: Plan, Intro and Video previews open an isolated, read-only browser session using HyperFame's existing PreviewServer. Intro and body previews are time-range bounded, play native media/audio, and never replace or save the active project. Unsupported advanced effects may differ from final export.


## Timeline Planner JSON integration

The native HyperFame project timeline JSON is the single source of truth. The standalone versioned `hyperfame.timeline` file is used for import/export and does not create a second editing database.

- Import JSON validates the schema, native track/clip model and media IDs against the active project's inventory before applying changes.
- Create New Timeline initializes an empty native timeline while preserving project identity, settings and media inventory.
- Export JSON serializes the active native timeline, requirements and manual approvals.
- The visual storyboard displays visual clips from the native JSON; scene property edits and move/remove actions update the shared project timeline.
- Automatic requirements check visual media, optional narration, duration bounds, media references, file availability and known source ranges.
- Manual approvals cover story flow, visual relevance, narration/captions and final review. A content fingerprint invalidates approvals after relevant project changes.
- The compact scene-list JSON form is accepted on import and converted to native tracks/clips. Canonical export uses the native track/clip representation.

See `docs/modules/TIMELINE_JSON_SCHEMA.md` for the version 1 contract.

- Media scans persist the full discovered asset inventory in the active project, preserving stable asset IDs for hand-authored or imported Timeline JSON even before assets are placed on scenes.
