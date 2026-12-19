"""FFmpeg/FFprobe provisioning adapted from the supplied NFL Clip Extractor bootstrap."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from hyperfame.core.media_tools import hidden_subprocess_options

DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "NFLClipExtractor"
TOOLS = DATA / "tools" / "ffmpeg"


def subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    temp = DATA / "temp"
    temp.mkdir(parents=True, exist_ok=True)
    env["TEMP"] = env["TMP"] = env["TMPDIR"] = str(temp)
    env["PATH"] = str(TOOLS) + os.pathsep + env.get("PATH", "")
    return env


def ffmpeg_ready() -> bool:
    env = subprocess_env()
    for name in ("ffmpeg", "ffprobe"):
        exe = shutil.which(name, path=env["PATH"])
        if not exe:
            return False
        try:
            subprocess.run(
                [exe, "-version"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=15,
                env=env,
                **hidden_subprocess_options(),
            )
        except (OSError, subprocess.SubprocessError):
            return False
    return True


def prepare_ffmpeg() -> None:
    if ffmpeg_ready():
        return
    if os.name != "nt":
        raise RuntimeError("FFmpeg and FFprobe are required. Install them and make both available on PATH.")
    DATA.mkdir(parents=True, exist_ok=True)
    TOOLS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nfl-ffmpeg-", dir=DATA / "temp") as tmp:
        archive = Path(tmp) / "ffmpeg.zip"
        request = urllib.request.Request(
            "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
            headers={"User-Agent": "AI-Video-Studio-FFmpeg-Setup"},
        )
        with urllib.request.urlopen(request, timeout=120) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output, 1024 * 1024)
        with zipfile.ZipFile(archive) as package:
            for name in ("ffmpeg.exe", "ffprobe.exe"):
                matches = [
                    item for item in package.infolist()
                    if Path(item.filename).name.lower() == name and not item.is_dir()
                ]
                if len(matches) != 1:
                    raise RuntimeError(f"Unexpected FFmpeg package: {name}")
                staged = Path(tmp) / name
                with package.open(matches[0]) as source, staged.open("wb") as target:
                    shutil.copyfileobj(source, target)
                subprocess.run(
                    [str(staged), "-version"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=True,
                    timeout=30,
                    **hidden_subprocess_options(),
                )
                os.replace(staged, TOOLS / name)
    if not ffmpeg_ready():
        raise RuntimeError("FFmpeg/FFprobe installation did not pass startup checks.")
