"""Translate HyperFame's renderer-neutral project into native Concat JSON.

This adapter is intentionally fail-closed. It does not implement a renderer or
invent a second project format; the original Concat GPU validator remains the
authority for native render semantics.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from hyperfame.core.timeline import TimelineDocument, TimelineError


class GPUCompatibilityError(ValueError):
    """The active HyperFame project cannot be represented by the GPU contract."""


_NATIVE_CLIP_FIELDS = {
    "background", "blend", "canvasViewportV1", "crop", "fadeIn", "fadeOut",
    "filters", "flipH", "flipV", "generatedMotionV1", "keys", "mask", "muted",
    "offsetX", "offsetY", "preservePitch", "rotation", "scale", "shape",
    "speedCurve", "stretchX", "stretchY", "text", "transitionIn", "videoEffects",
}
_EDITOR_ONLY_PROPERTIES = {"generated_by", "cue_index"}


def _asset_path(root: Path, value: Any, asset_id: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise GPUCompatibilityError(f"Asset {asset_id} has no media path.")
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise GPUCompatibilityError(f"Media for asset {asset_id} is unavailable: {value}") from exc
    if not resolved.is_file():
        raise GPUCompatibilityError(f"Media for asset {asset_id} is not a file: {resolved}")
    return resolved


def build_concat_manifest(project_root: str | Path, project: dict[str, Any]) -> dict[str, Any]:
    """Build a native Concat manifest without mutating the HyperFame project."""
    root = Path(project_root).expanduser().resolve(strict=True)
    if not isinstance(project, dict):
        raise GPUCompatibilityError("HyperFame project must be a JSON object.")
    if project.get("schema_version") != 1:
        raise GPUCompatibilityError("Unsupported HyperFame project schema version.")

    settings = project.get("settings")
    if not isinstance(settings, dict):
        raise GPUCompatibilityError("Project settings are missing.")
    width = settings.get("width")
    height = settings.get("height")
    fps = settings.get("fps", 30.0)
    if (type(width) is not int or type(height) is not int
            or width != 1920 or height != 1080
            or type(fps) not in (int, float) or not math.isfinite(fps)
            or not math.isclose(float(fps), 30.0, abs_tol=1e-9)):
        raise GPUCompatibilityError(
            "The original GPU worker accepts only 1920x1080, 30 fps, SDR projects."
        )

    raw_timeline = project.get("timeline", {})
    if not isinstance(raw_timeline, dict):
        raise GPUCompatibilityError("HyperFame timeline must be an object.")
    unsupported_timeline_fields = set(raw_timeline) - {"version", "fps", "duration", "tracks", "clips"}
    if unsupported_timeline_fields:
        names = ", ".join(sorted(str(name) for name in unsupported_timeline_fields))
        raise GPUCompatibilityError(
            f"Timeline contains fields not mapped to the Concat worker: {names}."
        )
    try:
        timeline = TimelineDocument.from_dict(raw_timeline)
    except (TimelineError, TypeError, ValueError) as exc:
        raise GPUCompatibilityError(f"Invalid HyperFame timeline: {exc}") from exc
    if timeline.version != 1:
        raise GPUCompatibilityError(f"Unsupported HyperFame timeline version: {timeline.version}.")
    if not timeline.clips:
        raise GPUCompatibilityError("The active timeline contains no clips.")
    if not math.isclose(timeline.fps, float(fps), abs_tol=1e-9):
        raise GPUCompatibilityError("Project and timeline frame rates do not match.")
    last_clip_end = max(clip.end for clip in timeline.clips)
    if timeline.duration > last_clip_end + (1.0 / timeline.fps):
        raise GPUCompatibilityError(
            "The declared timeline has trailing blank duration that the current Concat adapter cannot represent."
        )

    raw_assets = project.get("assets")
    if not isinstance(raw_assets, list):
        raise GPUCompatibilityError("Project assets must be a list.")
    assets: dict[str, dict[str, Any]] = {}
    for item in raw_assets:
        if not isinstance(item, dict):
            raise GPUCompatibilityError("Invalid project asset record.")
        ident = item.get("asset_id")
        if not isinstance(ident, str) or not ident or ident in assets:
            raise GPUCompatibilityError("Project contains a missing or duplicate asset ID.")
        assets[ident] = item

    tracks = []
    track_ids = set()
    for track in sorted(timeline.tracks, key=lambda item: item.order):
        if track.track_id in track_ids:
            raise GPUCompatibilityError(f"Duplicate track ID: {track.track_id}")
        track_ids.add(track.track_id)
        tracks.append({
            "id": track.track_id,
            "name": track.name,
            "kind": track.kind,
            "visible": bool(track.visible),
            "muted": bool(track.muted),
        })

    media: list[dict[str, Any]] = []
    media_ids: set[str] = set()
    clips: list[dict[str, Any]] = []
    for clip in timeline.clips:
        if clip.kind not in {"video", "image", "audio"}:
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} uses unsupported HyperFame kind '{clip.kind}'. "
                "Text, overlay and shape clips are not silently flattened."
            )
        if clip.track_id not in track_ids:
            raise GPUCompatibilityError(f"Clip {clip.clip_id} references an unknown track.")
        asset = assets.get(clip.asset_id)
        if asset is None:
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} references missing asset {clip.asset_id}."
            )
        media_type = asset.get("media_type")
        if media_type != clip.kind:
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} is {clip.kind}, but asset {clip.asset_id} is {media_type}."
            )
        path = _asset_path(root, asset.get("path"), clip.asset_id)
        if clip.kind == "image" and path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
            raise GPUCompatibilityError(
                f"Image {path.name} is not JPEG or PNG; the worker does not accept this still-image format."
            )
        if clip.asset_id not in media_ids:
            media_ids.add(clip.asset_id)
            media_item = {
                "id": clip.asset_id,
                "kind": clip.kind,
                "path": str(path),
            }
            if asset.get("duration") is not None:
                media_item["duration"] = asset["duration"]
            if asset.get("has_audio") is not None:
                media_item["hasAudio"] = bool(asset["has_audio"])
            if asset.get("has_video") is not None:
                media_item["hasVideo"] = bool(asset["has_video"])
            media.append(media_item)

        properties = clip.properties or {}
        if not isinstance(properties, dict):
            raise GPUCompatibilityError(f"Clip {clip.clip_id} properties must be an object.")
        unknown = set(properties) - _NATIVE_CLIP_FIELDS - _EDITOR_ONLY_PROPERTIES
        if unknown:
            names = ", ".join(sorted(str(name) for name in unknown))
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} contains properties not mapped to the Concat worker: {names}."
            )

        converted = {
            "id": clip.clip_id,
            "kind": clip.kind,
            "trackId": clip.track_id,
            "mediaId": clip.asset_id,
            "start": float(clip.start),
            "duration": float(clip.duration),
            "sourceStart": float(clip.source_in),
            "speed": float(clip.playback_rate),
            "volume": float(clip.volume),
            "opacity": float(clip.opacity),
            "preservePitch": True,
            "fadeIn": 0.0,
            "fadeOut": 0.0,
            "offsetX": 0.0,
            "offsetY": 0.0,
            "rotation": 0.0,
            "scale": 1.0,
            "filters": [],
            "videoEffects": [],
        }
        for key in _NATIVE_CLIP_FIELDS:
            if key in properties:
                converted[key] = properties[key]
        clips.append(converted)

    manifest = {
        "version": 1,
        "video": {
            "width": 1920,
            "height": 1080,
            "rateNum": 30,
            "rateDen": 1,
            "colorSpace": "sdr",
        },
        "media": media,
        "tracks": tracks,
        "clips": clips,
        "background": {"kind": "none"},
    }
    try:
        json.dumps(manifest, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise GPUCompatibilityError(f"Project contains non-serializable render properties: {exc}") from exc
    return manifest
