# C Builder — Native Python Module

C Builder is the PySide6 Scene Builder workflow host inside HyperFame. It is an isolated module under src/hyperfame/modules/c_builder; it reuses HyperFame's versioned project, media inventory, transcript and renderer-neutral timeline contracts.

## Current workflow

1. Open or create a HyperFame project folder.
2. Select or use the detected Clips, Supporting clips, Narration, Music and project-intro folders.
3. Scan media in a background worker. Filter by video, image, audio, speech or processed assets; search filenames and paths; select an item for a cached image, video-frame or audio-waveform preview. Source files are not moved or renamed.
4. Use the Headless `media_inventory` MCP tool to inspect stable asset IDs, media metadata, used/unused/missing status and verified duplicates in revision-bound pages.
5. Import an SRT, WebVTT or narration JSON transcript, paste a script, or load an ordered `concat.cbuilder.project` v1 manifest.
6. Manifest sections load their narration audio and optional transcript/text in playback order; section and transcript-segment anchors are resolved into the continuous narration clock.
7. Select visual assets, set the image/video mix, and configure the optional opening video, intro narration/music, captions and body music.
8. In Supporting clips, enable inserts and set their narration-clock anchor plus source in/out points, or use manifest placements.
9. Generate a timeline with visual, narration, caption, intro audio, supporting and optional body-music tracks.
10. Import/export native Concat `concat.json` v1 when needed; imports replace the active project timeline after confirmation.
11. Edit clip position, duration and splits, then save the project.

The generated timeline is stored in hyperfame.project.json. C Builder marks its generated clips in clip properties and replaces only those clips on a later generation; unrelated timeline clips are preserved.

## Implemented

- Project folder open/create and common C Builder library folder discovery.
- Background media scanning with optional FFprobe metadata.
- Searchable All Media, Videos, Images, Audio, Speech and Processed filters.
- Cached image thumbnails, FFmpeg video-frame previews and FFmpeg audio waveforms; FFmpeg remains optional and previews fall back to explanatory status text when unavailable.
- Image/video/audio inventory, filename keyword grouping, explicit asset selection and per-group enable/weight controls.
- Headless `media_inventory` MCP extension with stable asset IDs, source-folder classification, used/unused/library-only/missing status, SHA-256 duplicate verification for same-size files up to 1 GiB, and project/file-revision-bound pagination. The tool is read-only and never moves or deletes media.
- Project-specific intro folder discovery, opening video, separate intro narration and intro music tracks.
- SRT, WebVTT and common narration JSON transcript ingestion.
- Ordered `concat.cbuilder.project` v1 manifest loading with multiple narration audio sections, per-section transcript/script, and before/after-section, at-time and transcript-segment supporting placements.
- Script-to-cue timing estimate and audio-duration fallback when FFprobe is available.
- Deterministic narration-keyword-to-filename matching and configurable image/video allocation.
- Optional opening video, intro narration/music, body narration and continuous background music with independent gains.
- Supporting clip insertion at narration timestamps with source trims (up to 500 inserts); body narration pauses while visuals and captions shift around inserts.
- Manifest path persistence and automatic section-manifest reload when reopening a project.
- Caption text clips and configurable font, size, colors and placement metadata.
- Scene fit, background color, opacity and transition metadata.
- Native timeline move, trim, split and remove actions.
- Per-clip track, source in-point, playback speed, audio gain and opacity inspector.
- Editable transcript cue table and UTF-8 SRT export.
- Project persistence using the existing HyperFame schema.
- Native Concat `concat.json` v1 active-timeline import/export with original native clip/document fields retained for loss-aware round-tripping; media files are referenced, not copied.

## Current boundaries

This module creates and edits renderer-neutral timeline data. The native Concat bridge edits only the active native timeline; inactive timelines and unsupported native fields are retained for export but are not editable controls. Media previews are review aids, not pixel-accurate final-render previews. The Headless inventory is a HyperFame extension, not a replacement for the 29 upstream Scene Builder tools. Arbitrary source `main.json` formats are not imported unless their schema is recognized; native Concat `concat.json` v1 remains the supported native timeline import. See docs/C_BUILDER_PORT.md for the source feature inventory, dependencies and remaining migration work.
