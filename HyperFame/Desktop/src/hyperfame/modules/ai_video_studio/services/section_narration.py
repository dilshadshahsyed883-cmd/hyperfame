from __future__ import annotations

import asyncio
import json
import os
import re
import hashlib
import shutil
from hyperfame.core.narration_publish import publish_narration
from hyperfame.core.cache import temporary_project_dir
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from mutagen.mp3 import MP3

from ..engines.tts_engine import duration_ms, list_voices, synthesize_with_retry
from ..engines.groq_transcriber import DEFAULT_GROQ_MODEL, transcribe_audio_file, validate_timestamps
from hyperfame.core.media_tools import hidden_subprocess_options

MARKER_RE = re.compile(
    r"^\s*\[\[CLIP_INSERT:(?P<clip>[A-Za-z0-9_.-]+)(?:;GAP_MS=(?P<gap>\d+))?\]\]\s*$",
    re.IGNORECASE,
)


@dataclass
class NarrationSection:
    section_id: str
    text: str
    clip_after: str | None = None
    gap_after_ms: int = 1000

    def to_dict(self):
        return asdict(self)


def parse_narration_sections(script: str, default_gap_ms: int = 1000) -> list[NarrationSection]:
    if not isinstance(script, str) or not script.strip():
        raise ValueError("The saved project script is empty.")
    if type(default_gap_ms) is not int or not 0 <= default_gap_ms <= 30000:
        raise ValueError("Default narration gap must be between 0 and 30,000 ms.")
    sections, current = [], []

    def flush(marker=None):
        nonlocal current
        text = "\n".join(current).strip()
        if text:
            sections.append(NarrationSection(
                f"section_{len(sections) + 1:03d}", text,
                marker[0] if marker else None,
                marker[1] if marker else default_gap_ms,
            ))
        elif marker:
            raise ValueError(f"Clip marker {marker[0]} has no narration before it.")
        current = []

    for number, line in enumerate(script.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        if "[[CLIP_INSERT:" in line.upper():
            match = MARKER_RE.match(line)
            if not match:
                raise ValueError(f"Invalid clip marker on line {number}: {line.strip()}")
            gap = int(match.group("gap")) if match.group("gap") else default_gap_ms
            if gap > 30000:
                raise ValueError(f"Gap on line {number} exceeds 30,000 ms.")
            flush((match.group("clip"), gap))
        else:
            current.append(line)
    flush()
    if not sections:
        raise ValueError("No narration text was found.")
    return sections


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _ffmpeg() -> str:
    from ..engines.video_renderer import _tool
    try:
        return _tool("ffmpeg")
    except RuntimeError:
        if os.name != "nt":
            raise
        from .pipeline import _ensure_nfl_runtime
        _ensure_nfl_runtime()
        return _tool("ffmpeg")


def _run(command: list[str], cancel_event=None) -> None:
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding="utf-8", errors="replace", **hidden_subprocess_options())
    while True:
        if cancel_event is not None and cancel_event.is_set():
            process.terminate()
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
            raise InterruptedError("Narration processing cancelled.")
        try:
            stdout, stderr = process.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            continue
    if process.returncode:
        raise RuntimeError(f"FFmpeg failed ({process.returncode}):\n{(stderr or stdout)[-4000:]}")


def _assemble(project: Path, sections: list[dict], output: Path, cancel_event=None) -> list[dict]:
    ffmpeg = _ffmpeg()
    timeline, playlist, elapsed = [], [], 0.0
    with tempfile.TemporaryDirectory(prefix="hyperfame_narration_", dir=output.parent) as folder:
        temp = Path(folder)
        for index, section in enumerate(sections, 1):
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Narration assembly cancelled.")
            audio = project / section["audio_file"]
            if not audio.is_file() or not audio.stat().st_size:
                raise FileNotFoundError(f"Missing narration section: {audio}")
            start = elapsed
            section_duration = MP3(audio).info.length
            elapsed += section_duration
            gap_ms = int(section.get("gap_after_ms", 0)) if section.get("clip_after") else 0
            playlist.append(audio.resolve())
            if gap_ms:
                silence = temp / f"silence_{index:03d}.mp3"
                _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                      "anullsrc=r=24000:cl=mono", "-t", f"{gap_ms / 1000:.3f}", "-ar", "24000",
                      "-ac", "1", "-c:a", "libmp3lame", "-b:a", "48k", str(silence)], cancel_event)
                elapsed += MP3(silence).info.length
                playlist.append(silence.resolve())
            timeline.append({"start": start, "end": start + section_duration,
                             "next_start": elapsed, "gap_requested_ms": gap_ms})
        concat = temp / "audio.ffconcat"
        lines = ["ffconcat version 1.0"]
        for item in playlist:
            lines.append("file '" + str(item).replace("\\", "/").replace("'", "'\\''") + "'")
        concat.write_text("\n".join(lines) + "\n", encoding="utf-8")
        candidate = temp / "assembled.mp3"
        _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
              "-i", str(concat), "-c:a", "copy", str(candidate)], cancel_event)
        if not candidate.is_file() or not candidate.stat().st_size:
            raise RuntimeError("FFmpeg did not produce the combined narration MP3.")
        os.replace(candidate, output)
    return timeline


def generate_sectioned_narration(project_folder, script: str, voice: str, **options) -> dict:
    project = Path(project_folder).expanduser().resolve()
    if not project.is_dir():
        raise NotADirectoryError(f"Project folder not found: {project}")
    # Keep the last good audio and transcripts until every section and assembly succeed.
    with temporary_project_dir(project, "narration") as work:
        staged = Path(work) / project.name
        staged.mkdir()
        result = _generate_staged_narration(staged, script, voice, reuse_project=project, **options)
        cancel = options.get("cancel_event")
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Narration generation cancelled before publishing.")
        publish_narration(project, staged)
        for name in ("audio_path", "manifest_file", "sections_manifest_file"):
            if result.get(name):
                result[name] = str(project / Path(result[name]).relative_to(staged))
        return result


def _generate_staged_narration(
    project_folder, script: str, voice: str, *, rate: int = 0, pitch: int = 0, volume: int = 0,
    default_gap_ms: int = 1000, parallel_sections: int = 3, progress=None, cancel_event=None,
    reuse_project: Path | None = None, force_sections=(), generate_combined_audio: bool = True,
) -> dict:
    project = Path(project_folder).expanduser().resolve()
    if not project.is_dir():
        raise NotADirectoryError(f"Project folder not found: {project}")
    voice = str(voice or "").strip()
    if not voice or voice.lower().startswith("select"):
        raise ValueError("Choose an Edge TTS voice before starting narration.")
    if not -50 <= rate <= 50 or not -100 <= pitch <= 100 or not -50 <= volume <= 50:
        raise ValueError("Narration speed, pitch or volume is outside the supported range.")
    if type(parallel_sections) is not int or not 1 <= parallel_sections <= 10:
        raise ValueError("Parallel narration sections must be between 1 and 10.")
    sections = parse_narration_sections(script, default_gap_ms)

    async def check_voice():
        rows = await list_voices()
        if not any(row.get("ShortName") == voice for row in rows):
            raise ValueError(f"Selected Edge TTS voice is not currently available: {voice}")
    asyncio.run(check_voice())

    narration = project / "Narration"
    section_dir = narration / "Sections"
    section_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = narration / "narration_sections.json"
    output = narration / "narration.mp3"
    for path in section_dir.glob("section_*.mp3"):
        path.unlink(missing_ok=True)
    output.unlink(missing_ok=True)
    transcript_dir = project / "Analysis" / "Sections"
    if transcript_dir.is_dir():
        for path in transcript_dir.glob("section_*.json"):
            path.unlink(missing_ok=True)
    (project / "Analysis" / "transcript.json").unlink(missing_ok=True)
    (project / "Analysis" / "transcript.txt").unlink(missing_ok=True)

    reusable = {}
    if reuse_project:
        try:
            previous = json.loads((reuse_project / "Narration" / "narration_sections.json").read_text(encoding="utf-8"))
            if previous.get("status") == "completed" and previous.get("voice") == voice and all(
                previous.get("settings", {}).get(key) == value for key, value in
                (("rate", rate), ("pitch", pitch), ("volume", volume))
            ):
                reusable = {row.get("text"): row for row in previous.get("sections", []) if row.get("status") == "completed"}
        except (OSError, ValueError, TypeError):
            pass
    manifest = {
        "schema_version": 1, "status": "running", "project": project.name,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "engine": "Microsoft Edge TTS via edge-tts", "voice": voice,
        "settings": {"rate": rate, "pitch": pitch, "volume": volume,
                     "default_gap_ms": default_gap_ms, "parallel_sections": parallel_sections},
        "sections": [{**item.to_dict(), "status": "queued"} for item in sections],
        "clip_insertions": [],
    }
    _atomic_json(manifest_path, manifest)
    if progress:
        progress({"stage": "Voice Generation", "status": "started", "done": 0,
                  "total": len(sections), "message": f"Generating {len(sections)} narration section(s)"})

    async def render_all():
        semaphore, lock = asyncio.Semaphore(parallel_sections), asyncio.Lock()
        completed = 0

        async def render_one(index, section):
            nonlocal completed
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Narration generation cancelled.")
            path = section_dir / f"{section.section_id}.mp3"
            boundaries = []
            try:
                old = reusable.get(section.text)
                reused = False
                if old and section.section_id not in force_sections and reuse_project:
                    try:
                        audio = (reuse_project / old["audio_file"]).resolve()
                        if not audio.is_relative_to(reuse_project) or audio.stat().st_size != old.get("file_size_bytes"):
                            raise ValueError("Old section no longer matches")
                        with audio.open("rb") as stream:
                            digest = hashlib.file_digest(stream,"sha256").hexdigest()
                        if digest != old.get("audio_sha256") or duration_ms(audio) != old.get("duration_ms"):
                            raise ValueError("Old section duration changed")
                        shutil.copyfile(audio, path)
                        boundaries = list(old.get("word_boundaries", []))
                        result = {"bytes": path.stat().st_size}
                        reused = True
                    except (OSError, ValueError, KeyError):
                        path.unlink(missing_ok=True)
                if not reused:
                    async with semaphore:
                        result = await synthesize_with_retry(
                            section.text, voice, rate, pitch, volume, path,
                            stopped=lambda: bool(cancel_event and cancel_event.is_set()),
                            boundary_callback=lambda item: boundaries.append(item),
                        )
            except Exception as exc:
                async with lock:
                    manifest["sections"][index].update({"status": "failed", "error": str(exc)})
                    _atomic_json(manifest_path, manifest)
                raise RuntimeError(f"Audio generation failed for {section.section_id}: {exc}") from exc
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream,"sha256").hexdigest()
            data = {
                **section.to_dict(),
                "audio_sha256": digest,
                "audio_file": (Path("Narration") / "Sections" / path.name).as_posix(),
                "duration_ms": duration_ms(path), "file_size_bytes": result["bytes"],
                "word_boundary_count": len(boundaries), "word_boundaries": boundaries,
                "status": "completed",
            }
            async with lock:
                manifest["sections"][index] = data
                completed += 1
                _atomic_json(manifest_path, manifest)
                if progress:
                    progress({"stage": "Voice Generation", "status": "processing", "done": completed,
                              "total": len(sections),
                              "message": f"Generated {section.section_id} ({completed}/{len(sections)})"})

        tasks = [asyncio.create_task(render_one(i, section)) for i, section in enumerate(sections)]
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            manifest["status"] = "cancelled" if cancel_event is not None and cancel_event.is_set() else "failed"
            _atomic_json(manifest_path, manifest)
            raise

    asyncio.run(render_all())
    if cancel_event is not None and cancel_event.is_set():
        manifest["status"] = "cancelled"
        _atomic_json(manifest_path, manifest)
        raise InterruptedError("Narration generation cancelled before assembly.")

    timeline = _assemble(project, manifest["sections"], output, cancel_event)
    manifest["clip_insertions"] = []
    for section, timing in zip(manifest["sections"], timeline):
        section.update({"timeline_start": timing["start"], "timeline_end": timing["end"],
                        "next_section_start": timing["next_start"]})
        if section.get("clip_after"):
            manifest["clip_insertions"].append({
                "clip_id": section["clip_after"], "after_section": section["section_id"],
                "gap_ms": section["gap_after_ms"], "section_end_ms": round(timing["end"] * 1000),
                "next_section_start_ms": round(timing["next_start"] * 1000),
            })
    total_ms = duration_ms(output)
    # Use the temporary assembly to measure the exact timeline even when only
    # individual sections are requested; never publish that combined MP3.
    combined_audio_file = "Narration/narration.mp3" if generate_combined_audio else None
    combined_size = output.stat().st_size if generate_combined_audio else 0
    if not generate_combined_audio:
        output.unlink()
    manifest.update({"status": "completed", "assembled_audio": combined_audio_file,
                     "assembled_duration_ms": total_ms, "timeline_basis": "encoded_mp3_frame_durations",
                     "quality_policy": {"section_audio": "Original Edge TTS MP3 streams retained",
                                        "assembly": "FFmpeg concat demuxer with audio stream copy",
                                        "reencoding_of_voice_sections": False}})
    _atomic_json(manifest_path, manifest)
    boundaries = [{"section_id": section["section_id"], **row}
                  for section in manifest["sections"] for row in section.get("word_boundaries", [])]
    legacy_manifest = {
        "schema_version": 1, "engine": "Microsoft Edge TTS via edge-tts", "voice": voice,
        "audio_file": combined_audio_file, "duration_ms": total_ms,
        "duration_seconds": round(total_ms / 1000, 3), "file_size_bytes": combined_size,
        "word_boundary_count": len(boundaries), "word_boundaries": boundaries,
        "section_count": len(sections), "sections_manifest": "Narration/narration_sections.json",
    }
    _atomic_json(narration / "narration_manifest.json", legacy_manifest)
    if progress:
        progress({"stage": "Voice Generation", "status": "completed", "done": len(sections),
                  "total": len(sections), "output": str(output) if generate_combined_audio else str(section_dir),
                  "message": f"Narration ready: {len(sections)} section(s)"})
    return {"audio_path": str(output) if generate_combined_audio else None, "manifest_file": str(narration / "narration_manifest.json"),
            "sections_manifest_file": str(manifest_path), **legacy_manifest}


def transcribe_sectioned_narration(
    project_folder, narration_audio=None, api_key: str = "", model: str = DEFAULT_GROQ_MODEL,
    language: str = "en", progress=None, cancel_event=None, generate_combined_transcript: bool = True,
) -> dict:
    project = Path(project_folder).expanduser().resolve()
    manifest_path = project / "Narration" / "narration_sections.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Sectioned narration manifest not found: {manifest_path}")
    if not api_key or not api_key.strip():
        raise ValueError("Groq API key is not configured. Add it in Settings before transcription.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sections = manifest.get("sections")
    if not isinstance(sections, list) or not sections:
        raise ValueError("The narration manifest contains no sections.")
    analysis, transcript_dir = project / "Analysis", project / "Analysis" / "Sections"
    if analysis.is_symlink() or transcript_dir.is_symlink():
        raise ValueError("Transcript output folders must not be symbolic links.")
    analysis.mkdir(parents=True, exist_ok=True)
    transcript_dir.mkdir(parents=True, exist_ok=True)
    if not transcript_dir.resolve().is_relative_to(project):
        raise ValueError("Transcript output folder resolves outside the project.")
    errors, total = [], len(sections)
    if progress:
        progress({"stage": "Groq Transcription", "status": "started", "done": 0, "total": total})

    # Groq requests remain serial; the existing transcriber handles pacing and bounded retries.
    for index, section in enumerate(sections, 1):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Groq section transcription cancelled.")
        sid = str(section.get("section_id") or f"section_{index:03d}")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", sid) or sid in {".", ".."}:
            raise ValueError(f"Invalid narration section ID at index {index}.")
        audio_rel = section.get("audio_file")
        audio = None
        if audio_rel:
            audio_relative = Path(str(audio_rel))
            if audio_relative.is_absolute() or ".." in audio_relative.parts:
                raise ValueError(f"Section {sid} has an unsafe audio path.")
            audio_candidate = project / audio_relative
            if audio_candidate.is_symlink():
                raise ValueError(f"Section {sid} audio cannot be a symbolic link.")
            audio = audio_candidate.resolve(strict=False)
            if not audio.is_relative_to(project):
                raise ValueError(f"Section {sid} audio resolves outside the project.")
        target = transcript_dir / f"{sid}.json"
        if target.is_symlink() or not target.resolve(strict=False).is_relative_to(project):
            raise ValueError(f"Section {sid} transcript path is unsafe.")
        duration = float(section.get("duration_ms", 0)) / 1000 or None
        audio_hash = None
        if audio and audio.is_file():
            try:
                with audio.open("rb") as stream:
                    audio_hash = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError:
                pass
        if target.is_file() and audio_hash:
            try:
                cached = json.loads(target.read_text(encoding="utf-8"))
                if (cached.get("audio_sha256"), cached.get("model"), cached.get("language")) != (audio_hash, model, language):
                    raise ValueError("Transcript cache input changed.")
                validate_timestamps(cached, duration)
                section["transcript_file"] = target.relative_to(project).as_posix()
                section["transcript"] = cached.get("text", "")
                section["transcription"] = {"status": "completed", "model": cached.get("model", model),
                                             "language": cached.get("language", language)}
                if progress:
                    progress({"stage": "Groq Transcription", "status": "cached", "done": index,
                              "total": total, "message": f"{sid}: existing transcript reused ({index}/{total})"})
                continue
            except Exception:
                pass
        try:
            if audio is None or not audio.is_file() or audio_hash is None:
                raise FileNotFoundError(f"Missing section audio file for {sid}.")
            result = transcribe_audio_file(audio, api_key, model, language)
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Groq section transcription cancelled after the current request.")
            segments, words = validate_timestamps(result, duration)
            transcript = {
                "schema_version": 1, "section_id": sid, "audio_sha256": audio_hash,
                "audio_file": str(audio_rel).replace("\\", "/"),
                "time_unit": "seconds", "timestamp_origin": "section_audio_start",
                "duration": result.get("duration") or duration, "text": result["text"],
                "model": result["model"], "language": result["language"],
                "segments": segments, "words": words,
            }
            _atomic_json(target, transcript)
            section["transcript_file"] = target.relative_to(project).as_posix()
            section["transcript"] = result["text"]
            section["transcription"] = {"status": "completed", "model": result["model"],
                                         "language": result["language"], "duration": result.get("duration")}
        except InterruptedError:
            section["transcription"] = {"status": "cancelled", "error": "Cancelled by user."}
            manifest["transcription_engine"] = "Groq API"
            _atomic_json(manifest_path, manifest)
            raise
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                section["transcription"] = {"status": "cancelled", "error": "Cancelled by user."}
                manifest["transcription_engine"] = "Groq API"
                _atomic_json(manifest_path, manifest)
                raise InterruptedError("Groq section transcription cancelled.") from exc
            section.pop("transcript_file", None)
            section.pop("transcript", None)
            section["transcription"] = {"status": "failed", "error": str(exc)}
            errors.append(f"{sid}: {exc}")
        manifest["transcription_engine"] = "Groq API"
        _atomic_json(manifest_path, manifest)
        if progress:
            progress({"stage": "Groq Transcription", "status": "processing", "done": index,
                      "total": total, "message": f"{sid}: {section['transcription']['status']} ({index}/{total})"})

    successful = [s for s in sections if s.get("transcription", {}).get("status") == "completed" and s.get("transcript_file")]
    summary = {"total_sections": total, "completed": len(successful), "failed": total - len(successful),
               "errors": errors, "model": model, "language": language}
    manifest["transcription_summary"] = summary
    if not generate_combined_transcript:
        # Section JSON and the section manifest are the required outputs.
        # Remove only stale, managed aggregate exports from earlier runs.
        aggregates = (analysis / "transcript.json", analysis / "transcript.txt")
        for path in aggregates:
            if path.is_symlink() or not path.resolve().is_relative_to(project):
                raise ValueError("Unsafe combined transcript path.")
        for path in aggregates:
            path.unlink(missing_ok=True)
        manifest.pop("combined_transcript", None)
        _atomic_json(manifest_path, manifest)
        if progress:
            progress({"stage": "Groq Transcription", "status": "completed" if not summary["failed"] else "partial",
                      "done": total, "total": total, "message": f"Transcribed {summary['completed']}/{total} sections"})
        return {"transcript_file": None, "transcript_text_file": None,
                "sections_manifest_file": str(manifest_path), "transcription_summary": summary}
    audio = Path(narration_audio).expanduser().resolve() if narration_audio else project / "Narration" / "narration.mp3"
    total_ms = int(manifest.get("assembled_duration_ms") or (duration_ms(audio) if audio.is_file() else 0))
    combined = {
        "schema_version": 1, "project": manifest.get("project", project.name),
        "audio_file": manifest.get("assembled_audio", "Narration/narration.mp3"), "duration": total_ms / 1000,
        "time_unit": "seconds", "timestamp_origin": "assembled_audio_start",
        "timing_basis": "ASR timestamps offset by measured MP3 frame durations",
        "status": "partial" if summary["failed"] else "completed",
        "sections": [], "segments": [], "words": [],
        "clip_insertions": manifest.get("clip_insertions", []),
    }
    texts = []
    for section in sections:
        start, end = float(section.get("timeline_start", 0)), float(section.get("timeline_end", 0))
        rel = section.get("transcript_file")
        combined["sections"].append({"section_id": section.get("section_id"), "start": start, "end": end,
                                     "transcript_file": rel,
                                     "status": section.get("transcription", {}).get("status", "failed"),
                                     "error": section.get("transcription", {}).get("error")})
        if not rel:
            continue
        data = json.loads((project / rel).read_text(encoding="utf-8"))
        texts.append(str(data.get("text", "")))
        for key in ("segments", "words"):
            for row in data.get(key, []):
                combined[key].append({**row, "section_id": section["section_id"],
                                      "start": round(float(row["start"]) + start, 6),
                                      "end": round(float(row["end"]) + start, 6)})
    combined["text"] = "\n\n".join(value for value in texts if value.strip())
    combined["transcription_summary"] = summary
    transcript_json, transcript_txt = analysis / "transcript.json", analysis / "transcript.txt"
    _atomic_json(transcript_json, combined)
    temp_txt = transcript_txt.with_suffix(".txt.tmp")
    temp_txt.write_text(combined["text"].strip() + "\n", encoding="utf-8")
    os.replace(temp_txt, transcript_txt)
    manifest["combined_transcript"] = "Analysis/transcript.json"
    _atomic_json(manifest_path, manifest)
    if progress:
        progress({"stage": "Groq Transcription", "status": "completed" if not summary["failed"] else "partial",
                  "done": total, "total": total, "segments": len(combined["segments"]),
                  "message": f"Transcribed {summary['completed']}/{total} sections"})
    return {"transcript_file": str(transcript_json), "transcript_text_file": str(transcript_txt),
            "transcript": combined, "duration_seconds": total_ms / 1000,
            "transcription_summary": summary}
