# HyperFame Timeline JSON — Version 1

## Purpose

The Timeline Planner uses JSON as its authoritative editing data. The active project's `hyperfame.project.json` stores the canonical timeline object under `timeline`. The standalone `hyperfame.timeline` JSON file is a portable import/export representation of that same model; it is not a second editing database.

The visual storyboard is a view of the JSON timeline. Scene ordering, timing, track assignment, media references, clip properties, captions, effects and keyframes are read from and written back to the active project's timeline object.

## Main workflow

1. Create a new empty timeline in the active project, or import a timeline JSON file.
2. HyperFame validates the JSON schema, timeline model and media IDs against the active project's media inventory.
3. The Planner displays visual scene cards sorted by timeline start time.
4. Editing a scene updates the active project's native timeline JSON.
5. Automatic requirements and manual approvals are checked separately.
6. The embedded Browser Preview reads the same active project.
7. Export & Queue uses the same project data and reports renderer-specific limitations before submission.

## Canonical export format

The canonical export format is versioned and uses the native renderer-neutral track/clip model:

```json
{
  "schema": "hyperfame.timeline",
  "version": 1,
  "project_id": "project-uuid",
  "project_title": "Sports Documentary",
  "settings": {
    "width": 1920,
    "height": 1080,
    "fps": 30,
    "aspect_ratio": "1920:1080"
  },
  "timeline": {
    "version": 1,
    "fps": 30,
    "duration": 15,
    "tracks": [
      {
        "track_id": "track-video",
        "name": "Main Video",
        "kind": "video",
        "order": 0,
        "muted": false,
        "visible": true,
        "locked": false
      }
    ],
    "clips": [
      {
        "clip_id": "clip-opening",
        "asset_id": "asset-id-from-media-inventory",
        "track_id": "track-video",
        "kind": "video",
        "start": 0,
        "duration": 15,
        "source_in": 0,
        "playback_rate": 1,
        "volume": 1,
        "opacity": 1,
        "label": "Opening",
        "properties": {
          "role": "visual",
          "transition": "fade",
          "effects": [],
          "keyframes": []
        }
      }
    ]
  },
  "requirements": {
    "require_visual_media": true,
    "require_narration": false,
    "minimum_duration_seconds": 0,
    "maximum_duration_seconds": 0,
    "duration_tolerance_seconds": 0.5
  },
  "manual_approvals": {
    "story_flow": false,
    "visual_relevance": false,
    "narration_captions": false,
    "final_review": false
  }
}
```

The canonical `tracks` and `clips` fields are the exact native timeline model. Clip `start` values determine ordering and absolute position; all time values are seconds. Clips may overlap when the project composition requires layered media, audio, captions or overlays.

## Compact scene-list import

For hand-authored timelines, version 1 also accepts a compact `timeline.scenes` array. HyperFame converts it into native tracks and clips before saving. This is an import form; canonical exports use the native `tracks` and `clips` representation.

```json
{
  "schema": "hyperfame.timeline",
  "version": 1,
  "settings": { "width": 1920, "height": 1080, "fps": 30 },
  "timeline": {
    "fps": 30,
    "resolution": "1920x1080",
    "scenes": [
      {
        "id": "scene-001",
        "title": "Opening",
        "duration": 15,
        "media_ids": ["asset-id-from-media-inventory"],
        "narration": "audio-asset-id",
        "captions": [
          { "text": "Opening title", "start": 0, "end": 4, "style": {} }
        ],
        "transition": "fade",
        "effects": [],
        "keyframes": []
      }
    ]
  }
}
```

- `start` is optional; when omitted, the scene begins after the previous scene.
- `media_ids` may contain one or more existing image/video asset IDs. `media_id` is accepted as a single-ID shorthand.
- `narration` may be an audio asset ID or an object with `asset_id`, `source_in` and `volume`.
- Caption start/end values are local to the scene and must fit inside its duration.
- `transition`, `effects` and `keyframes` are stored as scene clip properties. Keyframes are normalized by the native keyframe validator.

## Media inventory contract

Timeline JSON references media by stable `asset_id` only. Import does not copy, move, rename or download media. Every video, image or audio reference must already exist in the active project's media inventory. If a reference is missing, import is rejected before the active timeline is changed.

Caption/text clips use native text properties and do not require a media inventory entry. Local file paths are not accepted as substitutes for media IDs.

## Automatic requirements

The requirements object supports:

| Field | Meaning |
|---|---|
| `require_visual_media` | Require at least one video or image clip. |
| `require_narration` | Require an audio clip identified as narration. |
| `minimum_duration_seconds` | Minimum total timeline duration; 0 disables the check. |
| `maximum_duration_seconds` | Maximum total timeline duration; 0 disables the check. |
| `duration_tolerance_seconds` | Allowed duration tolerance around min/max values. |

Validation also checks timeline structure, media references, source file availability and known video/audio source ranges.

## Manual approvals

Manual approvals are separate from automatic checks:

- `story_flow`
- `visual_relevance`
- `narration_captions`
- `final_review`

All four must be approved for the Planner to report Ready. Approval fingerprints include the timeline, media inventory, project settings, narration/cue data and requirements. If relevant project content changes, previous approvals are treated as stale and must be reviewed again.

## Safety and compatibility

- JSON import is limited to 16 MiB.
- Timeline and media IDs are validated before the active project is updated.
- Unsupported schema versions are rejected.
- Imported project IDs never replace the active project's identity.
- Project media files are never changed by timeline import/export.
- Export adapters remain responsible for checking their own feature compatibility. A valid timeline JSON does not imply that every renderer supports every effect or keyframe.
- The optional HyperFrames and remote GPU Worker integrations remain optional; ordinary project editing does not depend on them.


## Editing catalogue export

In Pre-Process → Media Inventory, scan the active project and choose **Register & Export JSON**.
The resulting project-local `media-inventory.json` uses schema
`hyperfame.media_inventory`, version 1, with project settings, seconds as the time unit,
and categorized asset arrays. Every exported `asset_id` is registered in the active
project, so timeline scenes and native clips can reference it directly.

- Images, B-roll, supporting clips (including S1C1-style names), narration sections,
  music, intro/outro, sound effects, overlays and other audio are grouped separately.
- Entries include portable relative paths, media type, source duration for timed media,
  applicable visual dimensions, FPS, audio presence, keywords and timeline use counts.
- Sectioned narration includes verified section timing, clip insertion identifiers and
  existing section-local transcript cues when the manifest/transcript matches the audio.
  The assembled narration is included only if individual sections are unavailable.
- Temporary, proxy, preview, export and diagnostic files are not editing candidates.
  A generated HyperFrames asset is included only when it is registered as project media.
- The scan is read-only. Register & Export adds or refreshes scanned asset records
  through the project's undoable document update; it does not change the timeline or
  rewrite source media. It never reconnects a missing asset by filename alone.
- CSV is a review aid; use the registered JSON export as the source of timeline asset IDs.
  The separate headless diagnostic inventory remains unchanged.
