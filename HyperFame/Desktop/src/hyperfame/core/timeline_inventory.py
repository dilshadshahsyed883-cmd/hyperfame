"""Editing-only, portable inventory for the native Timeline JSON importer."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import uuid
from collections import defaultdict
from pathlib import Path

from .media_library import scan_media_folder

CATEGORIES = ("images", "clips", "supporting_clips", "narration_segments",
              "music", "intro", "outro", "sound_effects", "overlays", "other_audio")
MEDIA_FOLDERS = {"media", "assets", "clips", "images", "videos", "broll",
                 "supportingclips", "narration", "audio", "music", "intro", "outro",
                 "soundeffects", "sfx", "overlays", "kept"}
EXCLUDED = {"cache", "caches", "proxy", "proxies", "preview", "previews", "exports",
            "export", "renders", "render", "thumbnails", "temp", "tmp", "downloads",
            "analysis", "backup", "backups", "trash", "recyclebin", "capcutdraft"}


def _key(value):
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def _local(root, value):
    if not isinstance(value, str) or not value:
        return None
    try:
        p = root / value.replace("\\", "/")
        resolved = p.resolve()
        if resolved.is_relative_to(root) and not p.is_symlink():
            return resolved
    except (OSError, ValueError):
        pass
    return None


def _registered(root, document):
    paths = defaultdict(list)
    for asset in document.get("assets", []):
        if not isinstance(asset, dict) or not asset.get("asset_id"):
            continue
        candidates = [_local(root, asset.get(k)) for k in ("path", "relative_path")]
        path = next((p for p in candidates if p is not None and p.is_file()), None)
        if path is not None:
            paths[path].append(asset)
    return paths


def _category(relative, kind):
    p = Path(relative)
    folders = {_key(x) for x in p.parts[:-1]}
    stem = p.stem
    if "narration" in folders or (kind == "audio" and re.fullmatch(r"section_\d+", stem, re.I)):
        return "narration_segments" if kind == "audio" else None
    if kind == "video" and ("supportingclips" in folders or re.fullmatch(r"S\d+C\d+", stem, re.I)):
        return "supporting_clips"
    for name, category in (("intro", "intro"), ("outro", "outro"), ("music", "music"),
                           ("soundeffects", "sound_effects"), ("sfx", "sound_effects"),
                           ("overlays", "overlays"), ("hyperframes", "overlays")):
        if name in folders:
            return category
    return {"image": "images", "video": "clips", "audio": "other_audio"}.get(kind)


def _json(root, relative):
    path = _local(root, relative)
    try:
        if path and path.is_file() and path.stat().st_size <= 32 * 1024 * 1024:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def _number(value):
    return value if type(value) in (float, int) and math.isfinite(value) and value >= 0 else None


def _narration_details(root, relative, duration, sections):
    item = sections.get(relative, {})
    section_id = item.get("section_id") or Path(relative).stem
    result = {"section_id": section_id}
    source = _local(root, relative)
    digest = None
    if item or re.fullmatch(r"section_\d+", str(section_id), re.I):
        try:
            hasher = hashlib.sha256()
            with source.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    hasher.update(chunk)
            digest = hasher.hexdigest()
        except (OSError, AttributeError):
            pass
    # A stale manifest must not assign old script text or timeline anchors.
    if not digest or item.get("audio_sha256") != digest:
        item = {}
    for key in ("timeline_start", "timeline_end", "next_section_start", "gap_after_ms"):
        value = _number(item.get(key))
        if value is not None:
            result[key] = value
    if isinstance(item.get("clip_after"), str):
        result["clip_after"] = item["clip_after"]
    if isinstance(item.get("text"), str):
        result["script"] = item["text"]
    if not re.fullmatch(r"section_\d+", str(section_id), re.I):
        return result
    transcript = _json(root, f"Analysis/Sections/{section_id}.json")
    if (transcript.get("section_id") != section_id
            or transcript.get("timestamp_origin") != "section_audio_start"
            or transcript.get("time_unit") != "seconds"
            or str(transcript.get("audio_file", "")).replace("\\", "/") != relative):
        return result
    # Only include transcript data tied to this exact current audio.
    if not digest or transcript.get("audio_sha256") != digest:
        return result
    cues = []
    for cue in transcript.get("segments", []):
        if not isinstance(cue, dict):
            continue
        start, end = _number(cue.get("start")), _number(cue.get("end"))
        if start is not None and end is not None and start < end and end <= duration + 0.05 and isinstance(cue.get("text"), str):
            cues.append({"start": start, "end": end, "text": cue["text"]})
    result["transcript"] = {"timestamp_origin": "section_audio_start", "segments": cues}
    if isinstance(transcript.get("text"), str):
        result["transcript"]["text"] = transcript["text"]
    return result


def build_timeline_inventory(root, document, *, cancel_event=None, progress=None):
    root = Path(root).resolve()
    registered = _registered(root, document)
    project_id = str(document.get("project_id") or "")
    if not project_id:
        raise ValueError("Open a valid project first.")
    timeline = document.get("timeline", {})
    tracks = {x.get("track_id"): x.get("name", "") for x in timeline.get("tracks", []) if isinstance(x, dict)}
    uses = defaultdict(list)
    for clip in timeline.get("clips", []):
        if isinstance(clip, dict) and clip.get("asset_id"):
            uses[clip["asset_id"]].append(clip)
    manifest = _json(root, "Narration/narration_sections.json")
    sections = {str(x.get("audio_file", "")).replace("\\", "/"): x
                for x in manifest.get("sections", []) if isinstance(x, dict) and x.get("status") == "completed"}

    def eligible(path, kind):
        relative = path.relative_to(root)
        folders = [_key(s) for s in relative.parts[:-1]]
        if any(s in EXCLUDED for s in folders) or any(s.startswith(".") for s in relative.parts):
            return False
        # Generated HyperFrames output is editing media only when explicitly registered.
        if "hyperframes" in folders and path.resolve() not in registered:
            return False
        return (not folders or folders[0] in MEDIA_FOLDERS or path.resolve() in registered) and _category(relative, kind) is not None

    emit = progress or (lambda _event: None)
    scanned = scan_media_folder(root, probe_metadata=True, cancel_event=cancel_event,
                                progress=lambda n: emit({"stage": "scan", "done": n}), include=eligible)
    if any(asset.probe_status == "ffprobe unavailable" for asset in scanned):
        raise ValueError("FFprobe unavailable. Run HyperFame Setup before exporting timed media.")
    has_sections = any(a.media_type == "audio" and re.fullmatch(r"section_\d+", Path(a.filename).stem, re.I)
                       and a.probe_status == "ok" and a.duration and a.duration > 0 for a in scanned)
    categories = {name: [] for name in CATEGORIES}
    registrations = []
    for asset in scanned:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Media scan cancelled.")
        if asset.probe_status != "ok" or (asset.media_type != "image" and not (_number(asset.duration) and asset.duration > 0)):
            continue
        relative = asset.relative_path
        category = _category(relative, asset.media_type)
        if has_sections and relative.casefold() == "narration/narration.mp3":
            continue
        matching = registered.get(Path(asset.path).resolve(), [])
        # Prefer an existing ID actually used on the timeline, then preserve the first.
        matching = sorted(matching, key=lambda row: not bool(uses[row["asset_id"]]))
        canonical = matching[0] if matching else None
        asset_id = canonical["asset_id"] if canonical else str(uuid.uuid5(uuid.NAMESPACE_URL, f"hyperfame:{project_id}/{relative}"))
        entry = {"asset_id": asset_id, "filename": asset.filename, "relative_path": relative,
                 "media_type": asset.media_type, "has_audio": asset.has_audio,
                 "keyword": re.sub(r"[\s_-]*\d+$", "", Path(asset.filename).stem).replace("_", " ").strip() or Path(asset.filename).stem,
                 "usage_count": len(uses[asset_id])}
        if asset.duration is not None and asset.media_type != "image":
            entry["duration"] = asset.duration
        if asset.width and asset.height:
            divisor = math.gcd(asset.width, asset.height)
            entry.update(width=asset.width, height=asset.height, aspect_ratio=f"{asset.width//divisor}:{asset.height//divisor}")
        if asset.media_type == "video" and _number(asset.frame_rate):
            entry["fps"] = asset.frame_rate
        if uses[asset_id]:
            entry["track_names"] = sorted({tracks.get(clip.get("track_id"), "") for clip in uses[asset_id]} - {""})
        if category == "supporting_clips":
            entry["clip_id"] = Path(asset.filename).stem
        if category == "narration_segments":
            entry.update(_narration_details(root, relative, asset.duration, sections))
        categories[category].append(entry)
        native = {**asset.to_dict(), "asset_id": asset_id,
                  "_scan_mtime_ns": Path(asset.path).stat().st_mtime_ns}
        registrations.append(native)
    for category, entries in categories.items():
        entries.sort(key=lambda x: [int(p) if p.isdigit() else p.casefold() for p in re.split(r"(\d+)", x["relative_path"])])
    return {
        "schema": "hyperfame.media_inventory", "version": 1, "project_id": project_id,
        "project_title": document.get("title", root.name),
        "settings": {k: v for k, v in document.get("settings", {}).items() if k in {"width", "height", "fps", "aspect_ratio"}},
        "time_unit": "seconds", "categories": categories,
    }, registrations


def register_timeline_inventory(root, document, registrations):
    """Register only scanned, still-present assets; preserve all other asset IDs and timeline."""
    updated = copy.deepcopy(document)
    assets = updated.setdefault("assets", [])
    by_id = {row["asset_id"]: row for row in assets if isinstance(row, dict) and row.get("asset_id")}
    for asset in registrations:
        path = _local(Path(root).resolve(), asset["relative_path"])
        if (path is None or not path.is_file() or path.stat().st_size != asset["size_bytes"]
                or path.stat().st_mtime_ns != asset["_scan_mtime_ns"]):
            raise ValueError(f"Media changed since scanning: {asset['relative_path']}. Scan again.")
        asset = {k: v for k, v in asset.items() if k != "_scan_mtime_ns"}
        current = by_id.get(asset["asset_id"])
        if current is None:
            assets.append(dict(asset))
            by_id[asset["asset_id"]] = assets[-1]
        else:
            current.update(asset)
    return updated
