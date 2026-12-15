"""SRT/WebVTT transcript parsing for narration-led editing."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from pathlib import Path


TIMESTAMP = re.compile(
    r"(?:(?P<hours>\d{1,2}):)?(?P<minutes>\d{2}):"
    r"(?P<seconds>\d{2})[,.](?P<millis>\d{1,3})"
)
ARROW = re.compile(r"^\s*(\S+)\s+-->\s+(\S+)(?:\s+.*)?$")


class TranscriptError(ValueError):
    """Raised when a subtitle/transcript file cannot be parsed."""


@dataclass
class TranscriptCue:
    index: int
    start: float
    end: float
    text: str

    @property
    def duration(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict:
        return asdict(self)


def parse_timestamp(value: str) -> float:
    match = TIMESTAMP.fullmatch(value.strip())
    if not match:
        raise TranscriptError(f"Invalid subtitle timestamp: {value!r}")
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes"))
    seconds = int(match.group("seconds"))
    millis = int(match.group("millis").ljust(3, "0"))
    if minutes >= 60 or seconds >= 60:
        raise TranscriptError(f"Out-of-range subtitle timestamp: {value!r}")
    return hours * 3600 + minutes * 60 + seconds + millis / 1000


def parse_subtitles(source: str | Path) -> list[TranscriptCue]:
    """Parse an SRT or WebVTT file into ordered timestamped cues."""
    path = Path(source).expanduser()
    try:
        content = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise TranscriptError(f"Unable to read transcript: {exc}") from exc
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cues: list[TranscriptCue] = []
    index = 0
    cursor = 0
    while cursor < len(lines):
        line = lines[cursor].strip()
        if not line or line.upper().startswith(("WEBVTT", "NOTE ", "STYLE", "REGION")):
            cursor += 1
            continue
        if line.startswith(("Kind:", "Language:")) or line.isdigit():
            cursor += 1
            continue
        match = ARROW.match(line)
        if not match:
            cursor += 1
            continue
        start = parse_timestamp(match.group(1))
        end = parse_timestamp(match.group(2))
        cursor += 1
        text_lines: list[str] = []
        while cursor < len(lines) and lines[cursor].strip():
            text_lines.append(lines[cursor].strip())
            cursor += 1
        text = " ".join(text_lines).strip()
        if end <= start:
            raise TranscriptError(f"Subtitle cue {index + 1} has an invalid time range.")
        if text:
            if cues and start < cues[-1].start:
                raise TranscriptError("Subtitle cues must be ordered by start time.")
            index += 1
            cues.append(TranscriptCue(index, start, end, text))
    return cues
