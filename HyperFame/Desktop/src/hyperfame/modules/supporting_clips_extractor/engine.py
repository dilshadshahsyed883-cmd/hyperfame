"""Supporting Clips backend adapted from NFL Clip Extractor; no GUI dependencies."""
from __future__ import annotations
import concurrent.futures as cf
import hashlib, json, os, re, shutil, subprocess, time, uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from hyperfame.core.media_tools import find_media_tool

MAX_DURATION_MS = 86_400_000
MAX_RANGES = 1000
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".ts", ".mts", ".m2ts"}
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"}


def parse_timestamp(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("Timestamp must be seconds or HH:MM:SS.mmm.")
    raw = str(value).strip()
    if not re.fullmatch(r"\d+(?::\d{1,2}){0,2}(?:\.\d{1,3})?", raw):
        raise ValueError("Use seconds or HH:MM:SS.mmm.")
    parts = raw.split(":")
    whole, _, fraction = parts[-1].partition(".")
    seconds = int(whole)
    if len(parts) > 1:
        if seconds >= 60 or (len(parts) == 3 and int(parts[1]) >= 60):
            raise ValueError("Minutes and seconds must be below 60.")
        seconds += int(parts[-2]) * 60
    if len(parts) == 3:
        seconds += int(parts[0]) * 3600
    return seconds * 1000 + int(fraction.ljust(3, "0") or "0")


def format_timestamp(ms):
    seconds, millis = divmod(int(ms), 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def youtube_video_url(value):
    if not isinstance(value, str):
        raise ValueError("A YouTube video URL is required.")
    parsed = urlparse(value.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password or host not in YOUTUBE_HOSTS:
        raise ValueError("Use a valid YouTube video URL.")
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif re.fullmatch(r"/(shorts|live|embed)/[^/]+/?", parsed.path):
            video_id = parsed.path.rstrip("/").rsplit("/", 1)[-1]
        else:
            video_id = ""
    else:
        video_id = parsed.path.strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Use a single YouTube video URL, not a playlist or channel.")
    return f"https://www.youtube.com/watch?v={video_id}"


def load_scan_result(path):
    file = Path(path)
    if file.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("GPU scan JSON exceeds 2 MiB.")
    data = json.loads(file.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("state") != "review":
        raise ValueError("Expected reviewed GPU scan JSON with state='review'.")
    duration, digest, ranges = data.get("duration_ms"), data.get("source_sha256"), data.get("ranges")
    if type(duration) is not int or not 0 < duration <= MAX_DURATION_MS:
        raise ValueError("Invalid source duration_ms.")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Invalid source SHA256.")
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= MAX_RANGES:
        raise ValueError("Expected 1–1000 clip ranges.")
    for i, item in enumerate(ranges, 1):
        if (not isinstance(item, dict) or type(item.get("start_ms")) is not int
                or type(item.get("end_ms")) is not int
                or not 0 <= item["start_ms"] < item["end_ms"] <= duration):
            raise ValueError(f"Invalid clip range #{i}.")
    return data


def build_local_manual_scan(source, ranges, ffmpeg_path=None, ffprobe_path=None, cancel_event=None):
    """Probe and hash a local source, then create a validated manual range scan."""
    path = Path(source).expanduser()
    if path.is_symlink():
        raise ValueError("Select a regular, non-symlink source video.")
    path = path.resolve(strict=True)
    info = probe_video(path, ffprobe_path or find_ffprobe(ffmpeg_path), cancel_event)
    digest = sha256_file(path, cancel_event)
    return build_manual_scan(info["duration_ms"], digest, ranges)


def build_manual_scan(duration_ms, source_sha256, ranges):
    if type(duration_ms) is not int or not 0 < duration_ms <= MAX_DURATION_MS:
        raise ValueError("Video duration must be within 24 hours.")
    if not isinstance(source_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", source_sha256):
        raise ValueError("Invalid source SHA256.")
    if not isinstance(ranges, (list, tuple)) or not 1 <= len(ranges) <= MAX_RANGES:
        raise ValueError("Add 1–1000 manual ranges.")
    result = []
    for i, pair in enumerate(ranges, 1):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError(f"Manual range #{i} must contain start and end.")
        start, end = pair
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= duration_ms:
            raise ValueError(f"Manual range #{i} is outside the source duration.")
        result.append({"start_ms": start, "end_ms": end, "origin": "manual"})
    return {"source_sha256": source_sha256, "duration_ms": duration_ms, "state": "review", "ranges": result}


def find_ffmpeg(configured=None):
    if configured and Path(configured).expanduser().is_file():
        return str(Path(configured).expanduser().resolve())
    return find_media_tool("ffmpeg")


def _run(args, cancel_event=None, timeout=600):
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", creationflags=flags)
    began = time.monotonic()
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.kill(); proc.wait()
                raise InterruptedError("Extraction cancelled.")
            if time.monotonic() - began > timeout:
                proc.kill(); proc.wait()
                raise TimeoutError("Media extraction timed out.")
            time.sleep(0.15)
        stdout = proc.stdout.read() if proc.stdout else ""
        stderr = proc.stderr.read() if proc.stderr else ""
        if proc.returncode:
            stderr = re.sub(r"https?://[^\s]+", "[URL]", stderr)
            raise RuntimeError(stderr[-1800:].strip() or f"Process exited with code {proc.returncode}.")
        return stdout
    finally:
        if proc.poll() is None:
            proc.kill(); proc.wait()


def find_ffprobe(configured_ffmpeg=None, configured_ffprobe=None):
    if configured_ffprobe and Path(configured_ffprobe).expanduser().is_file():
        return str(Path(configured_ffprobe).expanduser().resolve())
    if configured_ffmpeg:
        sibling = Path(configured_ffmpeg).expanduser().with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if sibling.is_file():
            return str(sibling.resolve())
    return find_media_tool("ffprobe")


def probe_video(source, ffprobe_path=None, cancel_event=None):
    ffprobe = find_ffprobe(configured_ffprobe=ffprobe_path)
    if not ffprobe:
        raise FileNotFoundError("FFprobe was not found.")
    data = json.loads(_run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(source)], cancel_event, 90))
    video = next((x for x in data.get("streams", []) if x.get("codec_type") == "video"), None)
    if not video:
        raise ValueError("Source contains no video stream.")
    duration = float(video.get("duration") or data["format"]["duration"])
    return {"duration_ms": round(duration * 1000), "width": video.get("width"),
            "height": video.get("height"), "video_codec": video.get("codec_name"),
            "audio_codec": next((x.get("codec_name") for x in data.get("streams", []) if x.get("codec_type") == "audio"), None)}


def sha256_file(path, cancel_event=None):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        while chunk := source.read(1024 * 1024):
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Hashing cancelled.")
            digest.update(chunk)
    return digest.hexdigest()


def safe_project_name(value):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(value or ""))
    name = re.sub(r"\s+", " ", name).strip(" ._")
    return name[:100].rstrip(" .") or "Supporting Clips"


def clip_filename(scene_index, clip_index):
    if type(scene_index) is not int or scene_index < 1 or type(clip_index) is not int or clip_index < 1:
        raise ValueError("Scene and clip numbers must be positive integers.")
    return f"S{scene_index}C{clip_index}.mp4"


def _next_clip_index(folder, scene_index):
    pattern = re.compile(rf"^S{scene_index}C(\d+)(?:\.partial)?\.mp4$", re.I)
    return max((int(m.group(1)) for p in folder.iterdir() if (m := pattern.fullmatch(p.name))), default=0) + 1


def _publish(temp, target):
    try:
        os.link(temp, target)
        temp.unlink()
        return target
    except FileExistsError:
        raise
    except OSError:
        with target.open("xb") as out, temp.open("rb") as src:
            shutil.copyfileobj(src, out)
        temp.unlink()
        return target


def _local_args(ffmpeg, source, temp, start, end, mode, encoder, include_audio):
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if mode == "fast":
        args += ["-ss", f"{start/1000:.3f}", "-i", str(source)]
    else:
        args += ["-i", str(source), "-ss", f"{start/1000:.3f}"]
    args += ["-t", f"{(end-start)/1000:.3f}", "-map", "0:v:0"]
    args += ["-map", "0:a:0?"] if include_audio else ["-an"]
    if mode == "fast":
        args += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
    else:
        if encoder == "h264_nvenc":
            args += ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "19", "-b:v", "0"]
        else:
            args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
        if include_audio:
            args += ["-c:a", "aac", "-b:a", "192k"]
        args += ["-pix_fmt", "yuv420p"]
    return args + ["-movflags", "+faststart", "-f", "mp4", str(temp)]


def _youtube_cut(url, temp, start, end, max_height, cancel_event, ffmpeg_path=None):
    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("YouTube extraction requires yt-dlp. Install Supporting Clips requirements.") from exc
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Extraction cancelled.")
    options = {"quiet": True, "no_warnings": True, "noplaylist": True,
               "format": f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/b[height<={max_height}][ext=mp4]/best",
               "download_ranges": yt_dlp.utils.download_range_func(None, [(start, end)]),
               "force_keyframes_at_cuts": True, "merge_output_format": "mp4",
               "outtmpl": str(temp), "overwrites": False,
               "ffmpeg_location": str(Path(ffmpeg_path).resolve().parent) if ffmpeg_path else None}
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Extraction cancelled.")


def extract_supporting_clips(source, scan, output_dir, *, source_type="local", project_name=None,
                             scene_index=1, authorized_youtube=False, ffmpeg_path=None,
                             ffprobe_path=None, parallel=2, retries=1, cut_mode="accurate",
                             include_audio=True, max_height=1080, encoder_preference="auto",
                             cancel_event=None, progress=None):
    """Extract reviewed GPU/manual ranges from a local or authorized YouTube source."""
    emit = progress or (lambda event: None)
    if source_type not in ("local", "youtube") or cut_mode not in ("fast", "accurate", "smart"):
        raise ValueError("Invalid source type or cut mode.")
    if encoder_preference not in ("auto", "cpu") or max_height not in (480, 720, 1080, 1440, 2160):
        raise ValueError("Invalid encoder preference or resolution cap.")
    if type(parallel) is not int or not 1 <= parallel <= 6 or type(retries) is not int or not 0 <= retries <= 3:
        raise ValueError("Parallel must be 1–6 and retries 0–3.")
    if type(scene_index) is not int or scene_index < 1:
        raise ValueError("scene_index must be positive.")
    if source_type == "youtube":
        if not authorized_youtube:
            raise PermissionError("Confirm that you own or have permission to extract this YouTube video.")
        source = youtube_video_url(source)
    else:
        candidate = Path(source).expanduser()
        if candidate.is_symlink():
            raise ValueError("Select a regular, non-symlink source video.")
        source = candidate.resolve(strict=True)
        if not source.is_file() or source.suffix.lower() not in VIDEO_EXTENSIONS:
            raise ValueError("Select a supported local video file.")
    data = load_scan_result(scan) if isinstance(scan, (str, Path)) else scan
    if not isinstance(data, dict) or data.get("state") != "review":
        raise ValueError("Expected reviewed scan data.")
    duration, digest, ranges = data.get("duration_ms"), data.get("source_sha256"), data.get("ranges")
    if type(duration) is not int or not 0 < duration <= MAX_DURATION_MS:
        raise ValueError("Invalid scan duration.")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Invalid scan source SHA256.")
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= MAX_RANGES:
        raise ValueError("Expected 1–1000 ranges.")
    for i, item in enumerate(ranges, 1):
        if not isinstance(item, dict) or type(item.get("start_ms")) is not int or type(item.get("end_ms")) is not int or not 0 <= item["start_ms"] < item["end_ms"] <= duration:
            raise ValueError(f"Invalid range #{i}.")

    ffmpeg = find_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        raise FileNotFoundError("FFmpeg was not found.")
    out = Path(output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    project = safe_project_name(project_name or (Path(source).stem if source_type == "local" else urlparse(source).path.rsplit("/", 1)[-1]))
    folder = out if out.name.casefold() == project.casefold() else out / project
    folder.mkdir(parents=True, exist_ok=True)
    first = _next_clip_index(folder, scene_index)
    report = {"source": str(source), "source_type": source_type, "project": project,
              "scene_index": scene_index, "requested_ranges": len(ranges), "cut_mode": cut_mode,
              "clips": [], "status": "running", "source_hash_verified": False, "warnings": []}
    encoder = "libx264"
    if source_type == "local":
        info = probe_video(source, ffprobe_path, cancel_event)
        actual = sha256_file(source, cancel_event)
        if actual != digest:
            raise ValueError("Local source SHA256 does not match GPU scan JSON.")
        report.update(source_hash_verified=True, actual_source_sha256=actual, source_info=info)
        if abs(info["duration_ms"] - duration) > 2000:
            report["warnings"].append("Source duration differs from scan JSON; timestamp alignment may differ.")
        if cut_mode != "fast" and encoder_preference == "auto":
            try:
                _run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=128x128:r=25:d=0.12",
                      "-frames:v", "2", "-c:v", "h264_nvenc", "-f", "null", "-"], cancel_event, 20)
                encoder = "h264_nvenc"
            except Exception:
                encoder = "libx264"
    else:
        report["source_hash_note"] = "Remote source full-file hash is not downloaded or verified."
        report["source_info"] = {"duration_ms": duration}

    emit({"stage": "preparing", "done": 0, "total": len(ranges)})
    def cut(pair):
        i, item = pair
        start, end = item["start_ms"], item["end_ms"]
        number = first + i - 1
        name = clip_filename(scene_index, number)
        target = folder / name
        temp = folder / f".{Path(name).stem}.{uuid.uuid4().hex}.partial.mp4"
        result = {"name": name, "clip_index": number, "scene_index": scene_index,
                  "start_ms": start, "end_ms": end, "duration_ms": end-start,
                  "origin": item.get("origin", "gpu"), "status": "failed"}
        if target.exists():
            result["error"] = "Output already exists; refusing to overwrite."
            return result
        for attempt in range(1, retries + 2):
            if cancel_event is not None and cancel_event.is_set():
                result.update(status="cancelled", error="Cancelled")
                break
            try:
                emit({"stage": "extracting", "clip": name, "done": i-1, "total": len(ranges)})
                if source_type == "youtube":
                    _youtube_cut(source, temp, start, end, max_height, cancel_event, ffmpeg)
                else:
                    mode = "fast" if cut_mode == "fast" else "accurate"
                    try:
                        _run(_local_args(ffmpeg, source, temp, start, end, mode, encoder, include_audio), cancel_event)
                    except Exception:
                        if encoder != "h264_nvenc":
                            raise
                        temp.unlink(missing_ok=True)
                        _run(_local_args(ffmpeg, source, temp, start, end, mode, "libx264", include_audio), cancel_event)
                        result["encoder_fallback"] = "libx264"
                if not temp.is_file() or temp.stat().st_size == 0:
                    raise RuntimeError("Extractor produced no output clip.")
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Extraction cancelled.")
                try:
                    _publish(temp, target)
                except FileExistsError:
                    raise RuntimeError("Output appeared during extraction; refusing to overwrite.")
                result.update(status="completed", output=str(target), size_bytes=target.stat().st_size,
                              encoder=result.get("encoder_fallback", "copy" if cut_mode == "fast" else encoder))
                break
            except InterruptedError as exc:
                result.update(status="cancelled", error=str(exc))
                break
            except Exception as exc:
                temp.unlink(missing_ok=True)
                result["error"] = str(exc)
                if attempt <= retries:
                    time.sleep(0.25 * attempt)
        temp.unlink(missing_ok=True)
        return result

    with cf.ThreadPoolExecutor(max_workers=parallel) as pool:
        futures = [pool.submit(cut, item) for item in enumerate(ranges, 1)]
        for future in cf.as_completed(futures):
            item = future.result()
            report["clips"].append(item)
            emit({"stage": "extracting", "done": len(report["clips"]), "total": len(ranges),
                  "completed": sum(x["status"] == "completed" for x in report["clips"]),
                  "failed": sum(x["status"] == "failed" for x in report["clips"]),
                  "clip": item["name"], "clip_status": item["status"]})
    report["clips"].sort(key=lambda x: x["clip_index"])
    report["completed"] = sum(x["status"] == "completed" for x in report["clips"])
    report["failed"] = sum(x["status"] == "failed" for x in report["clips"])
    report["cancelled"] = sum(x["status"] == "cancelled" for x in report["clips"])
    report["status"] = ("cancelled" if report["cancelled"] else "completed" if report["completed"] == len(ranges)
                        else "partial" if report["completed"] else "failed")
    report_path = folder / f"supporting_clips_S{scene_index}_{int(time.time())}.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    report["report_path"] = str(report_path)
    emit({"stage": "complete", "status": report["status"], "report_path": str(report_path)})
    return report


def load_batch_json(path):
    file = Path(path)
    if file.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Batch JSON exceeds 2 MiB.")
    data = json.loads(file.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("version", 1) != 1:
        raise ValueError("Expected batch JSON version 1.")
    videos = data.get("videos")
    if not isinstance(videos, list) or not 1 <= len(videos) <= 100:
        raise ValueError("Expected 1–100 videos.")
    jobs, total = [], 0
    for number, video in enumerate(videos, 1):
        if not isinstance(video, dict):
            raise ValueError(f"Video #{number} must be an object.")
        url = youtube_video_url(video.get("url"))
        segments = video.get("segments")
        if not isinstance(segments, list) or not 1 <= len(segments) <= MAX_RANGES:
            raise ValueError(f"Video #{number} requires 1–1000 segments.")
        ranges = []
        for index, segment in enumerate(segments, 1):
            if not isinstance(segment, dict):
                raise ValueError(f"Video #{number}, segment #{index} is invalid.")
            start, end = parse_timestamp(segment.get("start")), parse_timestamp(segment.get("end"))
            if not 0 <= start < end <= MAX_DURATION_MS:
                raise ValueError(f"Video #{number}, segment #{index} has invalid timestamps.")
            ranges.append({"start_ms": start, "end_ms": end, "origin": "batch"})
        total += len(ranges)
        if total > 10000:
            raise ValueError("Batch exceeds 10,000 clips.")
        jobs.append({"source": url, "scene_index": number,
                     "scan": {"state": "review", "duration_ms": max(x["end_ms"] for x in ranges),
                              "source_sha256": "0" * 64, "ranges": ranges}})
    return jobs


class ExtractionJob:
    """Thread-safe cancellable job wrapper for HyperFame's background worker queue."""
    def __init__(self, job_id, **options):
        import threading
        self.id, self.options = str(job_id), dict(options)
        self.cancel_event = threading.Event()
        self.state, self.result, self.error = "queued", None, None
        self.lock = threading.Lock()

    def cancel(self):
        self.cancel_event.set()
        with self.lock:
            if self.state in ("queued", "running"):
                self.state = "cancelling"

    def run(self, progress=None):
        with self.lock:
            if self.cancel_event.is_set():
                self.state = "cancelled"
                return None
            if self.state != "queued":
                raise RuntimeError(f"Job cannot run from state {self.state}.")
            self.state = "running"
        try:
            result = extract_supporting_clips(cancel_event=self.cancel_event, progress=progress, **self.options)
            with self.lock:
                self.result, self.state = result, result["status"]
            return result
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
                self.state = "cancelled" if self.cancel_event.is_set() else "failed"
            raise
