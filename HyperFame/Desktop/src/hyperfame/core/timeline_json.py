"""Canonical JSON interchange and validation for the HyperFame visual timeline planner.

The project document timeline object remains the single source of truth.
This module serializes that native model to a portable JSON envelope and accepts
both the native track/clip form and the compact scene-list form.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from hyperfame.core.keyframes import normalize_keyframes
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack


SCHEMA = "hyperfame.timeline"
VERSION = 1
MAX_JSON_BYTES = 16 * 1024 * 1024
DEFAULT_REQUIREMENTS = {
    "require_visual_media": True,
    "require_narration": False,
    "minimum_duration_seconds": 0.0,
    "maximum_duration_seconds": 0.0,
    "duration_tolerance_seconds": 0.5,
}
APPROVAL_LABELS = {
    "story_flow": "Story flow reviewed",
    "visual_relevance": "Visual relevance reviewed",
    "narration_captions": "Narration and captions reviewed",
    "final_review": "Final creative review",
}
DEFAULT_APPROVALS = {key: False for key in APPROVAL_LABELS}


def _finite_number(value: Any, label: str, *, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number.")
    number = float(value)
    if not (number == number and abs(number) != float("inf")) or number < minimum:
        raise ValueError(f"{label} must be a finite number greater than or equal to {minimum}.")
    return number


def normalize_requirements(value: Any = None) -> dict[str, Any]:
    raw = {} if value is None else value
    if not isinstance(raw, dict):
        raise ValueError("Timeline requirements must be a JSON object.")
    unknown = set(raw) - set(DEFAULT_REQUIREMENTS)
    if unknown:
        raise ValueError(f"Unsupported timeline requirement fields: {', '.join(sorted(unknown))}.")
    result = dict(DEFAULT_REQUIREMENTS)
    result.update(raw)
    for key in ("require_visual_media", "require_narration"):
        if type(result[key]) is not bool:
            raise ValueError(f"Timeline requirement {key!r} must be true or false.")
    for key in ("minimum_duration_seconds", "maximum_duration_seconds", "duration_tolerance_seconds"):
        result[key] = _finite_number(result[key], key)
    minimum = result["minimum_duration_seconds"]
    maximum = result["maximum_duration_seconds"]
    if minimum and maximum and maximum < minimum:
        raise ValueError("Maximum duration cannot be less than minimum duration.")
    return result


def normalize_approvals(value: Any = None) -> dict[str, bool]:
    raw = {} if value is None else value
    if not isinstance(raw, dict):
        raise ValueError("Manual approvals must be a JSON object.")
    unknown = set(raw) - set(APPROVAL_LABELS)
    if unknown:
        raise ValueError(f"Unsupported manual approval fields: {', '.join(sorted(unknown))}.")
    result = dict(DEFAULT_APPROVALS)
    for key, item in raw.items():
        if type(item) is not bool:
            raise ValueError(f"Manual approval {key!r} must be true or false.")
        result[key] = item
    return result


def _project_assets(project: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = project.get("assets", [])
    if not isinstance(rows, list):
        raise ValueError("The active project's media inventory is invalid.")
    return {
        str(row["asset_id"]): row
        for row in rows
        if isinstance(row, dict) and row.get("asset_id")
    }


def _scene_list_to_timeline(
    timeline_data: dict[str, Any],
    settings: dict[str, Any],
    project: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    scenes = timeline_data.get("scenes")
    if not isinstance(scenes, list) or len(scenes) > 10000:
        raise ValueError("timeline.scenes must be an array with at most 10,000 scenes.")
    assets = _project_assets(project)
    fps = _finite_number(timeline_data.get("fps", settings.get("fps", 30)), "timeline.fps", minimum=1)
    if fps > 240:
        raise ValueError("Timeline frame rate cannot exceed 240 fps.")
    resolution = timeline_data.get("resolution")
    if resolution is not None:
        if not isinstance(resolution, str) or "x" not in resolution.lower():
            raise ValueError("timeline.resolution must use WIDTHxHEIGHT format.")
        try:
            width, height = (int(part.strip()) for part in resolution.lower().split("x", 1))
        except (TypeError, ValueError) as exc:
            raise ValueError("timeline.resolution must use WIDTHxHEIGHT format.") from exc
        settings = {**settings, "width": width, "height": height, "fps": fps}
    else:
        settings = {**settings, "fps": fps}

    tracks: list[TimelineTrack] = []
    clips: list[TimelineClip] = []
    track_by_kind: dict[str, TimelineTrack] = {}

    def track_for(kind: str, label: str) -> TimelineTrack:
        if kind not in track_by_kind:
            track = TimelineTrack(name=label, kind=kind, order=len(tracks))
            track.validate()
            tracks.append(track)
            track_by_kind[kind] = track
        return track_by_kind[kind]

    cursor = 0.0
    seen_scene_ids: set[str] = set()
    for index, raw in enumerate(scenes, 1):
        if not isinstance(raw, dict):
            raise ValueError(f"Scene {index} must be an object.")
        scene_id = str(raw.get("id") or f"scene-{index:04d}").strip()
        if not scene_id or scene_id in seen_scene_ids:
            raise ValueError(f"Scene {index} has a missing or duplicate id.")
        seen_scene_ids.add(scene_id)
        title = str(raw.get("title") or f"Scene {index}").strip()
        duration = _finite_number(raw.get("duration"), f"Scene {index} duration", minimum=0.001)
        start = _finite_number(raw.get("start", cursor), f"Scene {index} start")
        end = start + duration

        media_ids = raw.get("media_ids", [])
        if "media_id" in raw:
            media_ids = [raw["media_id"]] if not media_ids else media_ids
        if not isinstance(media_ids, list) or len(media_ids) > 64:
            raise ValueError(f"Scene {index} media_ids must be an array of at most 64 asset IDs.")
        transition = raw.get("transition")
        effects = raw.get("effects", [])
        if effects is None:
            effects = []
        if not isinstance(effects, list) or len(effects) > 128:
            raise ValueError(f"Scene {index} effects must be an array with at most 128 entries.")
        keyframes = normalize_keyframes(raw.get("keyframes", []))
        for media_index, asset_id_value in enumerate(media_ids, 1):
            asset_id = str(asset_id_value or "")
            asset = assets.get(asset_id)
            if asset is None:
                raise ValueError(f"Scene {index} references media ID {asset_id!r}, which is not in the active project's media inventory.")
            kind = str(asset.get("media_type") or "")
            if kind not in {"video", "image"}:
                raise ValueError(f"Scene {index} visual media {asset_id!r} must be an image or video.")
            track = track_for(kind, "Main Video" if kind == "video" else "Images")
            properties = {
                "scene_id": scene_id,
                "scene_title": title,
                "role": "visual",
                "effects": deepcopy(effects),
            }
            if transition is not None:
                properties["transition"] = deepcopy(transition)
            if keyframes:
                properties["keyframes"] = deepcopy(keyframes)
            clips.append(TimelineClip(
                asset_id=asset_id,
                track_id=track.track_id,
                start=start,
                duration=duration,
                kind=kind,
                label=title if len(media_ids) == 1 else f"{title} · Visual {media_index}",
                properties=properties,
            ))

        narration = raw.get("narration", raw.get("narration_asset_id"))
        if narration:
            narration_data = narration if isinstance(narration, dict) else {"asset_id": narration}
            narration_id = str(narration_data.get("asset_id") or "")
            narration_asset = assets.get(narration_id)
            if narration_asset is None or narration_asset.get("media_type") != "audio":
                raise ValueError(f"Scene {index} narration must reference an audio asset in the active media inventory.")
            narration_track = track_for("audio", "Narration")
            source_in = _finite_number(narration_data.get("source_in", 0), f"Scene {index} narration source_in")
            volume = _finite_number(narration_data.get("volume", 1), f"Scene {index} narration volume")
            if volume > 4:
                raise ValueError(f"Scene {index} narration volume cannot exceed 4.")
            clips.append(TimelineClip(
                asset_id=narration_id,
                track_id=narration_track.track_id,
                start=start,
                duration=duration,
                source_in=source_in,
                volume=volume,
                kind="audio",
                label=f"Narration · {title}",
                properties={"scene_id": scene_id, "role": "narration"},
            ))

        captions = raw.get("captions", [])
        if not isinstance(captions, list) or len(captions) > 1000:
            raise ValueError(f"Scene {index} captions must be an array with at most 1,000 entries.")
        for caption_index, caption in enumerate(captions, 1):
            if not isinstance(caption, dict):
                raise ValueError(f"Scene {index} caption {caption_index} must be an object.")
            text = caption.get("text")
            if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > 16384:
                raise ValueError(f"Scene {index} caption {caption_index} requires non-empty text up to 16 KiB.")
            local_start = _finite_number(caption.get("start", caption.get("start_seconds", 0)), "Caption start")
            local_end = _finite_number(caption.get("end", caption.get("end_seconds", duration)), "Caption end")
            if local_end <= local_start or local_end > duration + 0.001:
                raise ValueError(f"Scene {index} caption {caption_index} must fit inside its scene.")
            style = caption.get("style", {})
            if not isinstance(style, dict):
                raise ValueError(f"Scene {index} caption {caption_index} style must be an object.")
            caption_track = track_for("text", "Captions")
            clips.append(TimelineClip(
                asset_id=f"caption:{scene_id}:{caption_index}",
                track_id=caption_track.track_id,
                start=start + local_start,
                duration=local_end - local_start,
                kind="text",
                label=text[:80],
                properties={
                    "scene_id": scene_id,
                    "role": "caption",
                    "text": text,
                    "style": deepcopy(style),
                },
            ))
        cursor = max(cursor, end)

    timeline = TimelineDocument(
        fps=fps,
        tracks=tracks,
        clips=clips,
        duration=max(cursor, max((clip.end for clip in clips), default=0.0)),
    )
    timeline.validate()
    return timeline.to_dict(), settings


def _normalize_settings(value: Any, project: dict[str, Any], timeline_fps: float) -> dict[str, Any]:
    raw = value if isinstance(value, dict) else {}
    current = project.get("settings", {})
    if not isinstance(current, dict):
        current = {}
    width = raw.get("width", current.get("width", 1920))
    height = raw.get("height", current.get("height", 1080))
    fps = raw.get("fps", timeline_fps)
    if type(width) is not int or type(height) is not int or not (1 <= width <= 16384 and 1 <= height <= 16384):
        raise ValueError("Timeline resolution width and height must be integers between 1 and 16384.")
    fps = _finite_number(fps, "Timeline frame rate", minimum=1)
    if fps > 240:
        raise ValueError("Timeline frame rate cannot exceed 240 fps.")
    return {
        "width": width,
        "height": height,
        "fps": fps,
        "aspect_ratio": f"{width}:{height}",
    }


def _approval_fingerprint(project: dict[str, Any], requirements: dict[str, Any]) -> str:
    assets = _project_assets(project)
    c_builder = project.get("metadata", {}).get("c_builder", {})
    relevant = {
        "timeline": project.get("timeline", {}),
        "settings": project.get("settings", {}),
        "assets": sorted(
            (asset_id, row.get("path"), row.get("media_type"), row.get("duration"))
            for asset_id, row in assets.items()
        ),
        "narration": {
            key: c_builder.get(key)
            for key in ("narration_sections", "narration_cues", "preferences")
        } if isinstance(c_builder, dict) else {},
        "requirements": requirements,
    }
    encoded = json.dumps(relevant, sort_keys=True, ensure_ascii=False, allow_nan=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def planner_state(project: dict[str, Any]) -> dict[str, Any]:
    metadata = project.get("metadata", {})
    state = metadata.get("timeline_planner", {}) if isinstance(metadata, dict) else {}
    if not isinstance(state, dict):
        state = {}
    requirements = normalize_requirements(state.get("requirements"))
    approvals = normalize_approvals(state.get("manual_approvals"))
    expected = state.get("approval_fingerprint")
    current = _approval_fingerprint(project, requirements)
    stale = bool(expected) and expected != current
    if stale:
        approvals = dict(DEFAULT_APPROVALS)
    return {
        "requirements": requirements,
        "manual_approvals": approvals,
        "approval_fingerprint": current if not stale else "",
        "approvals_stale": stale,
    }


def build_timeline_payload(project: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(project, dict):
        raise ValueError("Open a HyperFame project before exporting its timeline.")
    timeline = TimelineDocument.from_dict(project.get("timeline", {}))
    timeline_data = timeline.to_dict()
    track_order = {row.track_id: row.order for row in timeline.tracks}
    timeline_data["clips"] = sorted(
        timeline_data["clips"],
        key=lambda row: (
            float(row.get("start", 0)),
            track_order.get(row.get("track_id"), 0),
            str(row.get("clip_id", "")),
        ),
    )
    state = planner_state(project)
    settings = _normalize_settings(project.get("settings"), project, timeline.fps)
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "project_id": str(project.get("project_id") or ""),
        "project_title": str(project.get("title") or ""),
        "settings": settings,
        "timeline": timeline_data,
        "requirements": state["requirements"],
        "manual_approvals": state["manual_approvals"],
    }


def normalize_timeline_payload(payload: Any, project: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Timeline JSON root must be an object.")
    if payload.get("schema") not in (None, SCHEMA):
        raise ValueError(f"Unsupported timeline JSON schema: {payload.get('schema')!r}.")
    if payload.get("schema") == SCHEMA and payload.get("version") != VERSION:
        raise ValueError(f"Unsupported {SCHEMA} version: {payload.get('version')!r}.")

    timeline_data = payload.get("timeline", payload)
    if not isinstance(timeline_data, dict):
        raise ValueError("Timeline JSON must contain a timeline object.")
    settings_source = payload.get("settings")
    if not isinstance(settings_source, dict):
        settings_source = dict(project.get("settings", {}))
        if "fps" in timeline_data:
            settings_source["fps"] = timeline_data["fps"]
    metadata_source = payload.get("metadata", {})
    planner_source = (
        metadata_source.get("timeline_planner", {})
        if isinstance(metadata_source, dict) else {}
    )
    requirements_source = payload.get("requirements", planner_source.get("requirements", {}))
    approvals_source = payload.get("manual_approvals", planner_source.get("manual_approvals", {}))

    if "scenes" in timeline_data and "clips" not in timeline_data:
        native_timeline, settings_source = _scene_list_to_timeline(
            timeline_data, settings_source if isinstance(settings_source, dict) else {}, project
        )
    else:
        native_timeline = TimelineDocument.from_dict(timeline_data).to_dict()

    settings = _normalize_settings(settings_source, project, float(native_timeline["fps"]))
    native_timeline["fps"] = settings["fps"]
    timeline = TimelineDocument.from_dict(native_timeline)
    timeline_data = timeline.to_dict()

    available_assets = _project_assets(project)
    missing = []
    for clip in timeline.clips:
        if clip.kind not in {"video", "image", "audio"}:
            continue
        if clip.asset_id not in available_assets:
            missing.append(clip.asset_id)
    if missing:
        raise ValueError(
            "Timeline references media IDs not present in the active project's media inventory: "
            + ", ".join(sorted(set(missing)))
            + ". Scan or add those assets before importing."
        )

    requirements = normalize_requirements(requirements_source)
    approvals = normalize_approvals(approvals_source)
    source_project_id = payload.get("project_id")
    active_project_id = project.get("project_id")
    if source_project_id and active_project_id and source_project_id != active_project_id:
        approvals = dict(DEFAULT_APPROVALS)
    normalized = {
        "schema": SCHEMA,
        "version": VERSION,
        "project_id": str(project.get("project_id") or ""),
        "project_title": str(project.get("title") or ""),
        "settings": settings,
        "timeline": timeline_data,
        "requirements": requirements,
        "manual_approvals": approvals,
    }
    try:
        json.dumps(normalized, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Timeline JSON contains unsupported values: {exc}") from exc
    return normalized


def load_timeline_json(path: str | Path, project: dict[str, Any]) -> dict[str, Any]:
    source = Path(path).expanduser()
    try:
        size = source.stat().st_size
        if size > MAX_JSON_BYTES:
            raise ValueError(f"Timeline JSON exceeds the {MAX_JSON_BYTES // (1024 * 1024)} MiB limit.")
        raw = json.loads(source.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read timeline JSON: {exc}") from exc
    return normalize_timeline_payload(raw, project)


def create_empty_timeline_payload(project: dict[str, Any]) -> dict[str, Any]:
    settings = _normalize_settings(project.get("settings"), project, 30.0)
    fps = settings["fps"]
    tracks = [
        TimelineTrack(name="Main Video", kind="video", order=0),
        TimelineTrack(name="Images", kind="image", order=1),
        TimelineTrack(name="Narration", kind="audio", order=2),
        TimelineTrack(name="Music", kind="audio", order=3),
        TimelineTrack(name="Captions", kind="text", order=4),
        TimelineTrack(name="Overlays", kind="overlay", order=5),
    ]
    timeline = TimelineDocument(fps=fps, tracks=tracks, clips=[], duration=0.0)
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "project_id": str(project.get("project_id") or ""),
        "project_title": str(project.get("title") or ""),
        "settings": settings,
        "timeline": timeline.to_dict(),
        "requirements": dict(DEFAULT_REQUIREMENTS),
        "manual_approvals": dict(DEFAULT_APPROVALS),
    }


def apply_timeline_payload(project: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    normalized = normalize_timeline_payload(payload, project)
    updated = deepcopy(project)
    updated["timeline"] = deepcopy(normalized["timeline"])
    settings = updated.setdefault("settings", {})
    settings.update(normalized["settings"])
    state = updated.setdefault("metadata", {}).setdefault("timeline_planner", {})
    state["schema_version"] = VERSION
    state["requirements"] = deepcopy(normalized["requirements"])
    state["manual_approvals"] = deepcopy(normalized["manual_approvals"])
    state["approval_fingerprint"] = _approval_fingerprint(updated, state["requirements"])
    return updated


def save_planner_state(
    project: dict[str, Any],
    requirements: dict[str, Any],
    approvals: dict[str, bool],
) -> dict[str, Any]:
    updated = deepcopy(project)
    normalized_requirements = normalize_requirements(requirements)
    normalized_approvals = normalize_approvals(approvals)
    previous_state = planner_state(project)
    if normalized_requirements != previous_state["requirements"]:
        normalized_approvals = dict(DEFAULT_APPROVALS)
    state = updated.setdefault("metadata", {}).setdefault("timeline_planner", {})
    state["schema_version"] = VERSION
    state["requirements"] = normalized_requirements
    state["manual_approvals"] = normalized_approvals
    state["approval_fingerprint"] = _approval_fingerprint(updated, normalized_requirements)
    return updated


def validate_project_timeline(project: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    try:
        timeline = TimelineDocument.from_dict(project.get("timeline", {}))
        state = planner_state(project)
        requirements = state["requirements"]
        approvals = state["manual_approvals"]
    except (TypeError, ValueError) as exc:
        return {
            "ready": False, "errors": [str(exc)], "warnings": [],
            "manual_pending": list(APPROVAL_LABELS.values()), "duration": 0.0, "scene_count": 0,
        }

    assets = _project_assets(project)
    visual_clips = [clip for clip in timeline.clips if clip.kind in {"video", "image"}]
    audio_clips = [clip for clip in timeline.clips if clip.kind == "audio"]
    missing_assets = sorted({
        clip.asset_id for clip in timeline.clips
        if clip.kind in {"video", "image", "audio"} and clip.asset_id not in assets
    })
    if missing_assets:
        errors.append("Missing media inventory references: " + ", ".join(missing_assets))
    for clip in timeline.clips:
        if clip.kind not in {"video", "image", "audio"}:
            continue
        asset = assets.get(clip.asset_id)
        if asset is None:
            continue
        if asset.get("media_type") != clip.kind:
            errors.append(
                f"Media type mismatch for {asset.get('filename') or clip.asset_id}: "
                f"timeline expects {clip.kind}, inventory reports {asset.get('media_type')}."
            )
        path = asset.get("path")
        if path and not Path(str(path)).expanduser().is_file():
            errors.append(f"Media file is unavailable: {asset.get('filename') or clip.asset_id}")
        source_duration = asset.get("duration")
        if source_duration is not None and clip.kind in {"video", "audio"}:
            try:
                available = float(source_duration)
            except (TypeError, ValueError):
                available = 0.0
            required = clip.source_in + clip.duration * clip.playback_rate
            if available > 0 and required > available + 0.001:
                errors.append(
                    f"Clip source range exceeds media duration: {asset.get('filename') or clip.asset_id}"
                )
    if requirements["require_visual_media"] and not visual_clips:
        errors.append("At least one image or video scene is required.")
    track_names = {track.track_id: track.name.casefold() for track in timeline.tracks}
    if requirements["require_narration"] and not any(
        clip.kind == "audio" and (
            (clip.properties or {}).get("role") in {"narration", "intro_narration"}
            or "narrat" in track_names.get(clip.track_id, "")
        )
        for clip in audio_clips
    ):
        errors.append("A narration audio clip is required.")
    duration = timeline.duration
    tolerance = requirements["duration_tolerance_seconds"]
    minimum = requirements["minimum_duration_seconds"]
    maximum = requirements["maximum_duration_seconds"]
    if minimum and duration + tolerance < minimum:
        errors.append(f"Timeline is shorter than the required minimum of {minimum:.2f}s.")
    if maximum and duration - tolerance > maximum:
        errors.append(f"Timeline exceeds the required maximum of {maximum:.2f}s.")
    if not timeline.clips:
        warnings.append("Timeline is empty. Add scenes before preview or export.")
    if state["approvals_stale"]:
        warnings.append("Manual approvals were reset because the timeline or media inventory changed.")
    manual_pending = [
        label for key, label in APPROVAL_LABELS.items() if not approvals.get(key, False)
    ]
    if manual_pending:
        warnings.append("Manual review is incomplete.")
    return {
        "ready": not errors and not manual_pending,
        "errors": errors,
        "warnings": warnings,
        "manual_pending": manual_pending,
        "duration": duration,
        "scene_count": len(visual_clips),
        "timeline_clip_count": len(timeline.clips),
    }


def write_timeline_json(path: str | Path, payload: dict[str, Any]) -> Path:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temporary = target.with_suffix(target.suffix + ".tmp")
    try:
        temporary.write_text(encoded, encoding="utf-8")
        os.replace(temporary, target)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise ValueError(f"Unable to write timeline JSON: {exc}") from exc
    return target
