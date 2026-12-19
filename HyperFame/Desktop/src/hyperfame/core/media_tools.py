"""Shared, non-interactive discovery and Windows console options for media tools."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess


def hidden_subprocess_options() -> dict[str, int]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def find_media_tool(name: str, configured=None) -> str:
    if name not in ("ffmpeg", "ffprobe"):
        raise ValueError("Unknown media tool")
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
    found = shutil.which(name)
    if found:
        return found
    if os.name != "nt":
        return ""
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    package = Path(__file__).resolve().parents[1]
    roots = [
        local / "HyperFame" / "tools" / "ffmpeg",
        local / "NFLClipExtractor" / "tools" / "ffmpeg",
        package / "modules" / "ai_video_studio" / "tools" / "ffmpeg",
        package / "modules" / "b_roll_extractor",
    ]
    for root in roots:
        for candidate in (root / (name + ".exe"), root / "bin" / (name + ".exe")):
            if candidate.is_file():
                return str(candidate.resolve())
    # WinGet can install FFmpeg after the desktop process inherited its PATH.
    packages = local / "Microsoft" / "WinGet" / "Packages"
    for folder in sorted(packages.glob("*[Ff][Ff]mpeg*"), reverse=True):
        for candidate in sorted(folder.glob("*/bin/" + name + ".exe"), reverse=True):
            if candidate.is_file():
                return str(candidate.resolve())
    return ""


def configure_media_path() -> None:
    """Make auto-detected tools visible to child engines, without changing system PATH."""
    for name in ("ffmpeg", "ffprobe"):
        tool = find_media_tool(name)
        if tool and not shutil.which(name):
            os.environ["PATH"] = str(Path(tool).parent) + os.pathsep + os.environ.get("PATH", "")
