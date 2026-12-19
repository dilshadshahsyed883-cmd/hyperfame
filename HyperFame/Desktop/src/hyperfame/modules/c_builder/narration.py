"""Narration, script and timestamped transcript ingestion."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from hyperfame.core.transcript import TranscriptCue, parse_subtitles
from hyperfame.core.media_tools import hidden_subprocess_options


def _time_value(row: dict[str, Any], edge: str) -> float | None:
    for key in (edge, f"{edge}Seconds"):
        value = row.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    milliseconds = row.get(f"{edge}Ms")
    if isinstance(milliseconds, (int, float)):
        return float(milliseconds) / 1000.0
    return None


def parse_narration_json(path: str | Path) -> list[TranscriptCue]:
    """Read common C Builder transcript JSON shapes without rewriting the file."""
    source = Path(path).expanduser()
    try:
        payload = json.loads(source.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read narration JSON: {exc}") from exc

    rows: Any = payload
    if isinstance(payload, dict):
        rows = payload.get("segments", payload.get("cues", payload.get("sourceSegments")))
        if rows is None and isinstance(payload.get("narration"), dict):
            rows = payload["narration"].get("segments")
        if rows is None and isinstance(payload.get("transcript"), dict):
            rows = payload["transcript"].get("segments")
    if not isinstance(rows, list):
        raise ValueError("Narration JSON must contain a segments or cues array.")

    cues: list[TranscriptCue] = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Narration segment {index} must be an object.")
        start = _time_value(row, "start")
        end = _time_value(row, "end")
        text = row.get("text", row.get("content", ""))
        if start is None or end is None or not isinstance(text, str) or end <= start or start < 0:
            raise ValueError(f"Narration segment {index} has invalid timing or text.")
        cues.append(TranscriptCue(index, start, end, text.strip()))
    cues.sort(key=lambda cue: (cue.start, cue.index))
    return [TranscriptCue(i, cue.start, cue.end, cue.text) for i, cue in enumerate(cues, 1)]


def parse_transcript_file(path: str | Path) -> list[TranscriptCue]:
    source = Path(path).expanduser()
    if source.suffix.lower() == ".json":
        return parse_narration_json(source)
    if source.suffix.lower() not in {".srt", ".vtt", ".webvtt"}:
        raise ValueError("Choose an SRT, WebVTT or narration JSON file.")
    return parse_subtitles(source)


def script_to_cues(script: str, *, characters_per_second: float = 14.0) -> list[TranscriptCue]:
    """Create approximate editable cue timing from paragraphs; no speech is synthesized."""
    if characters_per_second <= 0:
        raise ValueError("Characters per second must be positive.")
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", script) if part.strip()]
    if not paragraphs:
        paragraphs = [part.strip() for part in re.split(r"(?<=[.!?])\s+", script) if part.strip()]
    cues: list[TranscriptCue] = []
    cursor = 0.0
    for index, text in enumerate(paragraphs, 1):
        duration = max(1.5, len(text) / characters_per_second)
        cues.append(TranscriptCue(index, cursor, cursor + duration, text))
        cursor += duration
    return cues


def duration_cues(duration: float, scene_seconds: float = 4.0) -> list[TranscriptCue]:
    """Create untitled visual timing windows when audio exists but no transcript does."""
    if duration <= 0 or scene_seconds <= 0:
        raise ValueError("Narration and scene durations must be positive.")
    cues: list[TranscriptCue] = []
    cursor = 0.0
    while cursor < duration:
        end = min(duration, cursor + scene_seconds)
        cues.append(TranscriptCue(len(cues) + 1, cursor, end, ""))
        cursor = end
    return cues


def probe_audio_duration(path: str | Path) -> float | None:
    """Return FFprobe duration when installed; otherwise leave duration unknown."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    command = [
        ffprobe, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(Path(path).expanduser()),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False, **hidden_subprocess_options())
        if result.returncode:
            return None
        value = float(result.stdout.strip())
        return value if value > 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _format_srt_timestamp(seconds: float) -> str:
    if seconds < 0:
        raise ValueError("Subtitle timestamps cannot be negative.")
    milliseconds = round(seconds * 1000)
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d},{millis:03d}"


def export_srt(cues: list[TranscriptCue], destination: str | Path) -> Path:
    """Write editable transcript cues to UTF-8 SubRip without altering cue timing."""
    if not cues:
        raise ValueError("There are no transcript cues to export.")
    rows: list[str] = []
    previous_start = -1.0
    for index, cue in enumerate(cues, 1):
        if cue.start < 0 or cue.end <= cue.start or cue.start < previous_start:
            raise ValueError(f"Subtitle cue {index} has invalid or unordered timing.")
        previous_start = cue.start
        text = cue.text.strip()
        if not text:
            continue
        rows.append(
            f"{index}\n{_format_srt_timestamp(cue.start)} --> "
            f"{_format_srt_timestamp(cue.end)}\n{text}"
        )
    if not rows:
        raise ValueError("There is no caption text to export.")
    path = Path(destination).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n\n".join(rows) + "\n", encoding="utf-8")
    return path
