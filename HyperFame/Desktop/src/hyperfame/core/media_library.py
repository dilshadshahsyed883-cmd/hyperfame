"""Non-destructive media inventory with optional FFprobe metadata."""

from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator
from hyperfame.core.media_tools import hidden_subprocess_options, find_media_tool


VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".wmv", ".ts", ".m2ts", ".mpeg", ".mpg"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}
IGNORED_DIRECTORIES = {
    ".git", ".venv", "venv", "__pycache__", "node_modules", "dist", "build",
    ".hyperframes", "thumbnails", "cache", "capcut_draft", "scene_builder_export",
}


@dataclass
class MediaAsset:
    asset_id: str
    path: str
    relative_path: str
    filename: str
    media_type: str
    extension: str
    size_bytes: int
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    frame_rate: float | None = None
    has_audio: bool = False
    has_video: bool = False
    probe_status: str = "not scanned"

    def to_dict(self) -> dict:
        return asdict(self)


def _media_type(path: Path) -> str | None:
    extension = path.suffix.lower()
    if extension in VIDEO_EXTENSIONS:
        return "video"
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    return None


def _walk_files(root: Path) -> Iterator[Path]:
    for current, directories, filenames in __import__("os").walk(root):
        directories[:] = sorted(
            name for name in directories
            if name.lower() not in IGNORED_DIRECTORIES and not name.startswith(".")
        )
        for filename in sorted(filenames):
            path = Path(current) / filename
            if path.is_file() and not path.is_symlink():
                yield path


def _probe(path: Path, ffprobe: str | None) -> dict:
    if not ffprobe:
        return {}
    command = [
        ffprobe, "-v", "error", "-show_entries",
        "format=duration:stream=codec_type,width,height,avg_frame_rate",
        "-of", "json", str(path),
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=20, check=False,
            **hidden_subprocess_options(),
        )
        if result.returncode != 0:
            return {}
        return json.loads(result.stdout or "{}")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return {}


def _rate(value: str | None) -> float | None:
    if not value or value in {"0/0", "N/A"}:
        return None
    try:
        numerator, denominator = value.split("/", 1)
        divisor = float(denominator)
        return float(numerator) / divisor if divisor else None
    except (ValueError, ZeroDivisionError):
        return None


def scan_media_folder(folder: str | Path, *, probe_metadata: bool = True, cancel_event=None, progress=None, include=None) -> list[MediaAsset]:
    """Inventory supported media without moving, renaming or editing source files."""
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Media folder does not exist: {root}")
    ffprobe = find_media_tool("ffprobe") if probe_metadata else None
    assets: list[MediaAsset] = []
    for path in _walk_files(root):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Media scan cancelled.")
        kind = _media_type(path)
        if kind is None or (include is not None and not include(path, kind)):
            continue
        try:
            relative = path.relative_to(root).as_posix()
            size = path.stat().st_size
        except OSError:
            continue
        metadata = _probe(path, ffprobe) if ffprobe and kind != "image" else {}
        probe_status = "not scanned"
        if probe_metadata:
            if kind == "image":
                try:
                    from PIL import Image
                    with Image.open(path) as image:
                        width, height = image.size
                        image.verify()
                    metadata = {"streams": [{"codec_type": "video", "width": width, "height": height}]}
                    probe_status = "ok"
                except Exception:
                    probe_status = "unreadable"
            else:
                probe_status = "ok" if metadata.get("streams") else ("unreadable" if ffprobe else "ffprobe unavailable")
        streams = metadata.get("streams", []) if isinstance(metadata, dict) else []
        video = next((s for s in streams if s.get("codec_type") == "video"), {})
        audio = any(s.get("codec_type") == "audio" for s in streams)
        format_data = metadata.get("format", {}) if isinstance(metadata, dict) else {}
        try:
            duration = float(format_data["duration"]) if format_data.get("duration") else None
        except (TypeError, ValueError):
            duration = None
        assets.append(
            MediaAsset(
                asset_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{root.as_uri()}/{relative}")),
                path=str(path),
                relative_path=relative,
                filename=path.name,
                media_type=kind,
                extension=path.suffix.lower(),
                size_bytes=size,
                duration=duration,
                width=int(video["width"]) if video.get("width") else None,
                height=int(video["height"]) if video.get("height") else None,
                frame_rate=_rate(video.get("avg_frame_rate")),
                has_audio=audio,
                has_video=bool(video),
                probe_status=probe_status,
            )
        )
        if progress:
            progress(len(assets))
    return assets



def referenced_media_paths(document: dict, root: Path) -> set[Path]:
    """Collect explicit media-path fields, not arbitrary matching document text."""
    names = {"path", "filepath", "relativepath", "sourcepath", "sourcefile",
             "mediafile", "mediapath", "filename", "file", "audiofile", "videofile", "imagefile"}
    result = set()

    def visit(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if isinstance(child, str) and key.replace("_", "").casefold() in names:
                    candidate = Path(child.replace("\\", "/")).expanduser()
                    if _media_type(candidate):
                        try:
                            result.add((root / candidate).resolve())
                        except (OSError, ValueError):
                            pass
                else:
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    visit(document)
    return result

