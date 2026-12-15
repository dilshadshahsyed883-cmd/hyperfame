"""Partial, loss-aware bridge for native Concat concat.json documents.

The bridge maps the active native timeline into HyperFame's editable timeline
model and retains the original document/clip payloads so unsupported native
fields survive a JSON round-trip. It never copies or rewrites referenced media.
"""

from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
import json
from math import isfinite
from pathlib import Path
from typing import Any
from uuid import uuid4

from hyperfame.core.media_library import MediaAsset
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack


NATIVE_VERSION = 1
MEDIA_KINDS = {"video", "audio", "image"}
CLIP_KINDS = {"video", "audio", "image", "text", "layer", "shape"}


def _number(value: Any, label: str, default: float, *, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        result = default
    if not isfinite(result):
        result = default
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result


def _frame_rate(video: dict) -> float:
    numerator = _number(video.get("rateNum"), "rateNum", 30.0, minimum=1.0)
    denominator = _number(video.get("rateDen"), "rateDen", 1.0, minimum=1.0)
    return numerator / denominator


def _frame_rate_pair(fps: float) -> tuple[int, int]:
    fraction = Fraction(float(fps)).limit_denominator(1001)
    return max(1, fraction.numerator), max(1, fraction.denominator)


def _active_native_timeline(document: dict) -> dict:
    timelines = document.get("timelines")
    if isinstance(timelines, list) and timelines:
        active_id = document.get("activeTimelineId")
        active = next(
            (row for row in timelines if isinstance(row, dict) and row.get("id") == active_id),
            None,
        )
        if active is None:
            active = next((row for row in timelines if isinstance(row, dict)), None)
        if active is None:
            raise ValueError("Native Concat document contains no readable timeline.")
        return active
    return {
        "id": str(document.get("activeTimelineId") or "TL1"),
        "name": "Timeline 1",
        "video": deepcopy(document.get("video") or {}),
        "tracks": deepcopy(document.get("tracks") or []),
        "clips": deepcopy(document.get("clips") or []),
    }


def _media_asset(row: dict, source_root: Path) -> MediaAsset:
    media_id = row.get("id")
    if not isinstance(media_id, str) or not media_id.strip():
        raise ValueError("Every native Concat media item must have a non-empty id.")
    kind = str(row.get("kind") or "video").casefold()
    if kind not in MEDIA_KINDS:
        raise ValueError(f"Unsupported native media kind {kind!r} for {media_id}.")
    raw_path = row.get("path") or row.get("name") or media_id
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError(f"Native media {media_id} has no usable path.")
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = source_root / path
    path = path.resolve()
    try:
        relative = path.relative_to(source_root).as_posix()
    except ValueError:
        relative = path.name
    try:
        size_bytes = path.stat().st_size if path.is_file() else 0
    except OSError:
        size_bytes = 0
    duration_value = row.get("duration")
    duration = None if duration_value is None else _number(duration_value, "duration", 0.0, minimum=0.0)
    width_value = row.get("width")
    height_value = row.get("height")
    frame_rate_value = row.get("frameRate")
    return MediaAsset(
        asset_id=media_id,
        path=str(path),
        relative_path=relative,
        filename=str(row.get("name") or path.name),
        media_type=kind,
        extension=path.suffix.casefold(),
        size_bytes=size_bytes,
        duration=duration,
        width=int(width_value) if isinstance(width_value, (int, float)) and width_value > 0 else None,
        height=int(height_value) if isinstance(height_value, (int, float)) and height_value > 0 else None,
        frame_rate=_number(frame_rate_value, "frameRate", 0.0, minimum=0.0) or None,
        has_audio=bool(row.get("hasAudio", False)),
        has_video=kind == "video",
    )


def import_concat_document(
    source_path: str | Path,
    project_root: str | Path,
    project: dict,
) -> tuple[dict, list[MediaAsset]]:
    """Import the active timeline from a native Concat version-1 JSON file."""
    source = Path(source_path).expanduser()
    if source.is_symlink():
        raise ValueError("Native Concat project files cannot be symbolic links.")
    source = source.resolve()
    if not source.is_file():
        raise ValueError(f"Native Concat project file was not found: {source}")
    try:
        document = json.loads(source.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read native Concat project: {exc}") from exc
    if not isinstance(document, dict):
        raise ValueError("Native Concat document must be a JSON object.")
    if document.get("concat") != "0.1.0" or type(document.get("version")) is not int or document.get("version") != NATIVE_VERSION:
        raise ValueError("Only native Concat concat.json version 1 documents are supported.")

    media_rows = document.get("media", [])
    if not isinstance(media_rows, list):
        raise ValueError("Native Concat media must be an array.")
    assets: list[MediaAsset] = []
    asset_ids: set[str] = set()
    for row in media_rows:
        if not isinstance(row, dict):
            raise ValueError("Native Concat media entries must be objects.")
        asset = _media_asset(row, source.parent)
        if asset.asset_id in asset_ids:
            raise ValueError(f"Duplicate native media id: {asset.asset_id}")
        asset_ids.add(asset.asset_id)
        assets.append(asset)

    native_timeline = _active_native_timeline(document)
    native_video = native_timeline.get("video") or document.get("video") or {}
    if not isinstance(native_video, dict):
        native_video = {}
    fps = _frame_rate(native_video)
    width = int(_number(native_video.get("width"), "width", 1920.0, minimum=1.0, maximum=16_384.0))
    height = int(_number(native_video.get("height"), "height", 1080.0, minimum=1.0, maximum=16_384.0))

    track_rows = native_timeline.get("tracks", [])
    clip_rows = native_timeline.get("clips", [])
    if not isinstance(track_rows, list) or not isinstance(clip_rows, list):
        raise ValueError("Native Concat timeline tracks and clips must be arrays.")
    if len(track_rows) > 512 or len(clip_rows) > 100_000:
        raise ValueError("Native Concat timeline exceeds safe import limits.")

    raw_track_by_id: dict[str, dict] = {}
    clip_kinds_by_track: dict[str, set[str]] = {}
    for row in clip_rows:
        if not isinstance(row, dict):
            continue
        track_id = str(row.get("trackId") or "")
        kind = str(row.get("kind") or "video").casefold()
        clip_kinds_by_track.setdefault(track_id, set()).add(kind)

    tracks: list[TimelineTrack] = []
    track_ids: set[str] = set()
    for index, row in enumerate(track_rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Native Concat track {index} must be an object.")
        track_id = str(row.get("id") or f"T{index}")
        if track_id in track_ids:
            raise ValueError(f"Duplicate native track id: {track_id}")
        track_ids.add(track_id)
        raw_track_by_id[track_id] = deepcopy(row)
        kinds = clip_kinds_by_track.get(track_id, set())
        track_kind = (
            "audio" if kinds and kinds <= {"audio"}
            else "text" if kinds and kinds <= {"text"}
            else "overlay" if kinds and kinds <= {"layer", "shape"}
            else "video"
        )
        tracks.append(TimelineTrack(
            name=str(row.get("name") or f"Track {index}"),
            kind=track_kind,
            track_id=track_id,
            muted=bool(row.get("muted", False)),
            visible=bool(row.get("visible", True)),
            locked=bool(row.get("locked", False)),
            order=index - 1,
        ))
    if not tracks:
        tracks.append(TimelineTrack(name="Track 1", track_id="T1", order=0))
        track_ids.add("T1")

    clips: list[TimelineClip] = []
    clip_ids: set[str] = set()
    for index, row in enumerate(clip_rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Native Concat clip {index} must be an object.")
        native_kind = str(row.get("kind") or "video").casefold()
        if native_kind not in CLIP_KINDS:
            raise ValueError(f"Unsupported native clip kind {native_kind!r}.")
        clip_kind = "overlay" if native_kind in {"layer", "shape"} else native_kind
        clip_id = str(row.get("id") or f"c{index}")
        if clip_id in clip_ids:
            clip_id = f"{clip_id}-{uuid4().hex[:8]}"
        clip_ids.add(clip_id)
        track_id = str(row.get("trackId") or tracks[0].track_id)
        if track_id not in track_ids:
            recovered = TimelineTrack(
                name=f"Recovered {track_id}",
                track_id=track_id,
                order=len(tracks),
            )
            tracks.append(recovered)
            track_ids.add(track_id)
            raw_track_by_id[track_id] = {"id": track_id, "visible": True, "muted": False}
        media_id = str(row.get("mediaId") or "")
        if media_id and media_id not in asset_ids:
            raise ValueError(f"Native Concat clip {clip_id} references missing media id: {media_id}")
        asset_id = media_id or f"concat-native:{clip_id}"
        start = _number(row.get("start"), "clip start", 0.0, minimum=0.0)
        duration = _number(row.get("duration"), "clip duration", 0.0, minimum=0.0)
        if duration <= 0:
            raise ValueError(f"Native Concat clip {clip_id} has no positive duration.")
        source_in = _number(row.get("sourceStart"), "sourceStart", 0.0, minimum=0.0)
        playback_rate = _number(row.get("speed"), "speed", 1.0, minimum=0.01, maximum=100.0)
        volume = _number(row.get("volume"), "volume", 1.0, minimum=0.0, maximum=4.0)
        opacity = _number(row.get("opacity"), "opacity", 1.0, minimum=0.0, maximum=1.0)
        properties = {
            "concat_native_clip": deepcopy(row),
            "concat_native_kind": native_kind,
            "concat_native_media_id": media_id,
        }
        clips.append(TimelineClip(
            asset_id=asset_id,
            track_id=track_id,
            start=start,
            duration=duration,
            kind=clip_kind,
            clip_id=clip_id,
            source_in=source_in,
            playback_rate=playback_rate,
            volume=volume,
            opacity=opacity,
            label=str(row.get("name") or clip_id),
            properties=properties,
        ))

    timeline = TimelineDocument(
        fps=fps,
        tracks=tracks,
        clips=clips,
        duration=max((clip.end for clip in clips), default=0.0),
        version=1,
    )
    timeline.validate()

    updated = deepcopy(project)
    updated["title"] = str(document.get("name") or source.stem or "Imported Concat Project")
    settings = updated.setdefault("settings", {})
    settings.update({
        "width": width,
        "height": height,
        "fps": fps,
        "aspect_ratio": f"{width}:{height}",
    })
    updated["assets"] = [asset.to_dict() for asset in assets]
    updated["timeline"] = timeline.to_dict()
    metadata = updated.setdefault("metadata", {})
    metadata["concat_bridge"] = {
        "source_path": str(source),
        "active_timeline_id": str(native_timeline.get("id") or document.get("activeTimelineId") or "TL1"),
        "document": deepcopy(document),
        "active_tracks": raw_track_by_id,
    }
    return updated, assets


def _native_video(current: dict, width: int, height: int, fps: float) -> dict:
    video = deepcopy(current) if isinstance(current, dict) else {}
    rate_num, rate_den = _frame_rate_pair(fps)
    video.update({
        "width": int(width),
        "height": int(height),
        "rateNum": rate_num,
        "rateDen": rate_den,
    })
    return video


def _native_track(track: TimelineTrack, original: dict | None) -> dict:
    row = deepcopy(original) if isinstance(original, dict) else {}
    row.update({
        "id": track.track_id,
        "visible": bool(track.visible),
        "muted": bool(track.muted),
        "name": track.name,
        "hyperfameKind": track.kind,
    })
    return row


def _native_clip(clip: TimelineClip) -> dict:
    properties = clip.properties if isinstance(clip.properties, dict) else {}
    original = properties.get("concat_native_clip")
    row = deepcopy(original) if isinstance(original, dict) else {}
    original_kind = properties.get("concat_native_kind")
    native_kind = (
        clip.kind if clip.kind != "overlay"
        else original_kind if original_kind in {"layer", "shape"}
        else "layer"
    )
    media_id = properties.get("concat_native_media_id")
    if not media_id:
        media_id = "" if native_kind in {"text", "layer", "shape"} else clip.asset_id
    row.update({
        "id": clip.clip_id,
        "trackId": clip.track_id,
        "mediaId": str(media_id or ""),
        "name": clip.label,
        "kind": native_kind,
        "start": float(clip.start),
        "duration": float(clip.duration),
        "sourceStart": float(clip.source_in),
        "volume": float(clip.volume),
        "opacity": float(clip.opacity),
        "speed": float(clip.playback_rate),
    })
    return row


def export_concat_document(
    project: dict,
    destination: str | Path,
) -> Path:
    """Export the active HyperFame timeline to native Concat concat.json v1."""
    timeline = TimelineDocument.from_dict(project.get("timeline", {}))
    settings = project.get("settings", {})
    width = int(_number(settings.get("width"), "width", 1920.0, minimum=1.0, maximum=16_384.0))
    height = int(_number(settings.get("height"), "height", 1080.0, minimum=1.0, maximum=16_384.0))
    fps = _number(settings.get("fps", timeline.fps), "fps", timeline.fps, minimum=1.0, maximum=240.0)
    bridge = project.get("metadata", {}).get("concat_bridge", {})
    original_doc = bridge.get("document") if isinstance(bridge, dict) else None
    document = deepcopy(original_doc) if isinstance(original_doc, dict) else {
        "concat": "0.1.0",
        "version": NATIVE_VERSION,
        "name": str(project.get("title") or "HyperFame Project"),
        "video": {},
        "media": [],
        "tracks": [],
        "clips": [],
        "fonts": [],
        "timelines": [],
        "activeTimelineId": "TL1",
    }
    document["concat"] = "0.1.0"
    document["version"] = NATIVE_VERSION
    document["name"] = str(project.get("title") or document.get("name") or "HyperFame Project")

    original_media = document.get("media") if isinstance(document.get("media"), list) else []
    media_by_id = {
        str(row.get("id")): row
        for row in original_media if isinstance(row, dict) and row.get("id")
    }
    native_media = []
    for asset in project.get("assets", []):
        if not isinstance(asset, dict):
            continue
        asset_id = str(asset.get("asset_id") or "")
        if not asset_id or asset_id.startswith("concat-native:"):
            continue
        kind = str(asset.get("media_type") or "video").casefold()
        if kind not in MEDIA_KINDS:
            continue
        row = deepcopy(media_by_id.get(asset_id, {}))
        row.update({
            "id": asset_id,
            "path": str(asset.get("path") or ""),
            "name": str(asset.get("filename") or Path(str(asset.get("path") or asset_id)).name),
            "kind": kind,
            "hasAudio": bool(asset.get("has_audio", False)),
        })
        for key, asset_key in (("duration", "duration"), ("width", "width"), ("height", "height"), ("frameRate", "frame_rate")):
            value = asset.get(asset_key)
            if value is None:
                row.pop(key, None)
            else:
                row[key] = value
        native_media.append(row)
    document["media"] = native_media

    timelines = document.get("timelines")
    if not isinstance(timelines, list):
        timelines = []
    active_id = str(
        (bridge.get("active_timeline_id") if isinstance(bridge, dict) else None)
        or document.get("activeTimelineId")
        or "TL1"
    )
    active_index = next(
        (index for index, row in enumerate(timelines) if isinstance(row, dict) and row.get("id") == active_id),
        None,
    )
    if active_index is None:
        timelines.append({
            "id": active_id,
            "name": "Timeline 1",
            "video": {},
            "tracks": [],
            "clips": [],
        })
        active_index = len(timelines) - 1
    active = deepcopy(timelines[active_index])
    active["id"] = active_id
    active.setdefault("name", "Timeline 1")
    active["video"] = _native_video(active.get("video") or document.get("video"), width, height, fps)

    original_tracks = active.get("tracks") if isinstance(active.get("tracks"), list) else []
    tracks_by_id = {
        str(row.get("id")): row for row in original_tracks
        if isinstance(row, dict) and row.get("id")
    }
    active["tracks"] = [_native_track(track, tracks_by_id.get(track.track_id)) for track in timeline.tracks]
    active["clips"] = [_native_clip(clip) for clip in timeline.clips]
    timelines[active_index] = active
    document["timelines"] = timelines
    document["activeTimelineId"] = active_id
    document["video"] = deepcopy(active["video"])
    document["tracks"] = deepcopy(active["tracks"])
    document["clips"] = deepcopy(active["clips"])

    path = Path(destination).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
    return path
