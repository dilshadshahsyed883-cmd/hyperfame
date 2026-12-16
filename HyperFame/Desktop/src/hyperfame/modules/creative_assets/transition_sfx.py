"""Render-only transition SFX projection; never creates authored timeline clips."""
from __future__ import annotations

import math
from copy import deepcopy
from pathlib import Path
from typing import Any


TRACK_ID = "__transition_sfx_render"
MEDIA_PREFIX = "__transition_sfx_media_"
CUE_PREFIX = "__transition_sfx_cue_"


def local_sfx_available(project_root: str | Path, item: dict[str, Any]) -> bool:
    """Only accept cached WAVs directly inside the dedicated project cache."""
    try:
        root = Path(project_root).resolve(strict=True)
        raw = Path(item["path"])
        candidate = raw if raw.is_absolute() else root / raw
        cache_root = (root / ".transition-sfx-v1").resolve()
        if candidate.is_symlink() or candidate.parent.is_symlink():
            return False
        resolved = candidate.resolve(strict=True)
        return resolved.parent == cache_root and resolved.suffix.lower() == ".wav" and resolved.is_file()
    except (KeyError, TypeError, ValueError, OSError):
        return False


def attach_render_projection(
    manifest: dict[str, Any],
    creative_assets: dict[str, Any] | None,
    project_root: str | Path | None = None,
) -> dict[str, Any]:
    """Attach a validated render-only projection to a copy of the native manifest."""
    result = deepcopy(manifest)
    if not isinstance(creative_assets, dict):
        return result
    projection = creative_assets.get("transition_sfx_render")
    if projection is None:
        return result
    if not isinstance(projection, dict):
        raise ValueError("Invalid transition SFX render projection.")
    media = projection.get("media")
    clips = projection.get("clips")
    track = projection.get("track")
    if (
        not isinstance(media, list) or not isinstance(clips, list)
        or not isinstance(track, dict) or track.get("id") != TRACK_ID
    ):
        raise ValueError("Transition SFX projection needs media, clips and its dedicated render track.")
    if len(media) > 56 or len(clips) > 50000:
        raise ValueError("Transition SFX projection exceeds source catalogue limits.")
    media_ids = set()
    for item in media:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or not item["id"].startswith(MEDIA_PREFIX)
            or item["id"] in media_ids
            or item.get("kind") != "audio"
            or not isinstance(item.get("path"), str)
        ):
            raise ValueError("Invalid transition SFX media record.")
        media_ids.add(item["id"])
    cue_ids = set()
    for clip in clips:
        if (
            not isinstance(clip, dict)
            or not isinstance(clip.get("id"), str)
            or not clip["id"].startswith(CUE_PREFIX)
            or clip["id"] in cue_ids
            or clip.get("kind") != "audio"
            or clip.get("trackId") != TRACK_ID
            or clip.get("mediaId") not in media_ids
        ):
            raise ValueError("Invalid transition SFX render cue.")
        for field in ("start", "duration", "volume"):
            value = clip.get(field, 1.0)
            if type(value) not in (int, float) or not math.isfinite(float(value)):
                raise ValueError(f"Invalid transition SFX cue {field}.")
        if clip.get("start", 0) < 0 or clip.get("duration", 0) <= 0:
            raise ValueError("Transition SFX cue start/duration are outside valid bounds.")
        cue_ids.add(clip["id"])

    if project_root is not None:
        media = [item for item in media if local_sfx_available(project_root, item)]
        available_ids = {item["id"] for item in media}
        clips = [clip for clip in clips if clip["mediaId"] in available_ids]
    if not media or not clips:
        return result

    existing_track_ids = {item.get("id") for item in result.get("tracks", []) if isinstance(item, dict)}
    existing_clip_ids = {item.get("id") for item in result.get("clips", []) if isinstance(item, dict)}
    existing_media_ids = {item.get("id") for item in result.get("media", []) if isinstance(item, dict)}
    if existing_media_ids.intersection(item["id"] for item in media):
        raise ValueError("Transition SFX render media ID collides with authored media.")
    if TRACK_ID in existing_track_ids:
        raise ValueError("Transition SFX render track ID collides with an authored track.")
    if existing_clip_ids.intersection(cue_ids):
        raise ValueError("Transition SFX render cue ID collides with an authored clip.")
    result["transitionSfxRender"] = {
        "media": deepcopy(media),
        "clips": deepcopy(clips),
        "track": deepcopy(track),
    }
    result["transitionSfxEnabled"] = bool(creative_assets.get("transition_sfx_enabled", True))
    return result
