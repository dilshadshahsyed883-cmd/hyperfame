from __future__ import annotations

import concurrent.futures
import asyncio
import json
import os
import random
import re
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from ..engines.ratio_studio import process_project_images
from ..engines.project_scanner import scan_project_images
from ..engines.tts_engine import list_voices, synthesize_with_retry, duration_ms
from ..engines.groq_transcriber import transcribe_audio_file, validate_timestamps, DEFAULT_GROQ_MODEL
from .secure_settings import load_groq_key


def run_project_scanner_stage(project_folder, output_folder=None, progress=None, cancel_event=None):
    """Scan a project and copy images into sequentially renamed Scanned_Images."""
    return scan_project_images(project_folder, output_folder, progress=progress, cancel_event=cancel_event)


def run_ratio_stage(project_folder, output_folder=None, progress=None, cancel_event=None):
    """Process the scanner's renamed images into a separate Ratio Studio output tree."""
    project = Path(project_folder).expanduser().resolve()
    if not project.is_dir():
        raise NotADirectoryError(f"Project folder not found: {project}")
    source = project / "Scanned_Images"
    destination = Path(output_folder).expanduser().resolve() if output_folder else project / "Ratio_Studio_Images"
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Ratio Studio cancelled before processing.")
    report = process_project_images(source, destination, progress=progress)
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Ratio Studio cancelled after processing.")
    return report


def _safe_label(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value or ""))
    return re.sub(r"\s+", " ", value).strip(" ._")[:70]


def _youtube_id(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        raise ValueError("Use a valid http(s) YouTube video URL.")
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif re.fullmatch(r"/(shorts|live|embed)/[^/]+/?", parsed.path):
            video_id = parsed.path.rstrip("/").rsplit("/", 1)[-1]
        else:
            video_id = ""
    elif host in ("youtu.be", "www.youtu.be"):
        video_id = parsed.path.strip("/").split("/")[0]
    else:
        video_id = ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Each source must be a YouTube video URL, not a playlist or channel.")
    return video_id


def _parse_media_links(raw_links):
    """Parse URL or 'URL | keyword' rows using the General Media JSON app contract."""
    if isinstance(raw_links, str):
        lines = raw_links.splitlines()
    else:
        lines = list(raw_links or [])
    rows, seen = [], set()
    for line_number, line in enumerate(lines, 1):
        if not str(line).strip():
            continue
        parts = str(line).split("|", 1)
        url = parts[0].strip()
        video_id = _youtube_id(url)
        if video_id in seen:
            raise ValueError(f"Line {line_number}: duplicate YouTube video.")
        seen.add(video_id)
        keyword = _safe_label(parts[1].strip()) if len(parts) > 1 else ""
        rows.append(("https://www.youtube.com/watch?v=" + video_id, keyword))
    if not rows:
        raise ValueError("Add at least one YouTube source link to the project.")
    if len(rows) > 100:
        raise ValueError("The Media JSON / Clip Extractor batch supports up to 100 videos.")
    return rows


def _format_seconds(seconds: int) -> str:
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"


def _next_json_path(project: Path) -> Path:
    first = project / "media_batch.json"
    if not first.exists():
        return first
    index = 2
    while True:
        candidate = project / f"media_batch_{index:03d}.json"
        if not candidate.exists():
            return candidate
        index += 1


def _estimate_script_scene_count(script):
    """Estimate visual scene count from script length without a costly AI pass."""
    text = str(script or "").strip()
    if not text:
        return 1
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    words = len(re.findall(r"\b[\w'-]+\b", text))
    # Paragraph breaks are strong scene hints; word volume prevents one huge
    # paragraph from being treated as a single visual beat.
    return max(1, min(1000, max(len(paragraphs), (words + 34) // 35)))


def run_media_json_stage(
    project_folder,
    youtube_links,
    total_clips=None,
    min_seconds=2,
    max_seconds=6,
    progress=None,
    cancel_event=None,
    script="",
    selection_percentage=60,
):
    """Generate script-scaled clip opportunities, then apply the chosen percentage.

    This stage estimates visual opportunities from script length; timestamps are
    still sampled across the supplied source videos (not AI semantic moments).
    """
    project = Path(project_folder).expanduser().resolve()
    if not project.is_dir():
        raise NotADirectoryError(f"Project folder not found: {project}")
    rows = _parse_media_links(youtube_links)
    if type(min_seconds) is not int or type(max_seconds) is not int or not 2 <= min_seconds <= max_seconds <= 6:
        raise ValueError("Use a 2–6 second clip duration range.")
    if type(selection_percentage) is not int or not 10 <= selection_percentage <= 100:
        raise ValueError("Clip selection percentage must be between 10 and 100.")
    scene_count = _estimate_script_scene_count(script)
    estimated_opportunities = min(10000, max(len(rows), scene_count * 3))
    if total_clips is None:
        total_clips = max(len(rows), min(10000, (estimated_opportunities * selection_percentage + 99) // 100))
    if type(total_clips) is not int or not len(rows) <= total_clips <= 10000:
        raise ValueError("Automatic clip target must be between the number of sources and 10,000.")
    caps = []
    verified = []
    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("yt-dlp is missing. Install the app requirements before running Media JSON.") from exc

    ydl_options = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True,
                   "socket_timeout": 30, "retries": 2}
    with yt_dlp.YoutubeDL(ydl_options) as ydl:
        for index, (url, keyword) in enumerate(rows, 1):
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Media JSON generation cancelled.")
            if progress:
                progress({"stage": "Media JSON metadata", "done": index - 1, "total": len(rows), "url": url})
            info = ydl.extract_info(url, download=False)
            duration = int(info.get("duration") or 0)
            if duration < min_seconds or info.get("is_live"):
                raise ValueError(f"Source {index} has no usable finite duration: {url}")
            title = _safe_label(info.get("title") or f"Video_{index}") or f"Video_{index}"
            verified.append((url, keyword or title, duration))
            caps.append(duration // min_seconds)
            if progress:
                progress({"stage": "Media JSON metadata", "done": index, "total": len(rows), "title": title})

    if total_clips < len(verified) or min(caps) < 1 or sum(caps) < total_clips:
        raise ValueError("Insufficient source duration for the requested total clip count.")
    counts = [1] * len(verified)
    for _ in range(total_clips - len(verified)):
        eligible = [i for i in range(len(verified)) if counts[i] < caps[i]]
        if not eligible:
            raise ValueError("Insufficient source duration for the requested total clip count.")
        selected = min(eligible, key=lambda i: (counts[i], i))
        counts[selected] += 1

    rng = random.Random()
    counters = {}
    videos = []
    for (url, keyword, duration), count in zip(verified, counts):
        segments = []
        for segment_index in range(count):
            bucket_start = duration * segment_index // count
            bucket_end = duration * (segment_index + 1) // count
            clip_duration = rng.randint(min_seconds, min(max_seconds, bucket_end - bucket_start))
            start = rng.randint(bucket_start, bucket_end - clip_duration)
            counters[keyword] = counters.get(keyword, 0) + 1
            segments.append({
                "name": f"{keyword} {counters[keyword]}",
                "start": _format_seconds(start),
                "end": _format_seconds(start + clip_duration),
            })
        videos.append({"url": url, "segments": segments})

    payload = {"version": 1, "videos": videos}
    output = _next_json_path(project)
    output.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if progress:
        progress({"stage": "Media JSON ready", "done": total_clips, "total": total_clips,
                  "estimated_scenes": scene_count, "estimated_opportunities": estimated_opportunities,
                  "selection_percentage": selection_percentage, "clips_selected": total_clips,
                  "output": str(output)})
    return {"json_path": str(output), "videos": len(videos), "clips": total_clips,
            "estimated_scenes": scene_count, "estimated_opportunities": estimated_opportunities,
            "selection_percentage": selection_percentage, "distribution": counts}



def run_voice_generation_stage(
    project_folder,
    script,
    voice,
    progress=None,
    cancel_event=None,
):
    """Generate the complete project narration with the selected Edge TTS voice."""
    project = Path(project_folder).expanduser().resolve()
    if not project.is_dir():
        raise NotADirectoryError(f"Project folder not found: {project}")
    script = str(script or "").strip()
    voice = str(voice or "").strip()
    if not script:
        raise ValueError("The saved project script is empty.")
    if not voice or voice.lower().startswith("select"):
        raise ValueError("Choose an Edge TTS voice in the project setup before starting the pipeline.")
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Voice generation cancelled.")

    narration_dir = project / "Narration"
    narration_dir.mkdir(parents=True, exist_ok=True)
    output = narration_dir / "narration.mp3"
    boundaries = []

    async def generate():
        available = await list_voices()
        if not any(row.get("ShortName") == voice for row in available):
            raise ValueError(f"Selected Edge TTS voice is not currently available: {voice}")
        return await synthesize_with_retry(
            script, voice, 0, 0, 0, output,
            stopped=lambda: bool(cancel_event and cancel_event.is_set()),
            boundary_callback=lambda item: boundaries.append(item),
        )

    if progress:
        progress({"stage": "Voice Generation", "status": "started", "output": str(output), "voice": voice})
    result = asyncio.run(generate())
    if cancel_event is not None and cancel_event.is_set():
        output.unlink(missing_ok=True)
        raise InterruptedError("Voice generation cancelled after synthesis.")
    actual_duration = duration_ms(output)
    manifest = {
        "schema_version": 1,
        "engine": "Microsoft Edge TTS via edge-tts",
        "voice": voice,
        "audio_file": "Narration/narration.mp3",
        "duration_ms": actual_duration,
        "duration_seconds": round(actual_duration / 1000, 3),
        "file_size_bytes": result["bytes"],
        "word_boundary_count": len(boundaries),
        "word_boundaries": boundaries,
    }
    manifest_path = narration_dir / "narration_manifest.json"
    temporary = manifest_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(manifest_path)
    if progress:
        progress({"stage": "Voice Generation", "status": "completed", "done": 1, "total": 1,
                  "output": str(output), "duration_seconds": manifest["duration_seconds"]})
    return {"audio_path": str(output), "manifest_file": str(manifest_path), **manifest}


def run_groq_analysis_stage(
    project_folder,
    script=None,
    narration_audio=None,
    api_key=None,
    transcription_model=DEFAULT_GROQ_MODEL,
    language="en",
    progress=None,
    cancel_event=None,
):
    """Stage 05: transcribe generated narration only; never perform scene analysis."""
    project = Path(project_folder).expanduser().resolve()
    audio = Path(narration_audio).expanduser().resolve()
    if not audio.is_file():
        raise FileNotFoundError(f"Narration audio not found: {audio}")
    if audio.stat().st_size > 100 * 1024 * 1024:
        raise ValueError("Narration exceeds Groq's 100 MB transcription upload limit.")
    key = (api_key or load_groq_key()).strip()
    if not key:
        raise ValueError("Groq API key is not configured. Add it in Settings before running Groq Transcription.")
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Groq transcription cancelled.")

    analysis_dir = project / "Analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)
    if progress:
        progress({"stage": "Groq Transcription", "status": "transcribing", "audio": str(audio)})
    asr = transcribe_audio_file(audio, key, transcription_model, language)
    segments, words = validate_timestamps(asr, float(asr.get("duration") or 0) or None)
    duration = float(asr.get("duration") or (max((row["end"] for row in segments), default=0.0)))
    transcript = {
        "schema_version": 1,
        "audio_file": str(audio.relative_to(project)).replace("\\", "/") if audio.is_relative_to(project) else str(audio),
        "time_unit": "seconds",
        "timestamp_origin": "narration_audio_start",
        "duration": duration,
        "text": asr["text"],
        "model": asr["model"],
        "language": asr["language"],
        "segments": segments,
        "words": words,
    }
    transcript_json = analysis_dir / "transcript.json"
    transcript_txt = analysis_dir / "transcript.txt"
    for path, content in (
        (transcript_json, json.dumps(transcript, ensure_ascii=False, indent=2) + "\n"),
        (transcript_txt, asr["text"].strip() + "\n"),
    ):
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Groq transcription cancelled after transcription.")

    if progress:
        progress({"stage": "Groq Transcription", "status": "completed", "done": 1, "total": 1,
                  "segments": len(segments), "transcript": str(transcript_json)})
    return {"transcript_file": str(transcript_json), "transcript_text_file": str(transcript_txt),
            "transcript": transcript, "duration_seconds": duration}

def _ensure_nfl_runtime():
    """Make FFmpeg/FFprobe available using the supplied extractor's Windows bootstrap."""
    from engines.nfl_clip_extractor.engine import tool
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return
    # The copied extractor looks in this exact AppData location before PATH.
    expected = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "NFLClipExtractor" / "tools" / "ffmpeg"
    if (expected / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")).is_file() and (expected / ("ffprobe.exe" if os.name == "nt" else "ffprobe")).is_file():
        return
    if os.name != "nt":
        raise RuntimeError("FFmpeg and FFprobe are required. Install both and add them to PATH.")
    from services.nfl_runtime import prepare_ffmpeg
    prepare_ffmpeg()


def run_nfl_clip_stage(
    batch_json,
    output_folder,
    project_name="Media Clips",
    parallel=3,
    cut_mode="fast",
    include_audio=True,
    max_height=1080,
    encoder_preference="auto",
    retries=2,
    progress=None,
    log=None,
    cancel_event=None,
):
    """Run the supplied NFL Clip Extractor engine against a Media JSON batch."""
    from engines.nfl_clip_extractor.batch_json import load_batch
    from engines.nfl_clip_extractor.engine import Job, extract

    batch_path = Path(batch_json).expanduser().resolve()
    jobs = load_batch(batch_path)
    _ensure_nfl_runtime()
    output = Path(output_folder).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    cache_root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "AI Video Studio" / "media_cache"
    cache_root.mkdir(parents=True, exist_ok=True)
    results = []
    for item in jobs:
        if cancel_event is not None and cancel_event.is_set():
            break
        scan_file = output / f".scan_scene_{item['scene_index']}.json"
        scan_file.write_text(json.dumps(item["scan"], indent=2), encoding="utf-8")
        job = Job(
            log=log or (lambda message: None),
            progress=progress or (lambda event: None),
        )
        finished = threading.Event()
        watcher = None
        if cancel_event is not None:
            def watch_cancel(job=job, finished=finished):
                while not finished.wait(0.1):
                    if cancel_event.is_set():
                        job.stop()
                        return
            watcher = threading.Thread(target=watch_cancel, name="NFLClipCancelWatcher", daemon=True)
            watcher.start()
        try:
            report, folder = extract(
                job,
                item["source"],
                scan_file,
                output,
                mode="youtube",
                parallel=parallel,
                cache_dir=cache_root,
                retries=retries,
                cut_mode=cut_mode,
                include_audio=include_audio,
                max_height=max_height,
                encoder_preference=encoder_preference,
                project_name=project_name,
                scene_index=item["scene_index"],
            )
            results.append({"scene_index": item["scene_index"], "source": item["source"],
                            "output_folder": str(folder), "report": report})
            if report.get("status") in ("failed", "cancelled") and cancel_event is not None and cancel_event.is_set():
                break
        finally:
            finished.set()
            scan_file.unlink(missing_ok=True)
    failures = []
    for scene_result in results:
        report = scene_result.get("report") or {}
        for clip in report.get("clips", []):
            if clip.get("status") == "failed":
                reason = clip.get("error") or "; ".join(clip.get("attempt_errors") or []) or "Extractor reported failure without a reason."
                failures.append({"source": scene_result.get("source"), "clip": clip.get("name"), "reason": reason})
        for reason in report.get("relay_errors", []) or []:
            failures.append({"source": scene_result.get("source"), "reason": str(reason)})
    summary = {
        "batch_json": str(batch_path),
        "output_folder": str(output),
        "scene_count": len(results),
        "clips_requested": sum(x["report"].get("requested_ranges", 0) for x in results),
        "clips_completed": sum(x["report"].get("completed", 0) for x in results),
        "failures": failures,
        "scene_results": results,
    }
    return summary


@dataclass
class BackgroundPipelineHandle:
    future: concurrent.futures.Future
    cancel_event: threading.Event

    def cancel(self):
        self.cancel_event.set()
        self.future.cancel()


_MEDIA_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="AI-Video-Media")
# Independent production stages 01, 04 and 07 run concurrently.
_STAGE_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=3, thread_name_prefix="AI-Video-Stage")


def run_media_pipeline(
    project_folder,
    youtube_links,
    total_clips=None,
    min_seconds=2,
    max_seconds=6,
    progress=None,
    log=None,
    cancel_event=None,
    project_name=None,
    script=None,
    voice=None,
    groq_api_key=None,
    transcription_model=DEFAULT_GROQ_MODEL,
    language="en",
    parallel_workers=None,
    clip_selection_percentage=None,
    render_output_file=None,
):
    """Run the complete production workflow through random assembly and MP4 export.

    Call from a background thread; source images are copied, never renamed in place.
    Script and voice default to the saved project.json values.
    """
    project = Path(project_folder).expanduser().resolve()
    if parallel_workers is None:
        try:
            from services.secure_settings import load_settings
            parallel_workers = int(load_settings().get("parallel_workers", 3))
        except Exception:
            parallel_workers = 3
    parallel_workers = max(1, min(6, int(parallel_workers)))
    if clip_selection_percentage is None:
        try:
            from services.secure_settings import load_settings
            clip_selection_percentage = int(load_settings().get("clip_selection_percentage", 60))
        except Exception:
            clip_selection_percentage = 60
    clip_selection_percentage = max(10, min(100, int(clip_selection_percentage)))
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Media pipeline cancelled.")
    config_path = project / "project.json"
    config = {}
    if config_path.is_file():
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read saved project settings: {exc}") from exc
    script = script if script is not None else config.get("script", "")
    voice = voice if voice is not None else config.get("voice", "")

    # Branches A (01→02→03), B (04→05), and C (06) start independently.
    def stage_progress(stage_name):
        if not progress:
            return None
        return lambda event: progress({
            "stage": stage_name,
            "detail_stage": event.get("stage"),
            **{key: value for key, value in event.items() if key != "stage"},
        })

    def run_clip_extraction():
        has_sources = bool(youtube_links.strip()) if isinstance(youtube_links, str) else bool(youtube_links)
        if not has_sources:
            if progress:
                progress({"stage": "Clip Extraction", "status": "skipped",
                          "message": "No YouTube source links; clip extraction is optional."})
            return None
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Pipeline cancelled before Clip Extraction.")
        if progress:
            progress({"stage": "Clip Extraction", "status": "starting"})
        try:
            media_batch = run_media_json_stage(
                project, youtube_links, None, min_seconds, max_seconds,
                progress=stage_progress("Clip Extraction"), cancel_event=cancel_event,
                script=script, selection_percentage=clip_selection_percentage,
            )
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Media pipeline cancelled before clip extraction.")
            extracted = run_nfl_clip_stage(
                media_batch["json_path"], project / "media_clips",
                project_name=project_name or project.name, parallel=parallel_workers,
                cut_mode="fast", progress=stage_progress("Clip Extraction"), log=log, cancel_event=cancel_event,
            )
        except Exception as exc:
            reason = str(exc).strip() or repr(exc)
            if progress:
                progress({"stage": "Clip Extraction", "status": "failed", "error": reason, "message": reason})
            raise RuntimeError(f"Clip Extraction: {reason}") from exc
        if progress:
            failures = extracted.get("failures") or []
            failure_summary = " | ".join(str(item.get("reason") or item) for item in failures[:5])
            progress({"stage": "Clip Extraction",
                      "status": "partial" if failures else "completed",
                      "clips_completed": extracted.get("clips_completed", 0),
                      "error": failure_summary or None, "message": failure_summary or "Clip extraction completed."})
        return {"media_json": media_batch, "clip_extraction": extracted}

    voice_future = _STAGE_EXECUTOR.submit(
        run_voice_generation_stage, project, script, voice,
        progress=stage_progress("Voice Generation"), cancel_event=cancel_event,
    )
    clip_future = _STAGE_EXECUTOR.submit(run_clip_extraction)
    if progress:
        progress({"stage": "Parallel Startup", "status": "running",
                  "parallel_stages": ["Voice Generation", "Clip Extraction"]})

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Pipeline cancelled after parallel startup stages.")

    scanner = run_project_scanner_stage(
        project, progress=(lambda event: progress({"stage": "Project Scanner", "detail_stage": event.get("stage"), **{k: v for k, v in event.items() if k != "stage"}})) if progress else None,
        cancel_event=cancel_event,
    )
    if progress:
        progress({"stage": "Project Scanner", "status": "completed", "copied": scanner.get("copied", 0),
                  "failed": len(scanner.get("failed", [])), "output_dir": scanner.get("output_folder")})
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Pipeline cancelled after Project Scanner.")

    # Ratio Studio must consume the renamed scanner outputs, never the originals.
    ratio = run_ratio_stage(
        project,
        progress=(lambda done, total, image: progress({
            "stage": "Ratio Studio", "status": "processing", "done": done,
            "total": total, "image": image,
        })) if progress else None,
        cancel_event=cancel_event,
    )
    if progress:
        progress({"stage": "Ratio Studio", "status": "completed",
                  "discovered": ratio.get("discovered", 0),
                  "converted": ratio.get("converted", 0),
                  "portrait_copied": ratio.get("portrait_copied", 0),
                  "failed": len(ratio.get("failed", [])),
                  "output_dir": ratio.get("output_dir")})
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Pipeline cancelled after Ratio Studio.")
    # Groq transcription depends on narration, so join stage 04 here.
    narration = voice_future.result()
    if progress:
        progress({"stage": "Voice Generation", "status": "completed", "output": narration.get("audio_path")})
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Pipeline cancelled after Voice Generation.")
    groq = run_groq_analysis_stage(
        project, script, narration["audio_path"], api_key=groq_api_key,
        transcription_model=transcription_model, language=language,
        progress=(lambda event: progress({"stage": "Groq Transcription", **{k: v for k, v in event.items() if k != "stage"}})) if progress else None,
        cancel_event=cancel_event,
    )
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Pipeline cancelled after Groq Transcription.")
    # Stage 06 must finish before Stage 07 begins. Preserve the source's actual error.
    try:
        clip_results = clip_future.result()
    except Exception as exc:
        message = str(exc).strip() or repr(exc)
        if progress:
            progress({"stage": "Clip Extraction", "status": "failed", "error": message, "message": message})
        raise RuntimeError(f"Stage 06 – Clip Extraction failed: {message}") from exc
    batch = clip_results.get("media_json") if clip_results else None
    clips = clip_results.get("clip_extraction") if clip_results else None
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Pipeline cancelled before Stage 07.")
    if progress:
        progress({"stage": "Stage 07 – Random Media Assembly & Rendering", "status": "started"})
    render = run_video_render_stage(
        project, output_file=render_output_file, burn_subtitles=False,
        progress=(lambda event: progress({"stage": "Stage 07 – Random Media Assembly & Rendering", **{k: v for k, v in event.items() if k != "stage"}})) if progress else None,
        cancel_event=cancel_event,
    )
    if progress:
        progress({"stage": "Stage 07 – Random Media Assembly & Rendering", "status": "completed",
                  "timeline_file": render.get("timeline_file"), "output_file": render.get("output_file")})
    return {"project_scanner": scanner, "ratio_studio": ratio,
            "voice_generation": narration, "groq_transcription": groq,
            "media_json": batch, "clip_extraction": clips, "timeline_and_render": render}


def start_media_pipeline_background(*args, **kwargs) -> BackgroundPipelineHandle:
    """Submit the Media JSON + NFL extraction sequence to a dedicated background worker."""
    cancel_event = threading.Event()
    future = _MEDIA_EXECUTOR.submit(run_media_pipeline, *args, cancel_event=cancel_event, **kwargs)
    return BackgroundPipelineHandle(future=future, cancel_event=cancel_event)


def start_saved_project_media_pipeline_background(project_folder, **kwargs) -> BackgroundPipelineHandle:
    """Load the saved project.json and launch its YouTube media workflow in the background."""
    project = Path(project_folder).expanduser().resolve()
    config_path = project / "project.json"
    if not config_path.is_file():
        raise FileNotFoundError(f"Project configuration not found: {config_path}")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    links = config.get("youtube_links") or []
    kwargs.setdefault("project_name", config.get("project_name") or project.name)
    return start_media_pipeline_background(project, links, **kwargs)



def run_video_render_stage(project_folder, output_file=None, burn_subtitles=False, progress=None, cancel_event=None):
    """Render the completed production assets into a final MP4 export."""
    from engines.video_renderer import render_project_video
    return render_project_video(project_folder, output_file=output_file, burn_subtitles=burn_subtitles,
                                progress=progress, cancel_event=cancel_event)

def start_project_scanner_background(project_folder, output_folder=None, progress=None):
    """Run only Project Scanner on the dedicated background executor."""
    cancel_event = threading.Event()
    future = _MEDIA_EXECUTOR.submit(
        run_project_scanner_stage, project_folder, output_folder, progress, cancel_event
    )
    return BackgroundPipelineHandle(future=future, cancel_event=cancel_event)
