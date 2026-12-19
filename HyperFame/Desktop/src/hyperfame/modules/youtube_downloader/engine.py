"""YouTube downloader backend for HyperFame, powered by yt-dlp.

Only public, non-DRM media that the user owns or is authorized to download is
supported. No browser-cookie import, credential harvesting, DRM removal, or
access-control bypass is implemented.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlparse

YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtu.be", "www.youtu.be",
}
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
QUALITY_HEIGHTS = {"best": None, "2160p": 2160, "1440p": 1440, "1080p": 1080,
                   "720p": 720, "480p": 480, "360p": 360}
CONTAINERS = {"mp4", "mkv", "webm"}
AUDIO_FORMATS = {"mp3", "m4a", "wav", "flac", "opus"}
AUDIO_QUALITIES = {"best", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9"}


class DownloadCancelled(InterruptedError):
    """Raised when a user cancels a yt-dlp job."""


@dataclass
class DownloadOptions:
    output_dir: str
    mode: str = "video"                 # video (full) | video_only | audio
    quality: str = "best"               # best | 2160p ... 360p
    container: str = "mp4"              # mp4 | mkv | webm
    audio_format: str = "mp3"           # mp3 | m4a | wav | flac | opus
    audio_quality: str = "0"             # yt-dlp FFmpegExtractAudio quality
    format_selector: str = ""           # optional yt-dlp format expression
    playlist: bool = False
    subtitles: bool = False
    auto_subtitles: bool = False
    embed_subtitles: bool = False
    subtitle_languages: tuple[str, ...] = ("en",)
    embed_thumbnail: bool = False
    write_thumbnail: bool = False
    embed_metadata: bool = True
    embed_chapters: bool = True
    write_info_json: bool = False
    restrict_filenames: bool = False
    filename_template: str = "%(title).180B [%(id)s].%(ext)s"
    rate_limit: str = ""               # e.g. 5M
    retries: int = 10
    fragment_retries: int = 10
    file_access_retries: int = 3
    concurrent_fragments: int = 4
    socket_timeout: int = 30
    http_chunk_size_mb: int = 0         # 0 = yt-dlp default
    playlist_start: int = 1
    playlist_end: int = 0               # 0 = no upper bound
    date_after: str = ""               # YYYYMMDD
    date_before: str = ""              # YYYYMMDD
    download_archive: str = ""
    ffmpeg_location: str = ""
    overwrite: bool = False
    continue_partial: bool = True
    keep_video: bool = False
    no_warnings: bool = False
    verbose: bool = False


def normalize_youtube_url(url: str, allow_playlist: bool = False) -> str:
    if not isinstance(url, str) or len(url.strip()) > 4096:
        raise ValueError("Enter a valid YouTube URL.")
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password or host not in YOUTUBE_HOSTS:
        raise ValueError("Only standard YouTube video URLs are supported.")
    if host in ("youtu.be", "www.youtu.be"):
        video_id = parsed.path.strip("/").split("/")[0]
    elif parsed.path == "/watch":
        video_id = parse_qs(parsed.query).get("v", [""])[0]
    elif re.fullmatch(r"/(shorts|live|embed)/[^/]+/?", parsed.path):
        video_id = parsed.path.rstrip("/").rsplit("/", 1)[-1]
    else:
        video_id = ""
    if not VIDEO_ID.fullmatch(video_id):
        if allow_playlist and parsed.path in ("/playlist", "/watch"):
            playlist_id = parse_qs(parsed.query).get("list", [""])[0]
            if re.fullmatch(r"[A-Za-z0-9_-]{10,100}", playlist_id):
                return f"https://www.youtube.com/playlist?list={playlist_id}"
        raise ValueError("URL must identify one YouTube video. Enable playlist mode for a playlist URL.")
    return f"https://www.youtube.com/watch?v={video_id}"


def _validate_date(value, field_name):
    if not value:
        return ""
    if not re.fullmatch(r"\d{8}", value):
        raise ValueError(f"{field_name} must use YYYYMMDD.")
    time.strptime(value, "%Y%m%d")
    return value


def parse_rate_limit(value: str) -> int | None:
    """Parse yt-dlp-style byte rates such as 750K, 5M or 1G."""
    raw = str(value or "").strip().upper()
    if not raw:
        return None
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([KMG]?)", raw)
    if not match:
        raise ValueError("Rate limit must be a number optionally followed by K, M or G.")
    multiplier = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}[match.group(2)]
    rate = int(float(match.group(1)) * multiplier)
    if rate <= 0:
        raise ValueError("Rate limit must be greater than zero.")
    return rate


def validate_options(options: DownloadOptions) -> DownloadOptions:
    if not isinstance(options, DownloadOptions):
        raise TypeError("options must be a DownloadOptions instance.")
    if options.mode not in ("video", "video_only", "audio"):
        raise ValueError("mode must be video, video_only or audio.")
    if options.quality not in QUALITY_HEIGHTS:
        raise ValueError("Unsupported video quality.")
    if options.container not in CONTAINERS or options.audio_format not in AUDIO_FORMATS:
        raise ValueError("Unsupported output container or audio format.")
    if str(options.audio_quality) not in AUDIO_QUALITIES:
        raise ValueError("Audio quality must be best or a value from 0 to 9.")
    if options.format_selector and (len(options.format_selector) > 300 or "\x00" in options.format_selector):
        raise ValueError("Custom format selector is too long or invalid.")
    for name, value, low, high in (
        ("retries", options.retries, 0, 50),
        ("fragment_retries", options.fragment_retries, 0, 50),
        ("file_access_retries", options.file_access_retries, 0, 20),
        ("concurrent_fragments", options.concurrent_fragments, 1, 16),
        ("socket_timeout", options.socket_timeout, 5, 300),
        ("http_chunk_size_mb", options.http_chunk_size_mb, 0, 64),
        ("playlist_start", options.playlist_start, 1, 100000),
        ("playlist_end", options.playlist_end, 0, 100000),
    ):
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{name} must be between {low} and {high}.")
    if options.playlist_end and options.playlist_end < options.playlist_start:
        raise ValueError("playlist_end must be greater than or equal to playlist_start.")
    if options.embed_subtitles and not (options.subtitles or options.auto_subtitles):
        raise ValueError("Enable subtitles before embedding them.")
    if options.auto_subtitles and not options.subtitles:
        raise ValueError("Enable subtitle writing before enabling automatic subtitles.")
    langs = tuple(str(x).strip() for x in options.subtitle_languages if str(x).strip())
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", x) for x in langs):
        raise ValueError("Subtitle languages must be language codes, e.g. en or en-US.")
    options.subtitle_languages = langs or ("en",)
    options.date_after = _validate_date(options.date_after, "date_after")
    options.date_before = _validate_date(options.date_before, "date_before")
    if options.date_after and options.date_before and options.date_after > options.date_before:
        raise ValueError("date_after cannot be later than date_before.")
    if not str(options.filename_template).strip() or len(options.filename_template) > 300:
        raise ValueError("Filename template must contain 1–300 characters.")
    if "\x00" in options.filename_template or "/" in options.filename_template or "\\" in options.filename_template:
        raise ValueError("Filename template must be a filename, not a path.")
    parse_rate_limit(options.rate_limit)
    if not str(options.output_dir).strip():
        raise ValueError("Choose an output folder.")
    return options


def build_ydl_options(options: DownloadOptions, *, progress_hook=None, cancel_event=None) -> dict:
    """Build yt-dlp options from validated UI settings."""
    validate_options(options)
    output = Path(options.output_dir).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    template = options.filename_template
    if options.mode == "audio":
        format_selector = "bestaudio/best"
    elif options.mode == "video_only":
        height = QUALITY_HEIGHTS[options.quality]
        cap = "" if height is None else f"[height<={height}]"
        # Strictly select a video-only stream; never silently include audio.
        preferred = f"[ext={options.container}]" if options.container in ("mp4", "webm") else ""
        format_selector = f"bestvideo{cap}{preferred}/bestvideo{cap}" if preferred else f"bestvideo{cap}"
        # Keep silent assets separate from existing full video downloads.
        template = template.replace(".%(ext)s", " [video-only].%(ext)s") if ".%(ext)s" in template else template + " [video-only].%(ext)s"
    elif options.format_selector.strip():
        format_selector = options.format_selector.strip()
    else:
        height = QUALITY_HEIGHTS[options.quality]
        if height is None:
            format_selector = "bestvideo*+bestaudio/best"
        else:
            format_selector = (
                f"bestvideo*[height<={height}]+bestaudio/"
                f"best[height<={height}]"
            )
    result = {
        "format": format_selector,
        "outtmpl": str(output / template),
        "noplaylist": not options.playlist,
        "ignoreerrors": False,
        "continuedl": bool(options.continue_partial),
        "overwrites": bool(options.overwrite),
        "nooverwrites": not bool(options.overwrite),
        "retries": options.retries,
        "fragment_retries": options.fragment_retries,
        "file_access_retries": options.file_access_retries,
        "concurrent_fragment_downloads": options.concurrent_fragments,
        "socket_timeout": options.socket_timeout,
        "restrictfilenames": bool(options.restrict_filenames),
        "windowsfilenames": True,
        "writethumbnail": bool(options.write_thumbnail or options.embed_thumbnail),
        "embedthumbnail": bool(options.embed_thumbnail),
        "addmetadata": bool(options.embed_metadata),
        "embed_chapters": bool(options.embed_chapters),
        "writeinfojson": bool(options.write_info_json),
        "writesubtitles": bool(options.subtitles),
        "writeautomaticsub": bool(options.auto_subtitles),
        "subtitleslangs": list(options.subtitle_languages),
        "embedsubtitles": bool(options.embed_subtitles),
        "playliststart": options.playlist_start,
        "playlistend": options.playlist_end if options.playlist_end else None,
        "dateafter": options.date_after or None,
        "datebefore": options.date_before or None,
        "download_archive": options.download_archive or None,
        "ffmpeg_location": options.ffmpeg_location or None,
        "ratelimit": parse_rate_limit(options.rate_limit),
        "quiet": not options.verbose,
        "no_warnings": bool(options.no_warnings),
        "noprogress": False,
        "progress_hooks": [progress_hook] if progress_hook else [],
        "postprocessor_hooks": [],
    }
    if options.http_chunk_size_mb:
        result["http_chunk_size"] = options.http_chunk_size_mb * 1024 * 1024
    if options.mode == "audio":
        result["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": options.audio_format,
            "preferredquality": str(options.audio_quality),
        }]
        if options.keep_video:
            result["keepvideo"] = True
    elif options.mode == "video_only":
        # Convert when the selected stream is in a different container.
        result["postprocessors"] = [{"key": "FFmpegVideoConvertor", "preferedformat": options.container}]
    else:
        result["merge_output_format"] = options.container
        if options.container == "mp4":
            result["postprocessors"] = [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}]
        elif options.container == "mkv":
            result["merge_output_format"] = "mkv"
    return result


@dataclass
class YouTubeDownloadJob:
    url: str
    options: DownloadOptions
    job_id: str = field(default_factory=lambda: str(int(time.time() * 1000)))
    state: str = "queued"
    result: dict | None = None
    error: str | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def cancel(self):
        self.cancel_event.set()
        with self._lock:
            if self.state in ("queued", "running"):
                self.state = "cancelling"

    def _progress(self, event):
        if self.cancel_event.is_set():
            raise DownloadCancelled("Download cancelled by user.")
        if event.get("status") in ("downloading", "finished"):
            event = dict(event)
            event.pop("info_dict", None)
            if "filename" in event:
                event["filename"] = Path(event["filename"]).name
            return event
        return event

    def metadata(self):
        """Fetch title, formats, duration and playlist metadata without downloading."""
        url = normalize_youtube_url(self.url, allow_playlist=self.options.playlist)
        try:
            import yt_dlp
        except ImportError as exc:
            raise RuntimeError("yt-dlp is not installed. Update HyperFame Desktop requirements.") from exc
        opts = build_ydl_options(self.options, progress_hook=self._progress, cancel_event=self.cancel_event)
        opts.update({"skip_download": True, "extract_flat": "in_playlist" if self.options.playlist else False,
                     "noplaylist": not self.options.playlist, "quiet": True})
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        return _public_metadata(info)

    def run(self, progress=None):
        with self._lock:
            if self.cancel_event.is_set():
                self.state = "cancelled"
                return None
            if self.state != "queued":
                raise RuntimeError(f"Job cannot run from state {self.state}.")
            self.state = "running"
        try:
            url = normalize_youtube_url(self.url, allow_playlist=self.options.playlist)
            try:
                import yt_dlp
            except ImportError as exc:
                raise RuntimeError("yt-dlp is not installed. Update HyperFame Desktop requirements.") from exc

            def hook(event):
                clean = self._progress(event)
                if progress:
                    progress(clean)

            opts = build_ydl_options(self.options, progress_hook=hook, cancel_event=self.cancel_event)
            opts["postprocessor_hooks"] = [hook]
            with yt_dlp.YoutubeDL(opts) as ydl:
                code = ydl.download([url])
            if self.cancel_event.is_set():
                raise DownloadCancelled("Download cancelled by user.")
            if code:
                raise RuntimeError(f"yt-dlp returned exit code {code}.")
            self.result = {"status": "completed", "url": url, "output_dir": str(Path(self.options.output_dir).expanduser().resolve())}
            with self._lock:
                self.state = "completed"
            return self.result
        except Exception as exc:
            self.error = str(exc)
            with self._lock:
                self.state = "cancelled" if self.cancel_event.is_set() or isinstance(exc, DownloadCancelled) else "failed"
            if self.state == "cancelled":
                return {"status": "cancelled"}
            raise


def _public_metadata(info):
    if not isinstance(info, dict):
        return {"title": "", "entries": []}
    entries = info.get("entries")
    if entries is not None:
        return {
            "title": info.get("title") or "YouTube playlist",
            "id": info.get("id"),
            "type": "playlist",
            "entry_count": info.get("playlist_count") or len(entries),
            "entries": [
                {"id": item.get("id"), "title": item.get("title"),
                 "duration": item.get("duration"), "url": item.get("url")}
                for item in entries if isinstance(item, dict)
            ],
        }
    formats = []
    for item in info.get("formats", []):
        if not isinstance(item, dict) or item.get("has_drm"):
            continue
        formats.append({
            "format_id": item.get("format_id"), "ext": item.get("ext"),
            "resolution": item.get("resolution"), "height": item.get("height"),
            "fps": item.get("fps"), "filesize": item.get("filesize") or item.get("filesize_approx"),
            "vcodec": item.get("vcodec"), "acodec": item.get("acodec"),
            "format_note": item.get("format_note"),
        })
    return {
        "title": info.get("title"), "id": info.get("id"),
        "uploader": info.get("uploader"), "channel": info.get("channel"),
        "duration": info.get("duration"), "webpage_url": info.get("webpage_url"),
        "thumbnail": info.get("thumbnail"), "description": info.get("description"),
        "upload_date": info.get("upload_date"), "view_count": info.get("view_count"),
        "categories": info.get("categories") or [], "tags": info.get("tags") or [],
        "type": "video", "formats": formats,
    }


def download_youtube(url, options: DownloadOptions, *, progress=None):
    """Convenience synchronous API; returns a job object with final status."""
    job = YouTubeDownloadJob(url=url, options=options)
    job.run(progress=progress)
    return job
