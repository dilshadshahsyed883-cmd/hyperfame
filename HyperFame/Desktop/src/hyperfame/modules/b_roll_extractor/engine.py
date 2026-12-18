"""HyperFame-native backend for B-roll review and FFmpeg segment extraction."""
from __future__ import annotations
import os, re, shutil, subprocess, threading, time, uuid
from pathlib import Path
from typing import Callable

VIDEO_EXTENSIONS = frozenset({".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"})
SEGMENT_EXTENSIONS = VIDEO_EXTENSIONS | frozenset({".mpg", ".mpeg", ".ts", ".mts", ".m2ts", ".flv"})
TEMP_MARKERS = (".converting.", ".part.", ".tmp.", ".partial.")

def natural_key(path):
    return [int(p) if p.isdigit() else p.casefold() for p in re.split(r"(\d+)", Path(path).name)]

class FolderQueue:
    """Only expose direct child videos stable for at least two seconds."""
    def __init__(self, folder, stable_seconds=2.0):
        self.folder = Path(folder).expanduser().resolve()
        self.stable_seconds = max(0.0, float(stable_seconds))
        self.observed = {}

    def scan(self, now=None):
        if not self.folder.is_dir():
            raise NotADirectoryError(self.folder)
        now = time.monotonic() if now is None else float(now)
        candidates, live = [], set()
        for path in self.folder.iterdir():
            if path.is_symlink() or not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            if any(marker in path.name.lower() for marker in TEMP_MARKERS):
                continue
            live.add(path)
            try:
                stat = path.stat()
                signature = (stat.st_size, stat.st_mtime_ns)
                old = self.observed.get(path)
                if old is None or old[0] != signature:
                    self.observed[path] = (signature, now)
                elif stat.st_size > 0 and now - old[1] >= self.stable_seconds:
                    candidates.append(path)
            except OSError:
                continue
        self.observed = {p: v for p, v in self.observed.items() if p in live}
        return sorted(candidates, key=natural_key)

def keep_file(path):
    """Move into Kept without overwriting existing files."""
    original = Path(path).expanduser()
    if original.is_symlink():
        raise ValueError("Select a regular, non-symlink video file.")
    source = original.resolve(strict=True)
    if not source.is_file():
        raise ValueError("Select a regular video file.")
    folder = source.parent / "Kept"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / source.name
    while True:
        if target.exists():
            target = folder / f"{source.stem}_{uuid.uuid4().hex[:8]}{source.suffix}"
            continue
        try:
            os.link(source, target)
            source.unlink()
            return target
        except FileExistsError:
            continue
        except OSError:
            try:
                with target.open("xb") as out, source.open("rb") as incoming:
                    shutil.copyfileobj(incoming, out)
                source.unlink()
                return target
            except FileExistsError:
                continue
            except Exception:
                target.unlink(missing_ok=True)
                raise

def recycle_file(path):
    """Send to the OS recycle bin; never permanently delete."""
    original = Path(path).expanduser()
    if original.is_symlink():
        raise ValueError("Select a regular, non-symlink video file.")
    source = original.resolve(strict=True)
    if not source.is_file():
        raise ValueError("Select a regular video file.")
    try:
        from send2trash import send2trash
    except ImportError as exc:
        raise RuntimeError("Install Send2Trash to enable recycle-bin removal.") from exc
    send2trash(str(source))

def sanitize_keyword(keyword):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(keyword or ""))
    return value.strip().rstrip(". ") or "B-roll"

def next_numbered_output(output_dir, keyword, extension):
    folder = Path(output_dir).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    safe = sanitize_keyword(keyword)
    pattern = re.compile(rf"^{re.escape(safe)}\s+(\d+)$", re.IGNORECASE)
    used = {int(m.group(1)) for p in folder.iterdir() if (m := pattern.fullmatch(p.stem))}
    number = 1
    while number in used:
        number += 1
    suffix = str(extension)
    if not suffix.startswith("."):
        suffix = "." + suffix
    return folder / f"{safe} {number}{suffix.lower()}"

def find_ffmpeg(configured=None):
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
    found = shutil.which("ffmpeg")
    if found:
        return found
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    candidate = Path(__file__).resolve().parent / exe
    return str(candidate) if candidate.is_file() else ""

def build_ffmpeg_args(source, target, start_ms, duration_ms):
    source, target = Path(source), Path(target)
    if type(start_ms) is not int or type(duration_ms) is not int or start_ms < 0 or duration_ms <= 0:
        raise ValueError("Use non-negative integer start and positive integer duration in milliseconds.")
    args = ["-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{start_ms/1000:.3f}",
            "-i", str(source), "-t", f"{duration_ms/1000:.3f}", "-map", "0:v?", "-map", "0:a?",
            "-c", "copy", "-avoid_negative_ts", "make_zero"]
    if target.suffix.lower() in {".mp4", ".m4v", ".mov"}:
        args += ["-movflags", "+faststart"]
    return args + ["-n", str(target)]

def _publish(temp_path, output_dir, keyword, extension):
    while True:
        target = next_numbered_output(output_dir, keyword, extension)
        try:
            os.link(temp_path, target)
            temp_path.unlink()
            return target
        except FileExistsError:
            continue
        except OSError:
            try:
                with target.open("xb") as out, temp_path.open("rb") as src:
                    shutil.copyfileobj(src, out)
                temp_path.unlink()
                return target
            except FileExistsError:
                continue
            except Exception:
                target.unlink(missing_ok=True)
                raise

def extract_segment(source, output_dir, keyword="B-roll", start_ms=0, duration_ms=3000,
                    ffmpeg_path=None, cancel_event=None, progress=None, timeout_seconds=600):
    """Extract a source time range with stream copy and collision-safe output naming."""
    original_source = Path(source).expanduser()
    if original_source.is_symlink():
        raise ValueError("Select a supported, non-symlink video file.")
    source = original_source.resolve(strict=True)
    if not source.is_file() or source.suffix.lower() not in SEGMENT_EXTENSIONS:
        raise ValueError("Select a supported regular video file.")
    if type(start_ms) is not int or type(duration_ms) is not int or start_ms < 0 or duration_ms <= 0:
        raise ValueError("Start must be non-negative and duration positive, in integer milliseconds.")
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("B-roll extraction cancelled.")
    ffmpeg = find_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        raise FileNotFoundError("FFmpeg was not found. Install it or configure its executable path.")
    output = Path(output_dir).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    ext = source.suffix.lower()
    temp = output / f".{sanitize_keyword(keyword)}-{uuid.uuid4().hex}.partial{ext}"
    emit = progress or (lambda event: None)
    proc = None
    try:
        emit({"stage": "B-roll extraction", "status": "starting", "source": source.name,
              "start_ms": start_ms, "duration_ms": duration_ms})
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.Popen([ffmpeg, *build_ffmpeg_args(source, temp, start_ms, duration_ms)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", creationflags=flags)
        began = time.monotonic()
        while True:
            if cancel_event is not None and cancel_event.is_set():
                proc.kill(); proc.wait()
                raise InterruptedError("B-roll extraction cancelled.")
            if time.monotonic() - began > timeout_seconds:
                proc.kill(); proc.wait()
                raise TimeoutError("FFmpeg segment extraction timed out.")
            try:
                # Drain stderr while waiting, so a noisy FFmpeg process cannot block on a full pipe.
                _, error = proc.communicate(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                continue
        error = error or ""
        if proc.returncode:
            raise RuntimeError(error[-2000:].strip() or f"FFmpeg exited with code {proc.returncode}.")
        if not temp.is_file() or temp.stat().st_size == 0:
            raise RuntimeError("FFmpeg completed without producing a valid segment.")
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("B-roll extraction cancelled.")
        result = _publish(temp, output, keyword, ext)
        emit({"stage": "B-roll extraction", "status": "completed", "output": str(result)})
        return result
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill(); proc.wait()
        temp.unlink(missing_ok=True)

class SegmentCursor:
    """Navigation state for KEEP, SKIP, replay and seek actions."""
    def __init__(self, duration_ms, segment_ms=3000):
        if type(duration_ms) is not int or duration_ms <= 0:
            raise ValueError("Video duration must be positive integer milliseconds.")
        if type(segment_ms) is not int or segment_ms not in (2000, 3000, 4000):
            raise ValueError("Segment duration must be 2, 3, or 4 seconds.")
        self.duration_ms, self.segment_ms, self.start_ms = duration_ms, segment_ms, 0

    @property
    def end_ms(self):
        return min(self.duration_ms, self.start_ms + self.segment_ms)

    @property
    def finished(self):
        return self.start_ms >= self.duration_ms

    def skip(self, multiplier=1):
        if type(multiplier) is not int or multiplier not in (1, 2, 3, 5, 10):
            raise ValueError("Skip multiplier must be 1, 2, 3, 5, or 10.")
        self.start_ms = min(self.duration_ms, self.start_ms + self.segment_ms * multiplier)
        return self.start_ms

    def seek(self, position_ms):
        if type(position_ms) is not int:
            raise ValueError("Seek position must be integer milliseconds.")
        self.start_ms = min(self.duration_ms, max(0, position_ms))
        return self.start_ms

    def replay(self):
        return self.start_ms, self.end_ms

