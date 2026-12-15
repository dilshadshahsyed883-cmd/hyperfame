"""Read-only loader for Scene Builder's ordered C Builder project manifests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from hyperfame.core.media_library import MediaAsset
from hyperfame.core.transcript import TranscriptCue

from .narration import duration_cues, parse_transcript_file, probe_audio_duration


SCHEMA = "concat.cbuilder.project"
VERSION = 1
MAX_SECTIONS = 500
MAX_SUPPORTING = 500
MAX_SECONDS = 86_400.0


def _direct_child_dir(root: Path, name: str) -> Path | None:
    matches = [
        path for path in root.iterdir()
        if path.is_dir() and not path.is_symlink() and path.name.casefold() == name.casefold()
    ]
    if len(matches) > 1:
        raise ValueError(f"Project contains multiple folders named {name!r}.")
    return matches[0] if matches else None


def _resolve_reference(folder: Path, name: Any) -> Path:
    if (
        not isinstance(name, str) or not name or name.strip() != name
        or name.startswith("/") or "\\" in name or ":" in name
    ):
        raise ValueError(f"Invalid relative project reference: {name!r}")
    parts = name.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"Invalid relative project reference: {name!r}")
    current = folder
    for part in parts:
        try:
            matches = [
                path for path in current.iterdir()
                if path.name.casefold() == part.casefold()
            ]
        except OSError as exc:
            raise ValueError(f"Unable to inspect project folder {current}: {exc}") from exc
        if len(matches) != 1:
            raise ValueError(f"Project file is missing or ambiguous: {name}")
        current = matches[0]
        if current.is_symlink():
            raise ValueError(f"Project references cannot follow symbolic links: {name}")
    resolved = current.resolve()
    try:
        resolved.relative_to(folder.resolve())
    except ValueError as exc:
        raise ValueError(f"Project reference escapes its media folder: {name}") from exc
    if not resolved.is_file():
        raise ValueError(f"Project reference is not a regular file: {name}")
    return resolved


def _number(row: dict, key: str, default: float | None = None) -> float:
    if key not in row:
        if default is not None:
            return default
        raise ValueError(f"Manifest field {key!r} is required.")
    value = row[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Manifest field {key!r} must be a finite number.")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"Manifest field {key!r} must be a finite number.")
    return number


def _transcript_rows(payload: Any) -> list:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    rows = payload.get("segments", payload.get("cues", payload.get("sourceSegments")))
    if rows is None and isinstance(payload.get("narration"), dict):
        rows = payload["narration"].get("segments")
    if rows is None and isinstance(payload.get("transcript"), dict):
        rows = payload["transcript"].get("segments")
    return rows if isinstance(rows, list) else []


def _segment_ids(path: Path | None) -> list[str | None]:
    if path is None or path.suffix.casefold() != ".json":
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return []
    return [
        row.get("id", row.get("segmentId")) if isinstance(row, dict) else None
        for row in _transcript_rows(payload)
    ]


def _asset_for_path(path: Path, assets: list[MediaAsset], expected: str) -> MediaAsset:
    matches = [
        asset for asset in assets
        if asset.media_type == expected and Path(asset.path).expanduser().resolve() == path
    ]
    if len(matches) != 1:
        raise ValueError(f"Media was not found exactly once in the scanned library: {path.name}")
    return matches[0]


def _load_section_cues(
    transcript_path: Path | None,
    text: Any,
    duration: float,
    scene_seconds: float,
) -> list[TranscriptCue]:
    if transcript_path is not None:
        cues = parse_transcript_file(transcript_path)
        if not cues:
            raise ValueError(f"Transcript contains no cues: {transcript_path.name}")
        return cues
    if text is not None:
        if not isinstance(text, str) or not text.strip() or len(text) > 65_536:
            raise ValueError("Section text must be non-empty and no larger than 64 KiB.")
    return duration_cues(duration, scene_seconds)


def load_project_manifest(
    manifest_path: str | Path,
    project_root: str | Path,
    assets: list[MediaAsset],
    *,
    scene_seconds: float = 4.0,
) -> dict[str, Any]:
    """Load ordered narration sections and supporting inserts without changing source files."""
    root = Path(project_root).expanduser().resolve()
    raw_manifest = Path(manifest_path).expanduser()
    if raw_manifest.is_symlink():
        raise ValueError("Project manifests cannot be symbolic links.")
    manifest = raw_manifest.resolve()
    if manifest.parent != root or not manifest.is_file():
        raise ValueError("Choose a project manifest located directly inside the project folder.")
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read project manifest: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA or type(payload.get("version")) is not int or payload.get("version") != VERSION:
        raise ValueError(f"Unsupported project manifest; expected {SCHEMA} version {VERSION}.")
    rows = payload.get("sections")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_SECTIONS:
        raise ValueError(f"Manifest must contain between 1 and {MAX_SECTIONS} narration sections.")

    narration_root = _direct_child_dir(root, "Narration")
    if narration_root is None:
        raise ValueError("Project folder is missing Narration/.")
    supporting_root = _direct_child_dir(root, "Supporting clips")
    by_path = {Path(asset.path).expanduser().resolve(): asset for asset in assets}

    sections: list[dict] = []
    local_cues_by_id: dict[str, list[TranscriptCue]] = {}
    segment_ids_by_id: dict[str, list[str | None]] = {}
    global_cues: list[TranscriptCue] = []
    used_audio: set[Path] = set()
    offset = 0.0

    for section_index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Manifest section {section_index} must be an object.")
        section_id = row.get("id")
        if not isinstance(section_id, str) or not section_id.strip():
            raise ValueError(f"Manifest section {section_index} requires an id.")
        if any(section["section_id"] == section_id for section in sections):
            raise ValueError(f"Duplicate narration section id: {section_id}")
        audio_path = _resolve_reference(narration_root, row.get("audio"))
        if audio_path in used_audio:
            raise ValueError(f"Narration audio is referenced more than once: {audio_path.name}")
        used_audio.add(audio_path)
        audio_asset = by_path.get(audio_path)
        if audio_asset is None or audio_asset.media_type != "audio":
            raise ValueError(f"Narration audio was not included in the media scan: {audio_path.name}")
        duration = audio_asset.duration or probe_audio_duration(audio_path)
        if duration is None or duration <= 0:
            raise ValueError(f"Narration duration is unavailable; FFprobe is required for {audio_path.name}.")
        audio_asset.duration = duration
        if offset + duration > MAX_SECONDS:
            raise ValueError("Total narration duration cannot exceed 24 hours.")

        if row.get("text") is not None and not isinstance(row.get("text"), str):
            raise ValueError(f"Manifest section {section_id} text must be a string.")
        transcript_path = None
        if row.get("transcript") is not None:
            transcript_path = _resolve_reference(narration_root, row["transcript"])
        else:
            candidate = audio_path.with_suffix(".json")
            if candidate.is_file() and not candidate.is_symlink():
                transcript_path = candidate.resolve()

        cues = _load_section_cues(
            transcript_path, row.get("text"), duration, scene_seconds
        )
        if any(cue.start < 0 or cue.end > duration + 0.001 for cue in cues):
            raise ValueError(f"Transcript timing exceeds narration section duration: {section_id}")
        local_cues_by_id[section_id] = cues
        segment_ids_by_id[section_id] = _segment_ids(transcript_path)
        for cue in cues:
            global_cues.append(TranscriptCue(
                index=len(global_cues) + 1,
                start=cue.start + offset,
                end=cue.end + offset,
                text=cue.text,
            ))
        sections.append({
            "section_id": section_id,
            "asset_id": audio_asset.asset_id,
            "filename": audio_asset.filename,
            "offset_seconds": offset,
            "duration_seconds": duration,
            "has_timestamped_transcript": transcript_path is not None,
            "text": row.get("text", "") if transcript_path is None and isinstance(row.get("text", ""), str) else "",
        })
        offset += duration

    support_rows = payload.get("supportingClips", [])
    if not isinstance(support_rows, list) or len(support_rows) > MAX_SUPPORTING:
        raise ValueError(f"Manifest may contain at most {MAX_SUPPORTING} supporting clips.")
    if support_rows and supporting_root is None:
        raise ValueError("Manifest requires a Supporting clips/ folder.")
    supporting: list[dict] = []
    used_supporting_paths: set[Path] = set()

    section_by_id = {section["section_id"]: section for section in sections}
    for order, row in enumerate(support_rows):
        if not isinstance(row, dict):
            raise ValueError(f"Supporting clip {order + 1} must be an object.")
        section_id = row.get("sectionId")
        if section_id is None and len(sections) == 1:
            section_id = sections[0]["section_id"]
        if not isinstance(section_id, str) or section_id not in section_by_id:
            raise ValueError(f"Supporting clip {order + 1} requires a valid sectionId.")
        section = section_by_id[section_id]
        media_path = _resolve_reference(supporting_root, row.get("mediaFilename"))
        if media_path in used_supporting_paths:
            raise ValueError(f"Supporting media is referenced more than once: {media_path.name}")
        used_supporting_paths.add(media_path)
        asset = by_path.get(media_path)
        if asset is None or asset.media_type not in {"video", "image"}:
            raise ValueError(f"Supporting media was not found in the scanned library: {media_path.name}")
        if asset.media_type == "video" and not asset.duration:
            asset.duration = probe_audio_duration(media_path)
        source_start = _number(row, "sourceStartSeconds", 0.0)
        display_duration = _number(row, "durationSeconds") if "durationSeconds" in row else None
        if "sourceEndSeconds" in row:
            source_end = _number(row, "sourceEndSeconds")
        elif display_duration is not None:
            source_end = source_start + display_duration
        elif asset.media_type == "video" and asset.duration:
            source_end = asset.duration
        else:
            raise ValueError(f"Supporting still image requires durationSeconds: {media_path.name}")
        if (
            source_start < 0 or source_end <= source_start or source_end > MAX_SECONDS
            or (display_duration is not None and (
                display_duration <= 0 or abs(display_duration - (source_end - source_start)) > 0.000001
            ))
            or (asset.media_type == "image" and source_start != 0)
            or (asset.media_type == "video" and (
                not asset.duration or source_end > asset.duration + 0.001
            ))
        ):
            raise ValueError(f"Invalid supporting source range: {media_path.name}")

        placement = row.get("placement")
        if not isinstance(placement, dict):
            raise ValueError(f"Supporting clip {media_path.name} requires a placement object.")
        kind = placement.get("type")
        local_cues = local_cues_by_id[section_id]
        if kind == "before_section":
            local_anchor = 0.0
        elif kind == "after_section":
            local_anchor = section["duration_seconds"]
        elif kind == "at_time":
            local_anchor = _number(placement, "timeSeconds")
        elif kind in {"after_segment", "before_segment"}:
            if not section.get("has_timestamped_transcript") or not local_cues:
                raise ValueError(f"Segment placement requires a timestamped transcript: {section_id}")
            if "segmentId" in placement:
                segment_id = placement["segmentId"]
                try:
                    segment_index = segment_ids_by_id[section_id].index(segment_id)
                except ValueError as exc:
                    raise ValueError(f"Unknown transcript segment id: {segment_id}") from exc
            elif "segmentIndex" in placement:
                segment_index = placement["segmentIndex"]
                if isinstance(segment_index, bool) or not isinstance(segment_index, int):
                    raise ValueError("segmentIndex must be a zero-based integer.")
            else:
                raise ValueError(f"{kind} requires segmentId or segmentIndex.")
            if not 0 <= segment_index < len(local_cues):
                raise ValueError(f"Transcript segment index is out of range: {segment_index}")
            cue = local_cues[segment_index]
            local_anchor = cue.end if kind == "after_segment" else cue.start
        else:
            raise ValueError(f"Unsupported supporting placement type: {kind!r}")
        if not 0 <= local_anchor <= section["duration_seconds"] + 0.001:
            raise ValueError(f"Supporting placement is outside narration section {section_id}.")
        supporting.append({
            "asset_id": asset.asset_id,
            "anchor_seconds": section["offset_seconds"] + min(local_anchor, section["duration_seconds"]),
            "source_start": source_start,
            "source_end": source_end,
            "enabled": True,
            "section_id": section_id,
            "media_filename": media_path.name,
            "order": order,
        })

    return {
        "manifest_path": manifest.relative_to(root).as_posix(),
        "sections": sections,
        "cues": global_cues,
        "narration_duration": offset,
        "supporting_placements": supporting,
    }
