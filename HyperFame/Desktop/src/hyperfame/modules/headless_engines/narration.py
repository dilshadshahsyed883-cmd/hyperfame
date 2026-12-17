"""Headless narration workflows reusing HyperFame's existing transcript and Groq services."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from hyperfame.core.project import load_project
from hyperfame.core.transcript import TranscriptCue, parse_subtitles


def _safe_id(value: str) -> str:
    value = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value):
        raise ValueError("sourceClipId contains unsupported characters.")
    return value


def _transcript_dir(root: Path) -> Path:
    return root / "Narration" / "transcripts"


def transcript_path(root: Path, clip_id: str) -> Path:
    return _transcript_dir(root) / f"{_safe_id(clip_id)}.json"


def _asset_map(project: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("asset_id")): item
        for item in project.get("assets", [])
        if isinstance(item, dict) and item.get("asset_id")
    }


def _asset_file(root: Path, asset: dict[str, Any], workspace_service: Any = None) -> Path:
    raw = str(asset.get("path") or "").strip()
    if raw:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        if candidate.is_file():
            return Path(workspace_service.resolve(str(candidate))) if workspace_service is not None else candidate.resolve()
    relative = str(asset.get("relative_path") or "").strip()
    if relative:
        candidate = (root / relative).resolve()
        if candidate.is_file():
            return Path(workspace_service.resolve(str(candidate))) if workspace_service is not None else candidate
    raise FileNotFoundError(f"Narration source is unavailable for asset {asset.get('asset_id')}.")


def _source_clip(root: Path, project: dict[str, Any], clip_id: str,
                 workspace_service: Any = None) -> tuple[dict, dict, Path]:
    timeline = project.get("timeline") or {}
    clips = timeline.get("clips") or []
    clip = next((row for row in clips if isinstance(row, dict) and row.get("clip_id") == clip_id), None)
    if clip is None:
        clip = next((row for row in clips if isinstance(row, dict) and row.get("id") == clip_id), None)
    if clip is None:
        raise ValueError(f"sourceClipId was not found in the active timeline: {clip_id}")
    asset_id = str(clip.get("asset_id") or clip.get("assetId") or "")
    asset = _asset_map(project).get(asset_id)
    if asset is None:
        raise ValueError(f"Narration clip {clip_id} references missing asset {asset_id}.")
    if asset.get("media_type") != "audio" and clip.get("kind") != "audio":
        raise ValueError(f"Clip {clip_id} is not an audio source.")
    return clip, asset, _asset_file(root, asset, workspace_service)


def _load_payload(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("Transcript JSON must be an object.")
    nested = value.get("narration") if isinstance(value.get("narration"), dict) else (
        value.get("transcript") if isinstance(value.get("transcript"), dict) else {}
    )
    segments = value.get("segments") or value.get("cues") or value.get("sourceSegments")
    if segments is None:
        segments = nested.get("segments") or nested.get("cues") or nested.get("sourceSegments")
    if not isinstance(segments, list):
        raise ValueError("Transcript JSON must contain a segments or cues array.")
    clean_segments = []
    for index, row in enumerate(segments, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Transcript segment {index} must be an object.")
        start = row.get("start")
        end = row.get("end")
        if start is None:
            start = row.get("startSeconds")
        if end is None:
            end = row.get("endSeconds")
        if start is None and isinstance(row.get("startMs"), (int, float)):
            start = float(row["startMs"]) / 1000
        if end is None and isinstance(row.get("endMs"), (int, float)):
            end = float(row["endMs"]) / 1000
        text = row.get("text", row.get("content", ""))
        if (isinstance(start, bool) or isinstance(end, bool)
                or not isinstance(start, (int, float)) or not isinstance(end, (int, float))
                or end <= start or start < 0 or not isinstance(text, str) or not text.strip()):
            raise ValueError(f"Transcript segment {index} has invalid timing or text.")
        clean_segments.append({"text": text.strip(), "start": float(start), "end": float(end)})
    clean_segments.sort(key=lambda row: (row["start"], row["end"]))
    words = value.get("words")
    if words is None:
        words = nested.get("words", [])
    if words is None:
        words = []
    if not isinstance(words, list):
        raise ValueError("Transcript words must be an array.")
    clean_words = []
    for index, row in enumerate(words, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Transcript word {index} must be an object.")
        start = row.get("start")
        end = row.get("end")
        if start is None:
            start = row.get("startSeconds")
        if end is None:
            end = row.get("endSeconds")
        if start is None and isinstance(row.get("startMs"), (int, float)):
            start = float(row["startMs"]) / 1000
        if end is None and isinstance(row.get("endMs"), (int, float)):
            end = float(row["endMs"]) / 1000
        word = row.get("word", row.get("text", ""))
        if (isinstance(start, bool) or isinstance(end, bool)
                or not isinstance(start, (int, float)) or not isinstance(end, (int, float))
                or start < 0 or end < start or not isinstance(word, str) or not word.strip()):
            raise ValueError(f"Transcript word {index} has invalid timing or text.")
        clean_words.append({"word": word.strip(), "start": float(start), "end": float(end)})
    clean_words.sort(key=lambda row: (row["start"], row["end"]))
    return {
        "version": 1,
        "segments": clean_segments,
        "words": clean_words,
        "text": str(value.get("text") or nested.get("text") or " ".join(row["text"] for row in clean_segments)),
        "source": value.get("source") or nested.get("source"),
        "sourceClipId": value.get("sourceClipId") or nested.get("sourceClipId"),
        "model": value.get("model") or nested.get("model"),
        "language": value.get("language") or nested.get("language"),
        "duration": value.get("duration") or nested.get("duration"),
    }


def _write_payload(path: Path, payload: dict[str, Any], *, overwrite: bool = False) -> Path:
    if path.exists() and not overwrite:
        raise FileExistsError(f"Transcript already exists: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
    return path


def _existing(root: Path, clip_id: str, workspace_service: Any = None) -> tuple[Path, dict[str, Any]] | None:
    path = transcript_path(root, clip_id)
    if workspace_service is not None:
        path = Path(workspace_service.resolve(str(path), allow_missing=True))
    if not path.is_file():
        return None
    return path, _load_payload(path)


def transcribe_clip(
    root: Path,
    project: dict[str, Any],
    clip_id: str,
    *,
    confirm_upload: bool,
    cancel_event=None,
    workspace_service: Any = None,
) -> dict[str, Any]:
    """Reuse exact local JSON first; otherwise use the already configured Groq provider."""
    clip_id = _safe_id(clip_id)
    cached = _existing(root, clip_id, workspace_service)
    if cached:
        return {"sourceClipId": clip_id, "reused": True, "transcriptPath": str(cached[0]),
                "cueCount": len(cached[1]["segments"]), "wordCount": len(cached[1]["words"])}
    if not confirm_upload:
        return {"sourceClipId": clip_id, "state": "needs_upload_confirmation",
                "message": "No exact local transcript exists. Set confirmUpload:true to authorize Groq transcription."}
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Narration transcription cancelled before provider request.")
    _clip, asset, audio = _source_clip(root, project, clip_id, workspace_service)
    from hyperfame.modules.ai_video_studio.engines.groq_transcriber import (
        transcribe_audio_file, validate_timestamps,
    )
    from hyperfame.modules.ai_video_studio.services.secure_settings import load_groq_key
    api_key = load_groq_key()
    if not api_key:
        raise RuntimeError("Groq API key is not configured in the existing secure settings.")
    result = transcribe_audio_file(audio, api_key, cancel_event=cancel_event)
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Narration transcription cancellation was requested.")
    segments, words = validate_timestamps(result, float(result.get("duration") or 0) or None)
    payload = {
        "version": 1,
        "sourceClipId": clip_id,
        "source": audio.name,
        "segments": segments,
        "words": words,
        "text": result.get("text", ""),
        "model": result.get("model"),
        "language": result.get("language"),
        "duration": result.get("duration"),
    }
    target_path = transcript_path(root, clip_id)
    if workspace_service is not None:
        target_path = Path(workspace_service.resolve(str(target_path), allow_missing=True))
    target = _write_payload(target_path, payload)
    return {"sourceClipId": clip_id, "reused": False, "transcriptPath": str(target),
            "cueCount": len(segments), "wordCount": len(words), "uploadedTo": "Groq"}


def read_transcript(root: Path, clip_id: str, *, offset: int = 0, limit: int = 100,
                    include_words: bool = False, workspace_service: Any = None) -> dict[str, Any]:
    if type(offset) is not int or offset < 0 or offset > 1_000_000:
        raise ValueError("offset must be between 0 and 1,000,000.")
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")
    cached = _existing(root, clip_id, workspace_service)
    if cached is None:
        raise FileNotFoundError(f"No local transcript exists for source clip {clip_id}.")
    payload = cached[1]
    rows = payload["segments"][offset:offset + limit]
    next_offset = offset + len(rows)
    result = {
        "sourceClipId": clip_id,
        "totalCues": len(payload["segments"]),
        "offset": offset,
        "nextOffset": next_offset if next_offset < len(payload["segments"]) else None,
        "timeBase": "source-clip-playback-seconds",
        "cues": rows,
        "wordTimingAvailable": bool(payload["words"]),
    }
    if include_words:
        result["words"] = payload["words"]
    return result


def normalization_preview(root: Path, project: dict[str, Any], clip_id: str,
                          filename: str | None = None, workspace_service: Any = None) -> dict[str, Any]:
    clip, _asset, _audio = _source_clip(root, project, clip_id, workspace_service)
    source = Path(filename).expanduser() if filename else transcript_path(root, clip_id)
    if not source.is_absolute():
        source = root / source
    source = Path(workspace_service.resolve(str(source))) if workspace_service is not None else source.resolve(strict=True)
    try:
        source.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError("Transcript file must be inside the project folder.") from exc
    payload = _load_payload(source) if source.suffix.lower() == ".json" else None
    if payload is None:
        cues = parse_subtitles(source)
        segments = [{"text": row.text, "start": row.start, "end": row.end} for row in cues]
        words = []
    else:
        segments, words = payload["segments"], payload["words"]
    clip_duration = float(clip.get("duration") or 0)
    last_end = max((row["end"] for row in segments), default=0.0)
    if clip_duration > 0 and last_end > clip_duration + 1.0:
        raise ValueError(f"Transcript ends at {last_end:.3f}s, beyond source clip duration {clip_duration:.3f}s.")
    return {
        "sourceClipId": clip_id,
        "filename": source.name,
        "cueCount": len(segments),
        "wordCount": len(words),
        "wordTimingAvailable": bool(words),
        "durationSeconds": clip_duration or None,
        "lastCueEndSeconds": last_end,
        "ready": bool(segments),
        "writesNothing": True,
        "uploadsNothing": True,
    }


def import_transcript(root: Path, project: dict[str, Any], clip_id: str, filename: str,
                      workspace_service: Any = None) -> dict[str, Any]:
    _source_clip(root, project, clip_id, workspace_service)
    source = Path(filename).expanduser()
    if not source.is_absolute():
        source = root / source
    source = Path(workspace_service.resolve(str(source))) if workspace_service is not None else source.resolve(strict=True)
    try:
        source.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError("Transcript import must use a file inside the project folder.") from exc
    if source.suffix.lower() == ".json":
        payload = _load_payload(source)
    else:
        cues = parse_subtitles(source)
        payload = {
            "version": 1,
            "segments": [{"text": cue.text, "start": cue.start, "end": cue.end} for cue in cues],
            "words": [],
            "text": " ".join(cue.text for cue in cues),
            "source": source.name,
        }
    payload["sourceClipId"] = clip_id
    target = transcript_path(root, clip_id)
    if workspace_service is not None:
        target = Path(workspace_service.resolve(str(target), allow_missing=True))
    _write_payload(target, payload, overwrite=True)
    return {"success": True, "sourceClipId": clip_id, "transcriptPath": str(target),
            "cueCount": len(payload["segments"]), "wordCount": len(payload["words"]),
            "wordTimingPreserved": bool(payload["words"]), "sourceUnchanged": True}


def _subtitle_timestamp(seconds: float, separator: str) -> str:
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Subtitle timestamps must be finite and non-negative.")
    milliseconds = round(seconds * 1000)
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d}{separator}{millis:03d}"


def _subtitle_export_text(segments: list[dict[str, Any]], output_format: str) -> str:
    if not segments:
        raise ValueError("There are no transcript cues to export.")
    rows: list[str] = []
    previous_start = -1.0
    for index, cue in enumerate(segments, 1):
        start, end = float(cue["start"]), float(cue["end"])
        text = str(cue.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            continue
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start or start < previous_start:
            raise ValueError(f"Subtitle cue {index} has invalid or unordered timing.")
        previous_start = start
        separator = "," if output_format == "srt" else "."
        timestamp = f"{_subtitle_timestamp(start, separator)} --> {_subtitle_timestamp(end, separator)}"
        if output_format == "srt":
            rows.append(f"{index}\n{timestamp}\n{text}")
        else:
            rows.append(f"{timestamp}\n{text}")
    if not rows:
        raise ValueError("There is no caption text to export.")
    body = "\n\n".join(rows) + "\n"
    return body if output_format == "srt" else "WEBVTT\n\n" + body


def export_transcript(root: Path, clip_id: str, output: str | None = None,
                      workspace_service: Any = None, format: str | None = None) -> dict[str, Any]:
    cached = _existing(root, clip_id, workspace_service)
    if cached is None:
        raise FileNotFoundError(f"No local transcript exists for source clip {clip_id}.")
    inferred_extension = Path(output).suffix.lower() if output else ""
    inferred_format = "vtt" if inferred_extension == ".webvtt" else inferred_extension.lstrip(".")
    output_format = str(format or inferred_format or "json").strip().lower()
    if output_format not in {"json", "srt", "vtt"}:
        raise ValueError("Transcript export format must be json, srt or vtt.")
    allowed_extensions = {".vtt", ".webvtt"} if output_format == "vtt" else {f".{output_format}"}
    if output and Path(output).suffix and Path(output).suffix.lower() not in allowed_extensions:
        raise ValueError(f"Output filename extension must match the selected {output_format.upper()} format.")
    target = Path(output).expanduser() if output else (
        _transcript_dir(root) / f"{_safe_id(clip_id)}.export.{output_format}"
    )
    if not target.is_absolute():
        target = root / target
    target = Path(workspace_service.resolve(str(target), allow_missing=True)) if workspace_service is not None else target.resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError("Transcript export must remain inside the project folder.") from exc
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"Transcript export already exists: {target}")
    if output_format == "json":
        _write_payload(target, {**cached[1], "sourceClipId": clip_id}, overwrite=False)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(_subtitle_export_text(cached[1]["segments"], output_format), encoding="utf-8")
        temporary.replace(target)
    return {"success": True, "sourceClipId": clip_id, "path": str(target),
            "format": output_format, "bytes": target.stat().st_size, "overwroteExisting": False}


def narration_clip_ids(project: dict[str, Any]) -> list[str]:
    timeline = project.get("timeline") or {}
    tracks = {str(t.get("track_id") or t.get("id")): t for t in timeline.get("tracks", []) if isinstance(t, dict)}
    found = []
    for clip in timeline.get("clips", []):
        if not isinstance(clip, dict):
            continue
        kind = str(clip.get("kind") or "").lower()
        track = tracks.get(str(clip.get("track_id") or clip.get("trackId")), {})
        props = clip.get("properties") or {}
        role = str(props.get("role") or props.get("purpose") or "").lower() if isinstance(props, dict) else ""
        track_name = str(track.get("name") or "").lower()
        if kind == "audio" and ("narration" in track_name or role == "narration"):
            ident = clip.get("clip_id") or clip.get("id")
            if ident:
                found.append(str(ident))
    return found


def sync_plan(root: Path, project: dict[str, Any], clip_id: str,
              visual_track_id: str | None = None, max_alignment: float = 0.75,
              workspace_service: Any = None, revision: str | None = None) -> dict[str, Any]:
    if max_alignment < 0:
        raise ValueError("max_alignment must be non-negative.")
    narration_clip, _asset, _audio = _source_clip(root, project, clip_id, workspace_service)
    transcript = read_transcript(root, clip_id, offset=0, limit=500, include_words=True,
                                 workspace_service=workspace_service)
    clip_start = float(narration_clip.get("start", 0))
    source_in = float(narration_clip.get("source_in", 0))
    playback_rate = float(narration_clip.get("playback_rate", 1))
    clip_duration = float(narration_clip.get("duration", 0))
    if playback_rate <= 0 or clip_duration <= 0:
        raise ValueError("Narration clip needs a positive duration and playback rate.")
    source_end = source_in + clip_duration * playback_rate
    timeline = project.get("timeline") or {}
    tracks = {str(t.get("track_id") or t.get("id")): t for t in timeline.get("tracks", []) if isinstance(t, dict)}
    visuals = []
    for clip in timeline.get("clips", []):
        if not isinstance(clip, dict) or clip.get("kind") not in {"video", "image", "overlay"}:
            continue
        track_id = str(clip.get("track_id") or clip.get("trackId"))
        if visual_track_id and track_id != visual_track_id:
            continue
        track = tracks.get(track_id, {})
        if track.get("locked") or track.get("visible") is False:
            continue
        start = float(clip.get("start", 0))
        duration = float(clip.get("duration", 0))
        visuals.append({"clipId": clip.get("clip_id") or clip.get("id"), "trackId": track_id,
                        "start": start, "end": start + duration})
    rows = []
    for cue in transcript["cues"]:
        source_start, source_finish = float(cue["start"]), float(cue["end"])
        if source_finish <= source_in or source_start >= source_end:
            continue
        timeline_start = clip_start + (max(source_start, source_in) - source_in) / playback_rate
        timeline_end = clip_start + (min(source_finish, source_end) - source_in) / playback_rate
        candidates = sorted(
            visuals,
            key=lambda row: (0 if row["start"] < timeline_end and row["end"] > timeline_start
                             else min(abs(row["start"] - timeline_start), abs(row["end"] - timeline_end))),
        )
        chosen = candidates[0] if candidates else None
        skew = 0.0 if chosen and chosen["start"] < timeline_end and chosen["end"] > timeline_start else (
            min(abs(chosen["start"] - timeline_start), abs(chosen["end"] - timeline_end)) if chosen else None
        )
        rows.append({
            "sourceStart": source_start, "sourceEnd": source_finish,
            "timelineStart": timeline_start, "timelineEnd": timeline_end,
            "text": cue["text"],
            "clipId": chosen["clipId"] if chosen else None,
            "trackId": chosen["trackId"] if chosen else None,
            "alignmentSeconds": skew,
            "withinTolerance": bool(chosen and skew is not None and skew <= max_alignment),
        })
    return {"sourceClipId": clip_id, "revision": revision or _revision(project), "moments": rows,
            "readOnly": True, "maxAlignmentSeconds": max_alignment,
            "narrationTimelineStart": clip_start, "sourceIn": source_in,
            "playbackRate": playback_rate}


def _revision(project: dict[str, Any]) -> str:
    import hashlib
    encoded = json.dumps(project, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
