"""Render-only transition SFX projection; never creates authored timeline clips."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any


TRACK_ID = "__transition_sfx_render"
MEDIA_PREFIX = "__transition_sfx_media_"
CUE_PREFIX = "__transition_sfx_cue_"


def local_sfx_available(project_root: str | Path, item: dict[str, Any]) -> bool:
    """Only accept cached WAVs directly inside the dedicated project cache."""
    root = Path(project_root).resolve(strict=True)
    try:
        raw = Path(item["path"])
        candidate = raw if raw.is_absolute() else root / raw
        if candidate.is_symlink() or candidate.parent.is_symlink():
            return False
        resolved = candidate.resolve(strict=True)
        return (
            resolved.parent == root / ".transition-sfx-v1"
            and resolved.suffix.lower() == ".wav"
            and resolved.is_file()
        )
    except (KeyError, TypeError, ValueError, OSError):
        return False


def attach_render_projection(
    manifest: dict[str, Any],
    creative_assets: dict[str, Any] | None,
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
        cue_ids.add(clip["id"])
    result["transitionSfxRender"] = {
        "media": deepcopy(media),
        "clips": deepcopy(clips),
        "track": deepcopy(track),
    }
    result["transitionSfxEnabled"] = bool(creative_assets.get("transition_sfx_enabled", True))
    return result
