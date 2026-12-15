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
| Project selection and folder discovery | Project tab; recognizes Clips, Supporting clips, Narration and Music |
| Media library | Background scans, metadata, image/video/audio inventory, filename keyword groups, asset selection and per-group enable/weight controls |
| Narration input | SRT, WebVTT, common JSON segment formats, and ordered `concat.cbuilder.project` v1 manifests with multiple audio sections |
| Script workflow | Editable script with approximate paragraph timing |
| Narration duration fallback | FFprobe duration when no timestamped transcript is supplied |
| Visual planning | Deterministic keyword/filename matching with image/video allocation |
| Intro | Opening video plus separate intro narration/music tracks, synchronized to the opening duration and project-specific intro-folder discovery |
| Audio | Body narration split at supporting inserts, continuous body music, and separate intro narration/music tracks with gain |
| Captions | Editable cue table, SRT export, text clips with font, size, fill, outline and placement metadata |
| Scene controls | Fit mode, background color, opacity and transition metadata |
| Timeline | Generate, insert supporting media at narration-clock anchors, pause/split body tracks, move, trim, split, remove, add typed tracks, and save |
| Native Concat bridge | Import/export the active timeline from native `concat.json` v1; retain the original native document and clip payloads so unsupported native fields survive round-trip |
| Project compatibility | Writes existing hyperfame.project.json schema; preserves unrelated clips |

Supporting inserts are limited to 500 per generation and use a narration-clock anchor and editable source in/out range. The assembler pauses body narration at each insert, splits and remaps visual/caption clips around the inserted duration, and leaves body music continuous. Intro narration and intro music are separate opening tracks. All media scans run off the UI thread. The media inventory does not copy, move, rename or delete source files. Timeline clip properties include editable track assignment, source in-point, playback rate, gain and opacity. Transcript cue rows can be edited before planning and exported as SRT.

## Not yet ported

These features are intentionally not represented as complete:

- Full native Concat project-bundle compatibility beyond the active-timeline JSON import/export bridge.
- AI-authored complete native timeline plans, revision-bound inventory validation and contact-sheet visual review.
- Persistent media scan cache, learned keyword rules, selection-budget redistribution and journaled used/ archival.
- Full native project-bundle packaging and media relocation/copying.
- Switching between multiple native Concat timelines inside HyperFame; import edits the active timeline while preserving inactive timelines for export.
- Editing native effects, keyframes, masks and text/shape styling in HyperFame; existing native fields are retained but not exposed as editable controls.
- Word-level supporting placement anchors and the V2 timeline-input contract.
- Native audio recording, microphone selection, voiceover take management and waveform playback.
- ASR/karaoke word alignment, caption batch processing, advanced subtitle formats and full caption preset renderer.
- Pixel-accurate scene preview and actual typography rasterization.
- Native transition/effect/animation parity, keyframe curves, masks, particles, color grading, overlays, SFX and audio ducking.
- FFmpeg export, CUDA/NVDEC/NVENC rendering, resumable GPU jobs and cloud-worker submission.
- Live/Headless MCP C Builder tools.

Keyword groups can be enabled or disabled and assigned a 0–100 planning weight. Project-specific intro folders are discovered from common project and sibling Scene Builder layouts and can also be selected manually. The current local planner is a transparent heuristic. It is not an embedded AI model and does not infer scene content from image pixels.

## Dependencies

| Dependency | Status / purpose |
| --- | --- |
| Python + PySide6 | Required; PySide6 is already in the base HyperFame requirements |
| FFprobe | Optional; improves video/audio metadata, validates supporting-video source ranges, and enables duration-based narration fallback |
| FFmpeg | Not needed for timeline editing; required by a future local preview/export adapter |
| Pillow | Not required by this module yet; future thumbnail/contact-sheet support may use it |
| CUDA, CuPy, NVDEC, NVENC | Not required for C Builder editing; required only for the separate GPU rendering path |
| AI provider credentials | Not configured; AI-authored timeline planning is not implemented here |

No additional Python package was added to the base requirements.

## Integration and constraints

- Host: src/hyperfame/modules/c_builder/host.py.
- Engine: src/hyperfame/modules/c_builder/engine.py.
- Native Concat bridge: src/hyperfame/modules/c_builder/concat_bridge.py.
- Integration point: the existing C Builder tab in src/hyperfame/ui/main_window.py.
- Shared project/timeline contracts remain in src/hyperfame/core/.
- Source-only work: tests, builds and EXE packaging were not run, as requested.

The Scene Builder repository contains AGPL-3.0-or-later upstream Concat code and separately permission-restricted original components. This implementation uses HyperFame's existing APIs and a new Python implementation; it does not vendor the native Concat editor or its CUDA renderer. Review the applicable source licence before importing any original source files directly.
