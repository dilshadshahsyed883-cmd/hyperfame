"""Non-destructive editing operations for the native timeline model."""

from __future__ import annotations

from copy import deepcopy
from math import isfinite
import uuid

from hyperfame.core.keyframes import evaluate_keyframes, normalize_keyframes
from hyperfame.core.timeline import (
    TimelineClip,
    TimelineDocument,
    TimelineError,
    TimelineTrack,
)


def _refresh_duration(timeline: TimelineDocument) -> None:
    timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)


def snap_to_frame(seconds: float, fps: float) -> float:
    """Snap a time value to the nearest frame boundary."""
    if not isfinite(seconds) or seconds < 0:
        raise TimelineError("Timeline time must be a finite non-negative number.")
    if not isfinite(fps) or fps <= 0:
        raise TimelineError("Frame rate must be a finite positive number.")
    return round(seconds * fps) / fps


def add_track(
    timeline: TimelineDocument, name: str, *, kind: str = "video"
) -> TimelineTrack:
    """Append a new track and return it."""
    if not name.strip():
        raise TimelineError("Track name cannot be empty.")
    track = TimelineTrack(name=name.strip(), kind=kind, order=len(timeline.tracks))
    track.validate()
    timeline.tracks.append(track)
    timeline.validate()
    return track


def add_clip(timeline: TimelineDocument, clip: TimelineClip) -> TimelineClip:
    """Add a clip to an existing track."""
    if any(item.clip_id == clip.clip_id for item in timeline.clips):
        raise TimelineError(f"Clip ID already exists: {clip.clip_id}")
    clip.validate()
    if not any(track.track_id == clip.track_id for track in timeline.tracks):
        raise TimelineError(f"Unknown target track: {clip.track_id}")
    timeline.clips.append(clip)
    _refresh_duration(timeline)
    timeline.validate()
    return clip


def find_clip(timeline: TimelineDocument, clip_id: str) -> TimelineClip:
    for clip in timeline.clips:
        if clip.clip_id == clip_id:
            return clip
    raise TimelineError(f"Clip not found: {clip_id}")


def move_clip(
    timeline: TimelineDocument,
    clip_id: str,
    *,
    start: float,
    track_id: str | None = None,
    snap: bool = True,
) -> TimelineClip:
    """Move a clip in time and optionally to another track."""
    clip = find_clip(timeline, clip_id)
    target_start = snap_to_frame(start, timeline.fps) if snap else float(start)
    if not isfinite(target_start) or target_start < 0:
        raise TimelineError("Clip start must be finite and non-negative.")
    if track_id is not None and not any(
        track.track_id == track_id for track in timeline.tracks
    ):
        raise TimelineError(f"Unknown target track: {track_id}")
    clip.start = target_start
    if track_id is not None:
        clip.track_id = track_id
    _refresh_duration(timeline)
    timeline.validate()
    return clip


def trim_clip(
    timeline: TimelineDocument,
    clip_id: str,
    *,
    source_in: float | None = None,
    duration: float | None = None,
    snap: bool = True,
) -> TimelineClip:
    """Change a clip's source in-point and/or visible duration."""
    clip = find_clip(timeline, clip_id)
    if source_in is not None:
        value = snap_to_frame(source_in, timeline.fps) if snap else float(source_in)
        if not isfinite(value) or value < 0:
            raise TimelineError("Source in-point must be finite and non-negative.")
        clip.source_in = value
    if duration is not None:
        value = snap_to_frame(duration, timeline.fps) if snap else float(duration)
        if not isfinite(value) or value <= 0:
            raise TimelineError("Clip duration must be finite and positive.")
        clip.duration = value
    _refresh_duration(timeline)
    timeline.validate()
    return clip


def split_clip(
    timeline: TimelineDocument, clip_id: str, at_time: float
) -> tuple[TimelineClip, TimelineClip]:
    """Split a clip at timeline time, preserving source continuity and properties."""
    original = find_clip(timeline, clip_id)
    split_at = snap_to_frame(at_time, timeline.fps)
    if split_at <= original.start or split_at >= original.end:
        raise TimelineError("Split point must fall inside the clip.")
    first_duration = split_at - original.start
    second_duration = original.end - split_at
    second = deepcopy(original)
    second.clip_id = str(uuid.uuid4())
    second.start = split_at
    second.duration = second_duration
    second.source_in = original.source_in + first_duration * original.playback_rate
    second.label = f"{original.label} (2)" if original.label else ""

    # Rebase local-time animation on the second half so a split does not reset
    # motion, opacity or audio automation to the beginning of the original clip.
    for key in ("keyframes", "keys"):
        raw = (original.properties or {}).get(key)
        if raw is None:
            continue
        if isinstance(raw, dict):
            rows = []
            for property_name, values in raw.items():
                if isinstance(values, list):
                    rows.extend(
                        {**item, "property": item.get("property", property_name)}
                        for item in values if isinstance(item, dict)
                    )
        elif isinstance(raw, list):
            rows = raw
        else:
            continue
        try:
            frames = normalize_keyframes(rows)
        except ValueError:
            continue
        split_local = first_duration
        properties = sorted({frame["property"] for frame in frames})
        first_half = [
            dict(frame) for frame in frames
            if float(frame["time"]) <= split_local + 0.000001
        ]
        second_half = []
        for property_name in properties:
            previous = [
                frame for frame in frames
                if frame["property"] == property_name
                and float(frame["time"]) <= split_local + 0.000001
            ]
            interpolation = previous[-1]["interpolation"] if previous else "linear"
            value = evaluate_keyframes(frames, property_name, split_local)
            second_half.append({
                "time": 0.0,
                "property": property_name,
                "value": value,
                "interpolation": interpolation,
            })
        second_half.extend(
            {
                **frame,
                "time": round(float(frame["time"]) - split_local, 6),
            }
            for frame in frames
            if float(frame["time"]) > split_local + 0.000001
        )
        original.properties[key] = normalize_keyframes(first_half)
        second.properties[key] = normalize_keyframes(second_half)

    original.duration = first_duration
    timeline.clips.append(second)
    _refresh_duration(timeline)
    timeline.validate()
    return original, second


def remove_clip(
    timeline: TimelineDocument, clip_id: str, *, ripple: bool = False
) -> TimelineClip:
    """Remove a clip, optionally ripple-closing the gap across all tracks."""
    clip = find_clip(timeline, clip_id)
    removed = deepcopy(clip)
    timeline.clips.remove(clip)
    if ripple:
        # Ripple is a composition-wide edit: keep video, audio, captions and
        # overlays synchronized when closing the removed time range.
        for other in timeline.clips:
            if other.start >= removed.end - 0.000001:
                other.start = max(0.0, other.start - removed.duration)
    _refresh_duration(timeline)
    timeline.validate()
    return removed
