"""Small, cached previews for the C Builder media inventory.

Images use Qt's image reader. Video thumbnails and audio waveforms use the
optional FFmpeg executable already used by HyperFame's media workflows.
Source media is opened read-only; only derived previews are written to cache.
"""
from __future__ import annotations

from array import array
import hashlib
import os
import uuid
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPen
from hyperfame.core.media_tools import hidden_subprocess_options


def _cache_target(source: Path, cache_dir: str | Path) -> Path:
    info = source.stat()
    identity = f"{source.resolve()}|{info.st_size}|{info.st_mtime_ns}"
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    folder = Path(cache_dir).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.png"


def _image_preview(source: Path, target: Path, width: int, height: int) -> str:
    reader = QImageReader(str(source))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid():
        size.scale(QSize(width, height), Qt.AspectRatioMode.KeepAspectRatio)
        reader.setScaledSize(size)
    image = reader.read()
    if image.isNull():
        return reader.errorString() or "Image preview is unavailable."
    if not image.save(str(target), "PNG"):
        return "Unable to save the image preview."
    return "Image preview"


def _video_preview(source: Path, target: Path, width: int, height: int, duration: float | None) -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return "FFmpeg is not installed; video metadata is still available."
    seek = min(1.0, max(0.0, float(duration or 0.0) * 0.1))
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{seek:.3f}",
        "-i", str(source), "-frames:v", "1",
        "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease",
        "-y", str(target),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False, **hidden_subprocess_options())
    except (OSError, subprocess.SubprocessError) as exc:
        return f"Video preview failed: {exc}"
    if result.returncode != 0 or not target.is_file() or target.stat().st_size < 1:
        return (result.stderr or "FFmpeg could not create a video preview.").strip()[-500:]
    return "Video thumbnail"


def _audio_waveform(source: Path, target: Path, width: int, height: int) -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return "FFmpeg is not installed; audio metadata is still available."
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(source),
        "-t", "30", "-ac", "1", "-ar", "4000", "-f", "s16le", "pipe:1",
    ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=20, check=False, **hidden_subprocess_options())
    except (OSError, subprocess.SubprocessError) as exc:
        return f"Audio preview failed: {exc}"
    if result.returncode != 0 or not result.stdout:
        return "FFmpeg could not create an audio waveform."
    samples = array("h")
    samples.frombytes(result.stdout[: len(result.stdout) - (len(result.stdout) % samples.itemsize)])
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return "Audio waveform is empty."

    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor("#111827"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    center = height // 2
    painter.setPen(QPen(QColor("#475569"), 1))
    painter.drawLine(0, center, width, center)
    painter.setPen(QPen(QColor("#60A5FA"), 1))
    count = len(samples)
    amplitude = max(1, height // 2 - 12)
    for x in range(width):
        start = x * count // width
        end = max(start + 1, (x + 1) * count // width)
        peak = max(abs(value) for value in samples[start:end]) / 32768.0
        span = max(1, int(peak * amplitude))
        painter.drawLine(x, center - span, x, center + span)
    painter.end()
    if not image.save(str(target), "PNG"):
        return "Unable to save the audio waveform."
    return "Audio waveform (first 30 seconds)"


def create_media_preview(
    asset: Any,
    cache_dir: str | Path,
    *,
    width: int = 640,
    height: int = 360,
) -> tuple[str | None, str]:
    """Create or reuse a preview image; returns (preview_path, description)."""
    try:
        source = Path(asset.path).expanduser().resolve(strict=True)
        if not source.is_file() or source.is_symlink():
            return None, "Media file is missing or is not an ordinary file."
        target = _cache_target(source, cache_dir)
        if target.is_file() and not target.is_symlink() and target.stat().st_size > 0:
            try:
                os.utime(target, None)
            except OSError:
                pass
            return str(target), "Cached preview"
        pending = target.with_name(f".preview-{uuid.uuid4().hex}.png")
        try:
            kind = str(getattr(asset, "media_type", "")).lower()
            if kind == "image":
                description = _image_preview(source, pending, width, height)
            elif kind == "video":
                description = _video_preview(source, pending, width, height, getattr(asset, "duration", None))
            elif kind == "audio":
                description = _audio_waveform(source, pending, width, min(height, 180))
            else:
                return None, "No preview is available for this media type."
            if pending.is_file() and pending.stat().st_size > 0 and not QImage(str(pending)).isNull():
                os.replace(pending, target)
                return str(target), description
            return None, description
        finally:
            pending.unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        return None, f"Preview unavailable: {exc}"
