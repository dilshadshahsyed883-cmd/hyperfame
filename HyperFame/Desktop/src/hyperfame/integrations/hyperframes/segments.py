"""Render custom HyperFrames compositions independently of the native timeline."""
from __future__ import annotations

import copy
import html
import math
import os
import re
import shutil
import subprocess
import json
import uuid
from dataclasses import dataclass
from pathlib import Path

from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.integrations.hyperframes.project_sync import (
    WORKSPACE_DIRECTORY, _discover_nested_compositions, _existing_nested_composition_hosts,
    _nested_composition_duration, _ensure_gsap_loader, _nested_compositions_require_gsap,
    _normalize_nested_compositions,
)
from hyperfame.core.media_tools import hidden_subprocess_options


@dataclass(frozen=True)
class Segment:
    composition_id: str
    start: float
    duration: float


def _attribute(tag: str, name: str, default: str) -> str:
    match = re.search(r'(?<![\w-])' + re.escape(name) + r'\s*=\s*(["\'])(.*?)\1', tag, re.I)
    return match.group(2) if match else default


def discover_segments(root: Path, document: dict) -> list[Segment]:
    workspace = root / WORKSPACE_DIRECTORY
    hosts = _existing_nested_composition_hosts(workspace)
    segments = []
    for name, source in _discover_nested_compositions(workspace).items():
        tag = hosts.get(name, "")
        try:
            start = float(_attribute(tag, "data-start", "0"))
            duration = float(_attribute(tag, "data-duration", str(_nested_composition_duration(
                source, float(document.get("timeline", {}).get("duration") or 1)))))
        except ValueError:
            continue
        if math.isfinite(start) and math.isfinite(duration) and start >= 0 and duration > 0:
            segments.append(Segment(name, start, duration))
    return sorted(segments, key=lambda item: (item.start, item.composition_id))


def _bundled_font_inventory():
    """Read the same licensed local font inventory the installer verifies."""
    from hyperfame.modules.creative_assets.catalog import source_root, _font_catalogue

    root = source_root()
    families, _, _ = _font_catalogue(root)
    return root, families


def provision_segment_fonts(workspace: Path) -> None:
    """Declare installed font faces in each snapshot composition that uses them.

    The upstream lint checks each file independently. Use copied font files,
    not machine-installed fonts, CDNs or a disabled strict check.
    """
    from hyperfame.modules.creative_assets.catalog import AssetSourceUnavailable

    try:
        source, families = _bundled_font_inventory()
    except (AssetSourceUnavailable, OSError, ValueError):
        # Source-only deployments may not have the optional assets installed.
        # Leave unresolved custom names to the normal strict lint diagnostics.
        return
    for path in _discover_nested_compositions(workspace).values():
        original = path.read_text(encoding="utf-8")
        used = re.findall(r"(?i)(?<![\w-])font(?:-family)?\s*:\s*([^;{}<>]+)", original)
        declared = [
            match.group(1).strip().strip("\"'").strip().casefold()
            for block in re.findall(r"(?is)@font-face\s*\{([^}]*)\}", original)
            for match in re.finditer(r"(?i)font-family\s*:\s*([^;}]+)", block)
        ]
        rules = []
        for family in families:
            name = family["family"]
            if name.casefold() in declared or not any(
                re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", value, re.I)
                for value in used
            ):
                continue
            font_dir = workspace / "assets" / "hyperfame-managed-fonts"
            font_dir.mkdir(parents=True, exist_ok=True)
            escaped_name = json.dumps(name, ensure_ascii=False)
            for face in family["files"]:
                font_file = source / face["path"]
                target = font_dir / font_file.name
                shutil.copy2(font_file, target)
                relative = Path(os.path.relpath(target, path.parent)).as_posix()
                rules.append(
                    f"@font-face {{font-family: {escaped_name}; src: url({json.dumps(relative)}); "
                    f"font-style: {'italic' if face['italic'] else 'normal'}; font-weight: {face['weight']}; font-display: swap;}}"
                )
            license_path = source / family["license_path"]
            shutil.copy2(license_path, font_dir / license_path.name)
        if rules:
            # The template is mounted as a fragment; keep its own styles inside it.
            updated = re.sub(r"<template\b[^>]*>", lambda match: match.group(0) + "\n<style>\n" +
                             "\n".join(rules) + "\n</style>\n", original, count=1, flags=re.I)
            path.write_text(updated, encoding="utf-8")


def prepare_segment(root: Path, document: dict, segment: Segment, destination: Path) -> None:
    """Snapshot workspace dependencies, replacing only the snapshot's root HTML."""
    workspace = root / WORKSPACE_DIRECTORY
    if segment not in discover_segments(root, document):
        raise ValueError("HyperFrames segment changed or no longer exists.")
    shutil.copytree(workspace, destination, ignore=shutil.ignore_patterns(
        ".hyperframes", "node_modules", ".git", "renders", "exports"))
    _normalize_nested_compositions(destination)
    provision_segment_fonts(destination)
    settings = document["settings"]
    width, height = int(settings["width"]), int(settings["height"])
    fps = float(settings["fps"])
    name = html.escape(segment.composition_id, quote=True)
    source = f"""<!doctype html><html><head><meta charset="utf-8">
<style>html,body{{margin:0;overflow:hidden;background:transparent}}#main{{position:relative;width:{width}px;height:{height}px;overflow:hidden}}.clip{{position:absolute;inset:0}}</style>
</head><body><div id="main" data-composition-id="hf-segment-root" data-start="0" data-duration="{segment.duration:.6f}" data-width="{width}" data-height="{height}" data-fps="{fps}" data-no-timeline>
<div id="segment-{name}" class="clip" data-composition-id="{name}" data-composition-src="compositions/{name}.html" data-start="0" data-duration="{segment.duration:.6f}" data-track-index="0" data-width="{width}" data-height="{height}"></div>
</div></body></html>"""
    source = _ensure_gsap_loader(source, _nested_compositions_require_gsap(destination))
    (destination / "index.html").write_text(source, encoding="utf-8")


def validate_video(output: Path, document: dict, segment: Segment) -> bool:
    """Validate actual video stream, dimensions and duration before insertion."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise ValueError("FFprobe is required to verify the rendered segment.")
    try:
        result = subprocess.run([ffprobe, "-v", "error", "-show_streams", "-show_format",
                                 "-of", "json", str(output)], capture_output=True,
                                text=True, timeout=20, check=True, **hidden_subprocess_options())
        metadata = json.loads(result.stdout)
        streams = metadata["streams"]
        video = next(stream for stream in streams if stream["codec_type"] == "video")
        duration = float(metadata["format"]["duration"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, StopIteration) as exc:
        raise ValueError("Rendered segment is not a readable video.") from exc
    # FFprobe reports VP9 alpha as a stream tag (the default decoder exposes
    # only YUV). ProRes exposes its alpha plane directly in pix_fmt.
    pixel_format = str(video.get("pix_fmt", "")).lower()
    tags = {str(k).lower(): str(v) for k, v in video.get("tags", {}).items()}
    has_alpha = (video.get("codec_name") == "vp9" and tags.get("alpha_mode") == "1"
                 or pixel_format.startswith(("yuva", "gbrap", "rgba", "bgra", "argb", "abgr")))
    if not has_alpha:
        raise ValueError("Rendered HyperFrames segment has no alpha channel. Render it again as transparent WebM or MOV.")
    settings = document["settings"]
    if (video["width"], video["height"]) != (settings["width"], settings["height"]):
        raise ValueError("Rendered video dimensions do not match the Studio project.")
    if not math.isfinite(duration) or abs(duration - segment.duration) > max(0.1, 2 / settings["fps"]):
        raise ValueError("Rendered video duration does not match the segment.")
    return any(stream["codec_type"] == "audio" for stream in streams)


TRACK_ENABLED_KEY = "studio_hyperframes_enabled"


def _dedicated_track(track: TimelineTrack, timeline: TimelineDocument) -> bool:
    """Never apply a group change to a track containing ordinary Studio clips."""
    members = [clip for clip in timeline.clips if clip.track_id == track.track_id]
    named = track.name == "HyperFrames" or track.name.startswith("HyperFrames · ")
    return track.kind == "video" and (
        (named and not members) or (bool(members) and all(
            clip.properties.get("hyperframes_segment") for clip in members
        ))
    )


def hyperframes_track_state(document: dict) -> tuple[bool, int, int]:
    """Return project preference, dedicated track count and rendered segment count."""
    timeline = TimelineDocument.from_dict(document.get("timeline", {}))
    tracks = [track for track in timeline.tracks if _dedicated_track(track, timeline)]
    preference = document.get("metadata", {}).get(TRACK_ENABLED_KEY)
    enabled = preference if isinstance(preference, bool) else all(t.visible for t in tracks)
    count = sum(bool(clip.properties.get("hyperframes_segment")) for clip in timeline.clips)
    return enabled, len(tracks), count


def set_hyperframes_tracks_enabled(document: dict, enabled: bool) -> dict:
    """Hide and mute only the dedicated HyperFrames group; never delete its clips."""
    result = copy.deepcopy(document)
    timeline = TimelineDocument.from_dict(result.get("timeline", {}))
    if "fps" not in result.get("timeline", {}):
        timeline.fps = float(result.get("settings", {}).get("fps", timeline.fps))
    result.setdefault("metadata", {})[TRACK_ENABLED_KEY] = bool(enabled)
    for track in timeline.tracks:
        if _dedicated_track(track, timeline):
            track.visible = bool(enabled)
            track.muted = not enabled
    result["timeline"] = timeline.to_dict()
    return result


def insert_segment(root: Path, document: dict, segment: Segment, output: Path, *, has_audio=False) -> dict:
    """Return a validated updated document, with one stable clip per composition."""
    relative = output.resolve().relative_to(root.resolve()).as_posix()
    if not output.is_file() or not output.stat().st_size:
        raise ValueError("Rendered video is missing or empty.")
    result = copy.deepcopy(document)
    timeline = TimelineDocument.from_dict(result["timeline"])
    timeline.fps = float(result["settings"]["fps"])
    group_enabled, _, _ = hyperframes_track_state(document)
    key = segment.composition_id
    identity = lambda kind: str(uuid.uuid5(uuid.NAMESPACE_URL, f'{result["project_id"]}:hyperframes:{kind}:{key}'))
    clip_id, asset_id = identity("clip"), identity("asset")
    old = next((clip for clip in timeline.clips if clip.clip_id == clip_id), None)
    track = next((track for track in timeline.tracks if track.track_id == (old.track_id if old else "")), None)
    # Overlapping segments get distinct tracks instead of masking one another.
    def available(candidate):
        return _dedicated_track(candidate, timeline) and not candidate.locked and not any(
            c.track_id == candidate.track_id and c.clip_id != clip_id and
            c.start < segment.start + segment.duration and c.end > segment.start
            for c in timeline.clips)
    if track is None or not available(track):
        track = next((t for t in timeline.tracks if available(t)), None)
    if track is None:
        track = TimelineTrack(name="HyperFrames" if not any(t.name == "HyperFrames" for t in timeline.tracks)
                              else f"HyperFrames · {key}", kind="video",
                              order=max((t.order for t in timeline.tracks), default=-1) + 1)
        timeline.tracks.append(track)
    track.visible = group_enabled
    track.muted = not group_enabled
    timeline.clips = [c for c in timeline.clips if c.clip_id != clip_id]
    timeline.clips.append(TimelineClip(asset_id=asset_id, track_id=track.track_id,
        start=segment.start, duration=segment.duration, clip_id=clip_id, label=key,
        properties={"hyperframes_segment": key}))
    timeline.duration = max(timeline.duration, segment.start + segment.duration)
    result["timeline"] = timeline.to_dict()
    settings = result["settings"]
    result["assets"] = [a for a in result["assets"] if a.get("asset_id") != asset_id]
    result["assets"].append(dict(asset_id=asset_id, path=str(output.resolve()), relative_path=relative,
        filename=output.name, media_type="video", extension=output.suffix.lower(),
        size_bytes=output.stat().st_size, duration=segment.duration, width=settings["width"],
        height=settings["height"], frame_rate=settings["fps"], has_video=True, has_audio=has_audio))
    return result
