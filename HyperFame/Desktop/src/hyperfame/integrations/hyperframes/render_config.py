"""Validated render settings for the official HyperFrames CLI."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


SUPPORTED_FORMATS = frozenset({"mp4", "webm", "mov", "gif", "png-sequence", "hls"})
SUPPORTED_QUALITIES = frozenset({"draft", "looks", "delivery", "standard", "high"})


@dataclass(frozen=True)
class HyperFramesRenderConfig:
    format: str = "mp4"
    fps: float | None = None
    quality: str = "looks"
    workers: int | None = None
    no_browser_gpu: bool = False

    def validate(self) -> None:
        if self.format not in SUPPORTED_FORMATS:
            raise ValueError(f"Unsupported HyperFrames output format: {self.format}")
        if self.quality not in SUPPORTED_QUALITIES:
            raise ValueError(f"Unsupported HyperFrames quality preset: {self.quality}")
        if self.fps is not None and not 1 <= float(self.fps) <= 240:
            raise ValueError("Render frame rate must be between 1 and 240 FPS.")
        if self.workers is not None and not 1 <= int(self.workers) <= 24:
            raise ValueError("Render workers must be between 1 and 24, or automatic.")

    def to_arguments(self, output_file: str | Path) -> list[str]:
        self.validate()
        output = Path(output_file).expanduser().resolve()
        arguments = ["render", "--output", str(output), "--format", self.format,
                     "--quality", self.quality]
        # Never spend a full browser capture on a composition that already has
        # blocking correctness findings. The CLI reports the exact lint failure.
        arguments.append("--strict")
        if self.fps is not None:
            arguments.extend(["--fps", f"{float(self.fps):g}"])
        arguments.extend(["--workers", str(self.workers) if self.workers else "auto"])
        if self.no_browser_gpu:
            arguments.append("--no-browser-gpu")
        return arguments
