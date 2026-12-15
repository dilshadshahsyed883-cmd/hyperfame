# Scene Builder MCP Tools Reference

This reference documents the **137 Scene Builder MCP tools** exposed by the connected tool registry when it was inspected.

- **Repository:** HyperFame Studio — Python Desktop Edition
- **Namespace:** `mcp__Scene_builder__`
- **Catalogue size:** 137 tools
- **Scope:** integration documentation for the Scene Builder and HyperFrames capabilities relevant to the HyperFame Python desktop migration.

## Important integration notes

1. The names below are exact exposed MCP tool identifiers. The full connected names use the `mcp__Scene_builder__` prefix.
2. Runtime availability varies. Some tools are Live-only, Headless-only, Windows-only, or unavailable in Window mode. Check `concat_version` and `editing_capabilities` before depending on a tool.
3. Inspect the project and timeline before editing. Mutations may require exact project paths, clip IDs, track IDs, media IDs, edit grants, explicit confirmation, or a current `expectedRevision`.
4. A started render, export, preview, or packaging job is not necessarily complete. Poll its matching status tool and verify the output.
5. Respect each tool's schema, mode restrictions, revision checks, confirmation requirements, and data-upload consent.
6. **This document is documentation only.** It does not port or implement the Scene Builder editor engine or MCP server inside this repository.

## Complete tool catalogue

### Core, Project & Editor State (17)

| Tool | Declared purpose |
|---|---|
| `concat_version` | What this Concat speaks: the API version, the build, its capabilities, and how this MCP server reaches it (`mcp.mode`: "window" when it goes through the open Concat window's server, "headless" when it runs the editor engine itself). Call it first if unsure what is available. |
| `project_list` | In live mode, the single currently open project; otherwise the projects this machine opened most recently, newest first: each one's folder `path`, name, frame size and rate. A project is a folder; every other project tool names it by that `path`. |
| `project_recent_list` | List exact recent paths and names, including missing folders. In live mode requires Home. |
| `project_delete` | Windows only; use exact path and expectedName from project_recent_list, and confirm:true only after explicit user approval. Close projects first. Recycle Bin only; no permanent deletion or fallback. |
| `project_remove_from_recent` | Metadata only. Exact missing path from project_recent_list and confirm:true after user approval. Refuses restored/present projects; never deletes files. |
| `project_create` | Creates a project folder named `name` inside the existing directory `location`, and opens it. `video` sets the frame and rate (1920×1080 at 30 fps when absent). Returns the project summary; its folder is `location/name`, which is the `path` later tools take. Refuses a folder that already holds a project. |
| `project_open` | Opens a project folder so it can be read and edited. Opening one already open returns it as it stands, unsaved edits included. In live mode this attaches only to the already open GUI project using its exact path; in other modes the GUI project remains locked. Returns the project summary. |
| `project_save` | Writes an open project's document to its folder; live mode follows the GUI's autosave; other modes keep edits in memory until this is called. `name` renames the project as it saves. |
| `project_close` | Closes an open project. With `save: true` it is saved first; otherwise unsaved edits are dropped. |
| `project_summary` | Read compact project counts and paged clipGroups/overlayGroups using groupOffset/groupLimit and nextGroupOffset. Discover compound groupId, parentGroupId, recursive clipIds, parentStyle, parentCompositing, editability and absolute time bounds. Does not change GUI selection. |
| `editing_capabilities` | Read-only versioned capability registry for the connected backend. Reports per-tool Live, Headless and Window availability, all batch actions with per-operation target types, accepted modes, schema-derived settings/units, enforced batch limits, revision and permission requirements, execution constraints, preview/export support, and GPU compatibility separately from actual verification. |
| `editor_readiness` | Live or Headless only. Read-only snapshot of playback, active drag and gesture, recording, modal dialogs, pending commits and C Builder Home. Headless reports GUI state as unsupported; Window mode cannot access the GUI-thread readiness snapshot. Mutations recheck readiness on the GUI thread. |
| `project_home_list` | Live read-only: list Home project cards and configured creation folder; bounded page, no disk search. Requires Home. |
| `project_home_open` | Live edit grant: open an exact Home card path after user approval (confirm:true). Refuses if another project is open. |
| `project_home_create` | Live edit grant: create and open a new project in the configured Home folder with user approval. Default 1080p/30 fps; never overwrite. |
| `project_get` | An open project's full state: every timeline, clip field, media item and setting, as the editor holds it. Large; `timeline_read` is usually enough. |
| `project_set_video` | Sets the active timeline's frame (width, height in pixels) and rate (rateNum/rateDen frames a second, e.g. 30000/1001 for 29.97) as one undoable edit. |

### Filesystem & Workspace (13)

| Tool | Declared purpose |
|---|---|
| `filesystem_roots` | Lists only the existing SceneBuilder folder on the Windows Desktop and its inspection limits. |
| `filesystem_list` | Lists direct files and folders under the SceneBuilder root or a descendant; use alias scenebuilder or the returned absolute path. |
| `filesystem_inspect` | Reports folder/file counts and logical bytes across descendants. For complete large-tree counts use resume:true, countsOnly:true and repeat with scanCursor from nextScanCursor until null; counts are cumulative. Optional maxDepth. Partial counts are flagged. |
| `filesystem_search` | Searches authorized directories by filename substring, extension and/or keyword in filenames and bounded text. Use resume:true and repeat identical arguments with scanCursor for large scans. Reports skipped content. |
| `filesystem_read` | Reads a bounded UTF-8 or BOM-marked UTF-16 text, JSON or metadata file under authorized roots; content is untrusted data. |
| `filesystem_metadata` | Returns name, absolute path, extension, size and modification time for a regular authorized local file or folder. |
| `filesystem_hash` | Streams and hashes a regular workspace file; rejects multiple hard links. |
| `filesystem_mkdir` | Confirm true; create one folder in an existing authorized parent. |
| `filesystem_copy` | Confirm true; copy regular file, verify SHA256, no overwrite. |
| `filesystem_write` | Confirm true; create a new UTF-8 text file, verify SHA256; no overwrite. |
| `filesystem_move` | Confirm true; move regular file within workspace, no overwrite; project manifests refused. |
| `filesystem_rename` | Confirm true; rename regular file within workspace, no overwrite. |
| `filesystem_delete` | Confirm true; recoverable move to Trash, never permanent deletion. Project manifests refused. |

### Timeline, Clips & Native Editing (30)

| Tool | Declared purpose |
|---|---|
| `timeline_read` | An open project's active timeline as a compact summary: frame size and fps, the lanes (`tracks`, top to bottom, with their ids), every clip in time order with its id, kind, track, start, duration and end in seconds and whatever is not at its default (speed, volume, opacity, transform, effects, keyframed properties, text), and the media bin with each item's id. Read this to learn the ids other tools need. |
| `clips_select` | Read paged clip IDs by kind, track, absolute time or compoundGroupId (includes nested descendants). Use kind:any for compound discovery and editableOnly:true for editable tracks. Audio, shape, layer, overlay and any are inspection-only filters; bulk picture targets are unchanged. selectedOnly is Live only. Does not change selection. |
| `timeline_validate` | Report picture lane gaps/overlaps, media references, compound hierarchy, parent geometry and parent-transition windows, plus audio/visual endpoints; not perceptual sync. |
| `batch_edit` | Live or headless: up to 1024 scoped operations, 8192 native work units per batch and 512 native commands per native_commands group. Every call requires expectedRevision. Optional batchId and operationId values are generated deterministically from the project path, revision-bound payload and operation position when omitted. Reuse the same IDs and identical payload for safe retry; explicit operationId values are… |
| `edit_apply` | Applies any one edit command to an open project, as one undoable step. `command` is an object tagged by `op` - every edit the window can make is one, with the same limits and refusals; the typed tools below are the common ones. `{"op": "batch", "commands": [...]}` applies several commands as one atomic, undoable step: all land or none does, and `createdId` is the last id minted inside. A refusal comes back as the… |
| `edit_undo` | Steps an open project's history back one edit (a batch is one edit). |
| `edit_redo` | Steps an open project's history forward one edit. |
| `clip_add` | Places a clip of a media item (`mediaId`, from the bin) on a lane (`trackId`, from `timeline_read`) starting at `start` seconds. Its length is the media's (5 s for a still). `ripple: true` pushes later clips on that lane right instead of overlapping them. The new clip's id is `createdId`. |
| `clips_add_sequence` | Lays several media items (`mediaIds`, from the bin, in order) end to end starting at `start` seconds, each its media's length (5 s for a still), in one undoable step. With no `trackId` they go on the lowest lane free for the whole run; on a named lane, `ripple: true` makes room as a drop does. `createdId` is the last clip's id; `timeline_read` lists the rest. |
| `clip_trim` | Moves one edge of a clip by `delta` seconds of timeline: `edge` "start" with a positive delta shortens it from the head (the picture does not slide), "end" with a positive delta lengthens it. A clip is never shorter than 1/60 s or longer than its media allows. `ripple: true` closes or opens the gap behind it on that lane. |
| `clips_split` | Cuts each named clip in two at `time` seconds on the timeline. The first part keeps the id; the second gets a new one. Clips the time does not fall inside are left alone. |
| `clips_move` | Moves clips in one undoable step: each to a new `start` (seconds, at least 0) and `trackId`. Unknown ids are skipped. |
| `clips_remove` | Deletes clips from the active timeline. `ripple: true` closes the gaps they leave on their lanes; false leaves the gaps. |
| `clip_update` | Changes only the fields given in `patch`: volume (gain, 1 is unchanged, may exceed 1), fadeIn/fadeOut (seconds), opacity (0-1), muted, flipH/flipV, blend, crop (fractions off each edge, null to remove), videoEffects and filters (the whole chain: a list of {id, params}; ids from `effects_list`), transitionIn ({id, duration, timing?, params?} on the cut into the clip, null to remove; timing is linear (default),… |
| `clip_mask` | Keeps part of a clip's picture with a shape, or with `mask: null` takes the mask off. The mask is evaluated on the effective picture after crop and flips, before clip placement. `x`/`y` are centre offsets as fractions of that picture's width/height (positive right/down); `width`/`height` are fractions of its shorter side; `rotation` is clockwise degrees in picture space; `roundness` and `feather` are 0-1;… |
| `compositing_inspect` | Read-only inspection of one selected visual clip at a timeline instant or bounded time range, with optional output-section selection: reports clip opacity after keyframes, blend mode, crop, mask, incoming transition, overlapping visible layers below and above it, and a revision-bound reversible track-isolation plan. Layer results are capped at 32 by default (up to 128 with maxLayers). Alpha-channel availability… |
| `framing_plan` | Read-only geometry plan for ordinary clips without a Canvas viewport: provide decoded source dimensions, timeline canvas dimensions, optional source crop fractions, clip rotation and focal point. Returns source-pixel crop bounds, resolved scale/offset and support range, plus the frame-corner quadrilateral and axis-aligned visible-source envelope. This is a calculation, not a media probe, mutation or composited… |
| `mask_geometry` | Read-only calculation: provide decoded source dimensions, timeline canvas dimensions, optional crop fractions, effective composed X/Y scale and clip rotation, plus a desired mask-centre offset in canvas pixels. Returns renderer-matched fitted dimensions and picture-relative mask x/y, and flags offsets outside the native ±2 range instead of clamping. The full-reveal helper uses keyframe_set maskOpacity=0, which… |
| `clip_stabilize` | Takes the camera's shake out of a video clip, or with `stabilize: null` stops. `smoothness` 0-1 (low keeps pans and removes jitter, high leaves only the slowest moves), `maxZoom` (at least 1) is how far the picture may be enlarged to hide the moving edges, `tripod: true` locks the frame entirely. The shake is measured when the clip is previewed or exported. |
| `clip_frame` | Sizes a picture to the frame without stretching: `framing` "fit" shows all of it (bars where the shapes differ), "fill" covers the frame and crops the overhang. Optional `focalX`/`focalY` (0-1 of the cropped picture; 0.5/0.5 is centre/reset) keeps that point aligned to the frame centre. `at` is normalized clip progress for keyed scale and position. Missing media references and missing/zero dimension metadata… |
| `timeline_background` | Sets what shows behind pictures that do not cover the frame, on a whole timeline (`timelineId` from `timeline_read`): `{"kind": "none"}` (black), `{"kind": "blur", "amount": 0-1}` (the clip itself, enlarged and blurred), `{"kind": "color", "color": "#rrggbb"}` or `{"kind": "image", "mediaId": ...}`. One clip's own background is `clip_update`'s `background`. |
| `clip_transform` | Sets a picture's placement; only the fields given change. scale 0.05-8 (1 fits the frame), offsetX/offsetY as fractions of the frame's width/height from the centre (positive is right/down, within ±3), rotation in degrees, stretchX/stretchY 0.1-10. |
| `clip_speed` | Plays a clip faster or slower: `speed` from 0.0625 to 16 (2 is double speed). The same stretch of source is kept, so the clip's length on the timeline changes. |
| `title_add` | Places a title (text over the picture) at `start` seconds for `duration` seconds (4 s when absent). `style` sets the words and look - `content`, `fontFamily`, `fontSize` (fraction of frame height, 0.09 by default), `fontWeight` (100-900), `color` ("#rrggbb"), `align`, `background`, `strokeWidth`... - and needs only the fields that differ from the default. `offsetY` places it vertically as a fraction of frame… |
| `captions_add` | Places a run of captions in one undoable step: one title per entry, from `start` to `end` seconds, each on a lane above the picture. `style` applies to all of them (its `content` is ignored); without one they look like the window's captions - Hanken Grotesk, weight 600, 0.04 of the frame high. `offsetY` is where they sit, as a fraction of frame height from the centre: 0.35 (the default) is near the bottom, 0 the… |
| `keyframe_set` | Animates a clip: puts a key on `property` (scale, offsetX, offsetY, rotation, opacity, volume, or a mask's maskX, maskY, maskWidth, maskHeight, maskRotation, maskRoundness, maskFeather, maskExpansion, maskOpacity) at `at`, a fraction of the clip's length from 0 (its start) to 1 (its end), holding `value` in the property's own units - the number the inspector shows. A key already within a hair of `at` is replaced.… |
| `keyframe_clear` | Removes the key on `property` at `at` (a fraction of the clip's length), if there is one. |
| `effect_layer_add` | Places an effect or look as a layer over the timeline: from `start` for `duration` seconds (5 s when absent), it treats everything beneath it. `effectId` is a package id from `effects_list`; the layer's opacity (via `clip_update`) is how strongly it applies. To put an effect on one clip instead, set that clip's `videoEffects` with `clip_update`. |
| `effect_key_set` | Puts a key on one parameter (`key`, from `effects_list`) of one effect in a clip's chain (`entry`, its index in the clip's videoEffects, from 0) at `at` (a fraction of the clip's length, 0-1), holding `value` in the parameter's own units. Keep the value within the range `effects_list` gives. |
| `track_add` | Adds a lane to the active timeline: on top, or with `bottom: true` under every other. Its id is `createdId`. |

### Media Import & Inspection (2)

| Tool | Declared purpose |
|---|---|
| `media_probe` | Reports file size, duration, streams, frame size, frame rate and codecs. In Live mode, inspection is restricted to completed HyperFrames renders created in this MCP session; Headless and Window modes retain normal media probing. |
| `media_import` | Adds a file (an absolute path) to an open project's media bin. copyToProject defaults to false; set it to true to copy external files into the project's media/ folder (or reuse a file already inside the project) and save a project-relative path, so the project can move with its media. For screenshots/stills, the importer records media.provenance.recorded.sourcePath, originalFilename, importedAtUnixMs and a… |

### HyperFrames Integration (21)

| Tool | Declared purpose |
|---|---|
| `hyperframes_doctor` | Read-only check for the local HyperFrames CLI, Node.js, FFmpeg and browser readiness. Uses the existing Scene Builder MCP; no second MCP server is started. |
| `hyperframes_project` | Create or open the HyperFrames workspace inside the currently open Scene Builder project. Matches timeline resolution and frame rate. On a fresh workspace, removes the generated starter title; transparentOverlay:true (default) also makes the root transparent for timeline overlays, while false keeps a normal scene background. Existing composition content is preserved when reopening; only project resolution and… |
| `hyperframes_context` | Read the active Scene Builder timeline, track order, source media and clip timing with a revision token. Use this to plan a HyperFrames scene from the existing edit. |
| `hyperframes_prepare_sources` | Expose selected active-timeline source media under HyperFrames/assets using a hard link when the workspace shares its volume, with an automatic portable copy only when linking is unavailable. Returns workspace-relative paths and storage mode; originals are never moved or modified. Requires the current project revision. |
| `hyperframes_catalog` | List or search official HyperFrames blocks and components by query, tag or type (for example social, text, captions, transition, chart, map). Use the returned exact item name with hyperframes_add. |
| `hyperframes_add` | Install an exact official HyperFrames registry block or component into the project's HyperFrames workspace. Accepts optional per-instance variables and trackIndex. Mounted blocks automatically attempt native monitor attachment in Live mode; reusable components are returned as workspace-relative installedFiles for use in a custom composition. |
| `hyperframes_compose` | Write an editable HTML/CSS/JavaScript HyperFrames nested composition and mount it with data-composition-src. Supply HTML containing a template element wrapping div#root; the root data-composition-id must match compositionId. In Live mode, automatically attempts to attach/reuse the workspace as a native monitor source; Headless mode reports that a later Live attachment is required. Existing files are protected… |
| `hyperframes_add_source` | Live-only; requires Allow AI editing. Attach or reuse the current project's HyperFrames workspace as a native timeline source so editable HTML compositions appear in the Scene Builder monitor without an intermediate MP4/MOV render. hyperframes_compose attempts this automatically in Live mode; use this tool to attach a Headless-authored workspace later or retry a refused attachment. Repeated calls reuse the… |
| `hyperframes_motion_assert` | Write the project-level index.motion.json sidecar for the integrated HyperFrames timeline. Supports appearsBy, before, staysInFrame and keepsMoving assertions; hyperframes_check automatically tests them against the seeked browser timeline. Replacing an existing sidecar requires replaceExisting:true. |
| `hyperframes_check` | Run HyperFrames' browser, layout, motion, contrast and runtime checks on the integrated composition. Returns structured findings even when the CLI exits non-zero. The check may write reports and browser-compatible media proxies; fix reported errors before rendering. |
| `hyperframes_media` | Run local audio analysis, local speech transcription, or a dry-run/apply colour treatment inside the HyperFrames workspace. Transcription can explicitly write SRT or VTT for caption generation. No hosted generation or account sign-in. |
| `hyperframes_captions` | Create a transparent, editable HyperFrames caption composition from a project-local word-timed JSON, SRT or VTT transcript. Preserves supplied word timings; estimates per-word timing from multiword subtitle cues and reports that limitation. Supports clean, highlighted, karaoke and editorial styles, configurable 3–6-word grouping, font size, safe bottom margin and track placement. Adds a new composition without… |
| `hyperframes_media_audit` | Read-only metadata audit of active-timeline media. Reports clip usage and repetition, unused sources, duplicate source paths, source resolution and aspect-ratio mismatches, and orphaned clip references. Does not inspect frames or infer shot subject matter; the AI editor still judges visual relevance. |
| `hyperframes_render_status` | Read structured render phase/progress, elapsed time, bounded CLI logs, pinned HyperFrames workspace and timeline revisions, output availability, stale status and import-receipt availability for a session-owned job. Does not import or modify the timeline. |
| `hyperframes_media_probe` | Live read-only inspection of metadata for a completed render owned by this MCP session. The host validates its project-local render path and job ID; no timeline or media-bin changes. |
| `hyperframes_media_filmstrip` | Live read-only filmstrip of 2–12 sampled frames from a completed render owned by this MCP session. The host validates its project-local render path and job ID; no timeline or media-bin changes. |
| `hyperframes_render_cancel` | Cancel a session-owned render job and wait for its capture/encoder process tree to stop. Removes its incomplete or unimported render. An imported job cannot be cancelled; use the editor Undo action to reverse its timeline insertion. |
| `hyperframes_preview_start` | Live or Headless. Start or reuse the local HyperFrames Studio preview for this project's HyperFrames workspace. HTML/CSS/JavaScript and dependent local assets hot-reload. Returns a sessionId and the exact Studio/server URLs. Browser opening is opt-in with open:true; this is local preview, not public publishing. |
| `hyperframes_preview_status` | Read the state and exact URLs for a preview session started or attached through this MCP process. Does not modify the project. |
| `hyperframes_preview_stop` | Stop the exact local preview session returned by hyperframes_preview_start. Session IDs are scoped to this MCP process and project; unrelated preview sessions are not targeted. |
| `hyperframes_render` | Quality-check and render with browser GPU capture. In Live mode, sync uses the managed job lifecycle; identical sync retries replay the completed import receipt instead of rendering or importing twice. Start returns a jobId for structured progress/status/cancel, and an identical start retry reuses that jobId. A different render request is refused while the project has an active or unimported job. Live jobs pin… |

### Narration & Transcription (9)

| Tool | Declared purpose |
|---|---|
| `narration_sections` | Live or desktop headless. Automatically caption identified narration sections, excluding music, intro and supporting media. Reuse exact local transcripts and caches; confirmUpload:true approves missing-source Groq uploads. mode generate or retry_failed uses durable per-source progress. Poll narration_status; narration_cancel stops the queue. |
| `narration_transcribe` | Live or desktop headless. Reuse matching local JSON first, otherwise start Groq for the exact sourceClipId with confirmUpload:true. applyCaptions:true creates native captions from exact local JSON or cloud results in both modes. Poll narration_status for cloud jobs. |
| `narration_status` | Live or desktop headless. Check the current narration job state, exact source clip, error, and transcript availability. Does not contact Groq. |
| `narration_read` | Live or desktop headless. Read a bounded page of validated timestamped phrases for the current sourceClipId. Optional includeWords:true returns word timing. No audio, credentials or API call; use narration_status first. |
| `narration_normalization_preview` | Live or desktop headless. Read and normalize the selected narration JSON in memory against its exact sourceClipId duration; report corrections and readiness without importing, modifying source, creating captions or contacting Groq. |
| `narration_import` | Live edit grant or desktop headless. Read raw word-level, segment-only, or portable local JSON for the chosen sourceClipId; auto-detect matching sidecar. confirmImport:true authorizes in-memory normalization and import; applyCaptions:true requires word timings and creates native editable karaoke captions. Segment-only is analysis-only. Original JSON never rewritten. No Groq call or upload. |
| `narration_export` | Live edit grant or desktop headless. Export the validated transcript to a project-named local JSON file; confirmExport:true. Never overwrites or uploads. |
| `narration_cancel` | Live or desktop headless. Request cancellation of the active Groq transcription, without cancelling unrelated GPU rendering or other editor jobs. |
| `narration_sync_plan` | Live or headless. Read verified cue timestamps; choose intent-specific existing animation and sound presets, align SFX to cue start and animation to nearby clip edges; compile a revision-bound recipe. Prepare/import suggested sounds before replanning. Read-only. |

### C Builder (9)

| Tool | Declared purpose |
|---|---|
| `c_builder_headless_inspect` | Headless only. Inspect a story or project package and return paged narration segments plus a complete image/video/audio inventory with stable asset IDs and a native Concat timelineTemplate. Use media_visual_previews in batches of up to 8 exact inventory paths before authoring the complete timelinePlan. The legacy intro-video list remains available separately. |
| `c_builder_headless_generate` | Headless only. Supply the inspected revision and confirm:true. With timelinePlan, strictly validate and import the complete ChatGPT-authored native Concat timeline, bypassing the keyword planner. Without timelinePlan, retain the legacy keyword planner. Saves a collision-safe native project, journals eligible used-media archival, records timeline-plan.json, and never exports. |
| `c_builder_status` | Live only, C Builder Home must be open without an editor project. Read configured inventory, profile, narration, musicSettings, musicSource, revision and generation status. Music settings and source changes invalidate the revision. |
| `c_builder_plan` | Live C Builder Home only. Save a complete validated native planning profile against builderRevision; preserves manual keyword selections and does not generate a project. |
| `c_builder_preview` | Live C Builder Home only. Build the same native shot plan used by GUI generation, including narration alignment and Supporting clips. mode=preview reuses a matching plan; mode=reroll creates and saves a new seed. Poll c_builder_status for previewReady and previewSummary. |
| `c_builder_execute` | Live C Builder Home only. Generate native project with supplied planning profile using GUI-configured inputs. Optional musicSettings controls enable/disable and normal/supporting gains in 0..1; omission preserves current GUI settings. Requires revision and explicit approval to archive used source media into used/. Returns status, not completion. |
| `c_builder_cancel` | Live C Builder Home only. Request cancellation of active native generation using the current builder revision; the saved project may remain. |
| `c_builder_retry_used` | Live C Builder Home only. Resume the pending project-wide used-media transaction across main, intro and supporting libraries. Requires current revision and explicit approval; poll c_builder_status for completion. |
| `c_builder_open_generated` | Live C Builder Home only. Open the last generated project in the editor after all used-media archival is verified. Requires current revision and explicit confirmation. |

### Presets, Templates, Overlays & Effects (16)

| Tool | Declared purpose |
|---|---|
| `preset_catalogue` | Live or Headless only; Window mode does not expose the native production catalogue. Find native animation, canvas, transition, effect, particle, caption, adjustment, typography, font, text-position, text-motion, text-highlight text-hierarchy, text-decoration, text-backdrop, sfx, overlay, overlay-asset, editing-template and project-style presets. overlay-asset rows include decoded dimensions, aspect ratio,… |
| `smart_template_library` | Live and headless. Discover editing-template in preset_catalogue with includeSettings:true, then submit its recipe to recipe_plan. Save/update full native recipes, rename/delete custom templates, or set favorite. For settings-only Project Templates use style_save/style_apply with name; style_update/style_rename/style_delete/style_favorite with id (rename also name). Discover project-style family. Style apply… |
| `caption_preset_library` | Live or Headless. Discover custom captions with preset_catalogue family caption. Save/update from sourceClipId; rename/delete by custom ID; apply to explicit clipIds replaces style, position and normalized native animation keys while preserving speech timing and text; apply requires visible, unlocked caption tracks. Generated captions and locked/hidden targets are protected. Requires confirm:true and… |
| `overlay_preset_library` | Live or headless. Save/update from explicit native overlay groupId, or set typography:true with an authored text clip or composition ID; rename/delete by custom:id; favorite sets or toggles a library item; mode=tags sets up to 32 user tags on an exact overlay or png:<asset-id>. Create reusable named collections with collection_create; add/remove stable asset IDs with collection_add/collection_remove;… |
| `overlay_gradient_edit` | Live or headless. Replace the PNG of the exact overlay image clip on a visible, unlocked track with a generated two-color gradient; preserves timing, group, transforms and animation. Confirm:true and expectedRevision required; no upload. |
| `overlay_asset_prepare` | Live and headless. Discover overlay-asset family and pass its exact asset ID; confirm:true to materialize a bundled or content-verified shared PNG, saved portable video or animated GIF/WebP, or generate a two-color gradient inside the project. Import returned path using media_import, then add its mediaId as an image or video layer in overlay_add. No timeline change or upload. |
| `sfx_library` | Live and headless. Discover family sfx in preset_catalogue, then prepare a royalty-free local WAV or set its persisted favorite flag; confirm:true. Import prepared WAV with media_import and use sfx_add in batch_edit. No upload. |
| `bulk_animation` | Live standalone requires expectedRevision: apply presetIndex 0–58 with durationSeconds and typed native settings, or in_out with independent slots (presetIndex, durationSeconds, settings); random, favorites, canvas_random, canvas_favorites, remove. Headless: same operation inside revision-bound batch_edit using its outer expectedRevision. Only original image/video clips on visible, unlocked tracks are eligible;… |
| `bulk_transition` | Live standalone requires expectedRevision; Headless uses batch_edit and its outer expectedRevision. Apply catalogue transition presetId and duration with optional normalized intensity (0..1) and numeric package settings from preset_catalogue; random, favorites or remove on explicit original incoming clip IDs; only original incoming image/video clips on visible, unlocked tracks are eligible; compound child scope… |
| `bulk_effects` | Live standalone requires expectedRevision; Headless uses batch_edit and its outer expectedRevision. Apply or remove_preset by presetId, particle, random, remove, or remove_particles. Apply/particle accept validated scalar settings. Only original image/video clips on visible, unlocked tracks are eligible; compound child scope is batch_edit-only. Explicit edits preserve unrelated effects and authored parameter… |
| `bulk_adjustment` | Live standalone requires expectedRevision; Headless uses batch_edit and its outer expectedRevision: partial transform/opacity/flips, canvas viewport adjustment, and aspect-preserving fit/fill across mixed portrait and landscape clips. Fit/fill accepts focalX/focalY in cropped-picture fractions and at as normalized clip progress; 0.5/0.5 resets to centre. Missing media references or missing/zero dimension metadata… |
| `bulk_canvas` | Live standalone requires expectedRevision; Headless uses batch_edit and its outer expectedRevision. Apply presetNumber with typed settings or remove owned presets. Only original image/video clips on visible, unlocked tracks are eligible. Headless adaptive uses authorized original source pixels; compound child scope is unsupported; preserve authored conflicts. |
| `caption_configure` | Live or headless. Apply a native cuda-caption presetId, optional fontSizePx and wordGroup min/max, to identified captions and GPU caption configuration on visible, unlocked tracks. Headless requires expectedRevision. Does not start GPU rendering. |
| `effects_list` | Every effect package this build has - id, name, kind ("effect", "filter", "audio", "transition" or "generator"), category and each parameter's key, range, default and unit - so an effect chain, a layer or a transition can be built correctly. `kind` narrows the list. |
| `template_list` | The template library: each template's folder, name and the slots (placeholder media ids) a project made from it must fill. |
| `template_instantiate` | Makes a project from a template - `template` (its folder), `location` and `name` as for `project_create` - with every slot filled by a file (`fills`: [{mediaId, file}]). Opens it and returns its summary. |

### GPU Package Preparation (3)

| Tool | Declared purpose |
|---|---|
| `gpu_zip_prepare` | Windows desktop headless only. Save current revision and prepare a local GPU-ready ZIP named after the project folder beside that folder. Never upload, start GPU or overwrite. Requires confirm:true and expectedRevision. Poll gpu_zip_status. |
| `gpu_zip_status` | Read progress, completion, verified ZIP path, bytes or error for the requested project in the current headless session. |
| `gpu_zip_cancel` | Request cooperative cancellation of the active local ZIP job. Partial files are cleaned by the packer. No remote job is affected. |

### PowerShell Automation (3)

| Tool | Declared purpose |
|---|---|
| `powershell_execute` | Windows only. Run a PowerShell script without opening a terminal window, under the current Windows user's existing privileges. path is the Scene Builder project root; workingDirectory defaults to that project and must remain inside it. Requires confirm:true. Supports foreground execution or a background job with bounded status/output and explicit cancellation. Does not elevate, change global PATH or execution… |
| `powershell_status` | Read the phase, exit code, working directory and bounded stdout/stderr tail for a PowerShell job created in this MCP process and project. |
| `powershell_stop` | Cancel a session-owned PowerShell process tree for the exact project/job ID. Does not stop unrelated PowerShell processes. |

### Export & Preview (11)

| Tool | Declared purpose |
|---|---|
| `export_start` | Starts rendering an open project's active timeline to `output` (an .mp4 path), as the window's Export does. Returns at once with a `job` id; follow it with `export_wait` or `export_status`. Optional: crf (quality, lower is better, 20 by default), preset (x264 speed, "medium"), width/height, rateNum/rateDen, codec ("h264", "hevc" or "av1"), tenBit, colorRange, hdr. One export runs at a time; another is refused as… |
| `export_status` | How an export job stands, at once: `state` ("running", "done", "cancelled" or "failed"), `stage` ("cutout", "stabilize", "video", "audio", "mux"), frames done of total, `fraction` of the stage (0-1), and once done the file and its size, or the error. |
| `export_wait` | Waits for an export job to end, up to `timeoutSeconds` (60 by default, 600 at most), reporting progress as it goes, and returns its status as `export_status` does. If it is still running when the time is up, call it again. |
| `export_cancel` | Stops a running export job at its next frame; it then ends as "cancelled". |
| `preview_frame` | Renders the true composited frame at `time` seconds on an open project's timeline and returns it as an image to look at - titles, effects and transforms included. Live and headless. Default fits within 1280 pixels; live is inline-only and bounded to 1280 per side. Headless supports larger sizes (8192 at most) or writing a PNG with output. |
| `preview_frames` | Live and Headless. Start a revision-pinned batch and wait for its ordered composited PNG samples. Up to 32 timestamps; 8 frames per call by default (batchLimit 1–32), concurrency 1–2. Every frame uses one immutable project snapshot. Returns partial results, stable frame IDs, retry/pending IDs, first-frame and per-frame timings, render/cache metrics and memory usage. |
| `media_visual_previews` | Headless accepts ordinary exact local image/video paths. Live accepts only completed HyperFrames renders created by this MCP session; each path is matched to its session job and validated inside the open project's HyperFrames/renders folder. Live previews sampled render frames, not arbitrary source-media paths. Up to 8 exact paths per call; use paths from the C Builder media inventory. Read-only. |
| `preview_frames_start` | Start a revision-pinned preview job and return its stable job ID immediately. Poll preview_frames_status for progress and partial images; use preview_frames_cancel to stop while retaining completed frames. |
| `preview_frames_status` | Read job state, progress, per-frame results and retained PNGs. Set includeFrames:false to poll metadata only, or afterIndex to fetch only newer frame images. Jobs and partial results are retained for 30 minutes while the project remains open; at most eight jobs are retained per manager. Status includes first-frame latency, per-frame elapsed time and bounded cache/result-memory usage. |
| `preview_frames_cancel` | Cancel a running preview job. Frames already completed remain available through preview_frames_status and can be resumed. |
| `preview_frames_resume` | Create a new job from a retained job: mode=failed retries only failed frames, mode=pending renders unfinished frames, and mode=all reuses valid cache entries where possible. Previously successful frames are marked reused and remain available from sourceJob. Refuses stale project revisions. |

### Analysis & Editing Plans (3)

| Tool | Declared purpose |
|---|---|
| `editing_quality` | Read-only structural findings and adjacent repeated motion and transition records. No perceptual, face, audio-content or GPU analysis. |
| `text_placement_plan` | Read-only Window, Live or Headless. Inspect actual frames with preview_frame first; supply normalized text bounds and protected rectangles for faces or important content across sampled frames. Ranks four corners and side positions; returns no recommendation if all overlap. No automatic face detection. |
| `recipe_plan` | Live or headless. Compile explicit native operations into a revision-bound atomic batch; headless supports replay-stable random and starred presets, native commands, text, color and pacing. Reject locked or generated targets. Schema and scope validation only; does not execute or verify GPU compatibility. |

## Suggested integration workflows

### Inspect before editing
1. Call `concat_version` to identify the connected build and runtime mode.
2. Call `editing_capabilities` to inspect per-tool availability and constraints.
3. Inspect/open the project using `project_list`, `project_open`, `project_summary`, or `project_get`.
4. Read the active timeline with `timeline_read`; use `clips_select` to identify target clips.
5. Validate and preview before making or accepting edits.

### Create and render a HyperFrames composition
1. Check local prerequisites with `hyperframes_doctor`.
2. Create or open the workspace with `hyperframes_project`.
3. Read source timeline context using `hyperframes_context`; prepare assets with `hyperframes_prepare_sources`.
4. Search official components with `hyperframes_catalog`; install via `hyperframes_add`, or author an editable composition using `hyperframes_compose`.
5. Run `hyperframes_check` and resolve reported findings.
6. Start with `hyperframes_render`; monitor with `hyperframes_render_status`; inspect completed output with `hyperframes_media_probe` or `hyperframes_media_filmstrip`.

### Edit and export a native timeline
1. Read the timeline and identify media, tracks, and clips.
2. Apply typed edit tools or a revision-bound `batch_edit`.
3. Validate and preview the result.
4. Start export with `export_start`; monitor using `export_status` or `export_wait`.

## Maintenance

Review this catalogue whenever the connected MCP registry changes. Keep tool identifiers, declared purposes, runtime restrictions, confirmation requirements, and revision requirements aligned with the live tool descriptions.
