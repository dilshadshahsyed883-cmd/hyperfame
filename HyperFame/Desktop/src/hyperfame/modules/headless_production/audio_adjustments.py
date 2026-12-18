"""Studio audio gains and timeline-aligned background music ducking."""
from copy import deepcopy
from math import isfinite
import re
from uuid import NAMESPACE_URL, uuid5

from .canvas_presets import is_companion

DEFAULT_AUDIO_SETTINGS = dict(narration=1.0, supporting=1.0, music=.15,
                              ducking=True, ducked_music=.05)
_SUPPORTING = re.compile(r"S[0-9]+C[0-9]+\.mp4", re.IGNORECASE)


def _basename(value):
    return str(value or "").replace("\\", "/").rsplit("/", 1)[-1]


def is_supporting_clip(clip, asset):
    """Shared supporting-media classification for Studio visual and audio targeting."""
    if clip.kind not in {"image", "video"} or is_companion(clip):
        return False
    role = str(clip.properties.get("role", "")).casefold()
    return role == "supporting" or (clip.kind == "video" and any(
        _SUPPORTING.fullmatch(_basename(name)) for name in
        (asset.get("filename"), asset.get("path"), asset.get("relative_path"),
         clip.properties.get("source_filename"))))


def _role(clip, track, asset):
    role = str(clip.properties.get("role", "")).casefold()
    if clip.kind == "video" and is_supporting_clip(clip, asset):
        return "supporting"
    if clip.kind == "audio":
        if role in {"narration", "intro_narration"}:
            return "narration"
        if role in {"music", "intro_music", "background_music"}:
            return "music"
        if not role:
            name = track.name.casefold()
            if re.search(r"\b(narration|voiceover|voice over)\b", name):
                return "narration"
            if re.search(r"\bmusic\b", name):
                return "music"
    return ""


def validate_settings(settings):
    if not isinstance(settings, dict) or set(settings) != set(DEFAULT_AUDIO_SETTINGS):
        raise ValueError("Audio adjustments require all five audio controls.")
    if type(settings["ducking"]) is not bool:
        raise ValueError("Music ducking must be enabled or disabled.")
    for key in ("narration", "supporting", "music", "ducked_music"):
        value = settings[key]
        if type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= 1:
            raise ValueError("Audio volume must be between 0 and 100%.")
    return dict(settings)


def _set_gain(clip, gain):
    # Global volume replaces old volume automation, not visual animation.
    clip.volume = gain
    for props in (clip.properties, clip.properties.get("concat_native_clip")):
        if not isinstance(props, dict):
            continue
        for key in ("keys", "keyframes"):
            raw = props.get(key)
            if isinstance(raw, list):
                props[key] = [row for row in raw if not isinstance(row, dict)
                              or row.get("property") != "volume"]
            elif isinstance(raw, dict):
                props[key] = {name: rows for name, rows in raw.items() if name != "volume"}


def apply_audio(timeline, project, settings, seed):
    settings = validate_settings(settings)
    tracks = {track.track_id: track for track in timeline.tracks}
    assets = {str(asset.get("asset_id", asset.get("id"))): asset for asset in project.get("assets", [])}
    roles = {clip.clip_id: _role(clip, tracks[clip.track_id], assets.get(clip.asset_id, {}))
             for clip in timeline.clips}
    # Union of audible supporting-video intervals. A locked supporting track
    # still triggers ducking, but its own volume is not edited.
    intervals = []
    for clip in sorted(timeline.clips, key=lambda item: item.start):
        track = tracks[clip.track_id]
        if roles[clip.clip_id] != "supporting" or not track.visible or track.muted:
            continue
        if clip.properties.get("muted") or clip.properties.get("concat_native_clip", {}).get("muted"):
            continue
        if intervals and clip.start <= intervals[-1][1]:
            intervals[-1] = (intervals[-1][0], max(intervals[-1][1], clip.end))
        else:
            intervals.append((clip.start, clip.end))
    changed, skipped = 0, 0
    groups = project.get("metadata", {}).get("compound_groups", {})
    result = []
    for clip in timeline.clips:
        role = roles[clip.clip_id]
        track = tracks[clip.track_id]
        if not role or track.locked or not track.visible:
            skipped += bool(role)
            result.append(clip)
            continue
        if role != "music":
            _set_gain(clip, settings[role])
            result.append(clip)
        else:
            # Store real audio segments instead of unsupported hold keys; all
            # renderers consume their normal per-clip gain and source offsets.
            ranges = [(max(clip.start, start), min(clip.end, end))
                      for start, end in intervals if start < clip.end and end > clip.start]
            edges = {clip.start, clip.end}
            if settings["ducking"]:
                for start, end in ranges:
                    edges.update((start, end))
            edges = sorted(edges)
            original = deepcopy(clip)
            for index, (start, end) in enumerate(zip(edges, edges[1:])):
                segment = clip if not index else deepcopy(original)
                if index:
                    segment.clip_id = str(uuid5(NAMESPACE_URL, f"{seed}:{original.clip_id}:{index}"))
                    group = groups.get(original.properties.get("compound_group_id"))
                    if isinstance(group, dict):
                        group.setdefault("clip_ids", []).append(segment.clip_id)
                segment.start = start
                segment.duration = end - start
                segment.source_in = original.source_in + (start - original.start) * original.playback_rate
                ducked = settings["ducking"] and any(a < end and b > start for a, b in ranges)
                segment.properties["ducked_for_supporting"] = ducked
                _set_gain(segment, min(settings["music"], settings["ducked_music"]) if ducked else settings["music"])
                result.append(segment)
        changed += 1
    if not changed:
        raise ValueError("No editable narration, supporting video or music clips found.")
    timeline.clips = result
    project.setdefault("metadata", {})["studio_audio_adjustments"] = settings
    timeline.validate()
    return {"changedCount": changed, "skippedCount": skipped}
