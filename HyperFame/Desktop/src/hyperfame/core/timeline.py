"""Application-owned, renderer-neutral timeline data model."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from math import isfinite
from typing import Any
import uuid


class TimelineError(ValueError):
    """Raised when timeline data is malformed."""


def _positive(value: float, label: str, *, allow_zero: bool = False) -> float:
    number = float(value)
    if not isfinite(number) or (number < 0 if allow_zero else number <= 0):
        qualifier = "non-negative" if allow_zero else "positive"
        raise TimelineError(f"{label} must be a finite {qualifier} number.")
    return number


@dataclass
class TimelineTrack:
    name: str
    kind: str = "video"
    track_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    muted: bool = False
    visible: bool = True
    locked: bool = False
    order: int = 0

    def validate(self) -> None:
        if self.kind not in {"video", "image", "audio", "text", "overlay", "layer"}:
            raise TimelineError(f"Unsupported track kind: {self.kind}")


@dataclass
class TimelineClip:
    asset_id: str
    track_id: str
    start: float
    duration: float
    kind: str = "video"
    clip_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    source_in: float = 0.0
    playback_rate: float = 1.0
    volume: float = 1.0
    opacity: float = 1.0
    label: str = ""
    properties: dict[str, Any] = field(default_factory=dict)

    @property
    def end(self) -> float:
        return self.start + self.duration

    def validate(self) -> None:
        if not self.asset_id or not self.track_id:
            raise TimelineError("Every clip must reference an asset and a track.")
        _positive(self.start, "Clip start", allow_zero=True)
        _positive(self.duration, "Clip duration")
        _positive(self.source_in, "Source in-point", allow_zero=True)
        _positive(self.playback_rate, "Playback rate")
        volume = _positive(self.volume, "Volume", allow_zero=True)
        opacity = _positive(self.opacity, "Opacity", allow_zero=True)
        if volume > 4:
            raise TimelineError("Clip volume must not exceed 4.0.")
        if opacity > 1:
            raise TimelineError("Clip opacity must be between 0.0 and 1.0.")
        if self.kind not in {"video", "image", "audio", "text", "overlay", "layer"}:
            raise TimelineError(f"Unsupported clip kind: {self.kind}")
        if not isinstance(self.properties, dict):
            raise TimelineError("Clip properties must be an object.")


@dataclass
class TimelineDocument:
    fps: float = 30.0
    tracks: list[TimelineTrack] = field(default_factory=list)
    clips: list[TimelineClip] = field(default_factory=list)
    duration: float = 0.0
    version: int = 1

    def validate(self) -> None:
        _positive(self.fps, "Timeline frame rate")
        _positive(self.duration, "Timeline duration", allow_zero=True)
        track_ids = set()
        for track in self.tracks:
            track.validate()
            if track.track_id in track_ids:
                raise TimelineError(f"Duplicate track ID: {track.track_id}")
            track_ids.add(track.track_id)
        clip_ids = set()
        for clip in self.clips:
            clip.validate()
            if clip.clip_id in clip_ids:
                raise TimelineError(f"Duplicate clip ID: {clip.clip_id}")
            clip_ids.add(clip.clip_id)
            if clip.track_id not in track_ids:
                raise TimelineError(f"Clip references unknown track: {clip.track_id}")
        calculated_end = max((clip.end for clip in self.clips), default=0.0)
        if self.duration and calculated_end > self.duration + (1 / self.fps):
            raise TimelineError("A clip extends beyond the declared timeline duration.")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "version": self.version,
            "fps": self.fps,
            "duration": max(self.duration, max((c.end for c in self.clips), default=0.0)),
            "tracks": [asdict(track) for track in self.tracks],
            "clips": [asdict(clip) for clip in self.clips],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TimelineDocument":
        if not isinstance(data, dict):
            raise TimelineError("Timeline must be a JSON object.")
        try:
            timeline = cls(
                fps=float(data.get("fps", 30.0)),
                duration=float(data.get("duration", 0.0)),
                version=int(data.get("version", 1)),
                tracks=[TimelineTrack(**item) for item in data.get("tracks", [])],
                clips=[TimelineClip(**item) for item in data.get("clips", [])],
            )
        except (TypeError, ValueError, KeyError) as exc:
            raise TimelineError(f"Invalid timeline data: {exc}") from exc
        timeline.validate()
        return timeline
