from __future__ import annotations

from pathlib import Path
import email.utils
import math
import mimetypes
import re
import shutil
import subprocess
import tempfile
import time
import threading
from datetime import datetime, timezone

import requests
from hyperfame.core.media_tools import hidden_subprocess_options

GROQ_TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
DEFAULT_GROQ_MODEL = "whisper-large-v3-turbo"
# Keep every direct upload below Groq's 25 MB entry-level limit. Larger sources
# are converted to speech-optimized chunks locally before being sent.
MAX_DIRECT_UPLOAD_BYTES = 20_000_000
CHUNK_DURATION_SECONDS = 10 * 60
CHUNK_OVERLAP_SECONDS = 1.0
_REQUEST_PACE_LOCK = threading.Lock()
_NEXT_REQUEST_AT = 0.0
_MIN_REQUEST_INTERVAL_SECONDS = 3.2  # safely below the common 20 RPM on-demand limit


def _transcribe_single_file(
    audio_path: Path,
    api_key: str,
    model: str,
    language: str,
    timeout: int,
    max_attempts: int,
    cancel_event=None,
) -> dict:
    headers = {"Authorization": f"Bearer {api_key.strip()}"}
    data = {"model": model, "response_format": "verbose_json",
            "timestamp_granularities[]": ["segment", "word"]}
    if language.strip():
        data["language"] = language.strip()

    response = None
    for attempt in range(1, max(1, max_attempts) + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Groq transcription cancelled before the next upload.")
        try:
            global _NEXT_REQUEST_AT
            with _REQUEST_PACE_LOCK:
                wait_for = _NEXT_REQUEST_AT - time.monotonic()
                if wait_for > 0:
                    time.sleep(wait_for)
                _NEXT_REQUEST_AT = time.monotonic() + _MIN_REQUEST_INTERVAL_SECONDS
            mime_type = mimetypes.guess_type(audio_path.name)[0] or "application/octet-stream"
            with audio_path.open("rb") as audio_file:
                response = requests.post(
                    GROQ_TRANSCRIPTION_URL,
                    headers=headers,
                    data=data,
                    files={"file": (audio_path.name, audio_file, mime_type)},
                    timeout=timeout,
                )
        except (requests.Timeout, requests.ConnectionError) as exc:
            if attempt >= max(1, max_attempts):
                raise RuntimeError(f"Groq network request failed after {attempt} attempts: {exc}") from exc
            time.sleep(min(30.0, 2.0 ** attempt))
            continue

        if response.ok:
            break
        status = response.status_code
        try:
            detail = response.json().get("error", {}).get("message") or response.text
        except Exception:
            detail = response.text
        transient = status == 429 or status in (408, 425) or 500 <= status <= 599
        if not transient or attempt >= max(1, max_attempts):
            raise RuntimeError(f"Groq transcription failed ({status}): {detail}")
        time.sleep(_retry_delay(response, attempt, detail))
    if response is None or not response.ok:
        raise RuntimeError("Groq transcription failed without a usable response.")
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Groq transcription cancelled after the provider response.")
    payload = response.json()
    text = (payload.get("text") or "").strip()
    if not text:
        raise RuntimeError(f"Groq returned an empty transcript for {audio_path.name}.")
    segments, words = validate_timestamps(payload)
    return {
        "segments": segments,
        "words": words,
        "text": text,
        "model": data["model"],
        "language": payload.get("language") or language,
        "duration": payload.get("duration"),
    }


def _probe_audio_duration(audio_path: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("Large-audio transcription requires FFprobe. Install FFmpeg (including FFprobe) and retry.")
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path)],
        capture_output=True, text=True, timeout=30, check=False,
        **hidden_subprocess_options(),
    )
    if result.returncode:
        raise RuntimeError(f"FFprobe could not read the audio duration: {(result.stderr or result.stdout)[-2000:]}")
    try:
        duration = float(result.stdout.strip())
    except (TypeError, ValueError) as exc:
        raise RuntimeError("FFprobe returned an invalid audio duration.") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("Audio duration must be a finite positive value for chunked transcription.")
    return duration


def _extract_audio_chunk(source: Path, destination: Path, start: float, duration: float) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("Large-audio transcription requires FFmpeg. Install FFmpeg and retry.")
    result = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{start:.3f}", "-i", str(source), "-t", f"{duration:.3f}",
            "-map", "0:a:0", "-vn", "-map_metadata", "-1",
            "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k",
            "-f", "mp3", str(destination),
        ],
        capture_output=True, text=True, timeout=600, check=False,
        **hidden_subprocess_options(),
    )
    if result.returncode or not destination.is_file() or not destination.stat().st_size:
        raise RuntimeError(f"FFmpeg could not prepare an audio chunk: {(result.stderr or result.stdout)[-3000:]}")
    if destination.stat().st_size > MAX_DIRECT_UPLOAD_BYTES:
        raise RuntimeError("A prepared audio chunk still exceeds the safe Groq upload size.")


def _row_text(row: dict, key: str) -> str:
    return re.sub(r"\W+", "", str(row.get(key) or "").casefold())


def _merge_chunk_rows(chunks: list[tuple[float, dict]], key: str, text_key: str) -> list[dict]:
    merged: list[dict] = []
    for chunk_index, (offset, result) in enumerate(chunks):
        for row in result.get(key, []):
            shifted = {
                text_key: str(row[text_key]).strip(),
                "start": float(row["start"]) + offset,
                "end": float(row["end"]) + offset,
            }
            # The one-second overlap improves recognition at boundaries. Remove
            # duplicate words/segments only when they match a row from that overlap.
            if chunk_index and float(row["start"]) <= CHUNK_OVERLAP_SECONDS + 1.5:
                token = _row_text(shifted, text_key)
                duplicate = any(
                    _row_text(previous, text_key) == token
                    and abs(float(previous["start"]) - shifted["start"]) <= 1.5
                    for previous in reversed(merged[-20:])
                    if float(previous["start"]) >= offset - 2.5
                )
                if duplicate:
                    continue
            merged.append(shifted)
    merged.sort(key=lambda row: (row["start"], row["end"]))
    return merged


def _transcribe_large_audio_file(
    audio_path: Path,
    api_key: str,
    model: str,
    language: str,
    timeout: int,
    max_attempts: int,
    cancel_event=None,
) -> dict:
    duration = _probe_audio_duration(audio_path)
    chunks: list[tuple[float, dict]] = []
    with tempfile.TemporaryDirectory(prefix="hyperfame_groq_chunks_") as temp_dir:
        folder = Path(temp_dir)
        start = 0.0
        index = 0
        while start < duration:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Large-audio transcription cancelled between chunks.")
            end = min(duration, start + CHUNK_DURATION_SECONDS)
            # Avoid creating a tiny final request when the remaining tail is short.
            if duration - end <= 30.0:
                end = duration
            chunk_path = folder / f"chunk_{index:04d}.mp3"
            _extract_audio_chunk(audio_path, chunk_path, start, end - start)
            result = _transcribe_single_file(
                chunk_path, api_key, model, language, timeout, max_attempts, cancel_event
            )
            chunks.append((start, result))
            index += 1
            if end >= duration:
                break
            start = max(0.0, end - CHUNK_OVERLAP_SECONDS)

    segments = _merge_chunk_rows(chunks, "segments", "text")
    words = _merge_chunk_rows(chunks, "words", "word")
    segments, words = validate_timestamps(
        {"segments": segments, "words": words}, duration
    )
    return {
        "segments": segments,
        "words": words,
        "text": " ".join(row["text"] for row in segments).strip(),
        "model": model,
        "language": next((item.get("language") for _, item in chunks if item.get("language")), language),
        "duration": duration,
        "chunks": len(chunks),
        "chunked": True,
    }


def transcribe_audio_file(
    audio_path: Path,
    api_key: str,
    model: str = DEFAULT_GROQ_MODEL,
    language: str = "en",
    timeout: int = 180,
    max_attempts: int = 6,
    cancel_event=None,
) -> dict:
    """Transcribe audio with Groq; large sources are safely chunked and reassembled."""
    if not api_key or not api_key.strip():
        raise ValueError("Groq API key is required when section transcription is enabled.")
    audio_path = Path(audio_path).expanduser()
    if not audio_path.is_file():
        raise FileNotFoundError(f"Audio section not found: {audio_path}")
    selected_model = model.strip() or DEFAULT_GROQ_MODEL
    if audio_path.stat().st_size <= MAX_DIRECT_UPLOAD_BYTES:
        return _transcribe_single_file(
            audio_path, api_key, selected_model, language, timeout, max_attempts, cancel_event
        )
    return _transcribe_large_audio_file(
        audio_path, api_key, selected_model, language, timeout, max_attempts, cancel_event
    )


def _retry_delay(response, attempt: int, detail: str = "") -> float:
    """Honor Retry-After when supplied; otherwise use bounded exponential backoff."""
    header = getattr(response, "headers", {}) or {}
    retry_after = header.get("Retry-After") if hasattr(header, "get") else None
    if retry_after:
        try:
            return max(0.5, min(60.0, float(retry_after)))
        except (TypeError, ValueError):
            try:
                parsed = email.utils.parsedate_to_datetime(retry_after)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return max(0.5, min(60.0, (parsed - datetime.now(timezone.utc)).total_seconds()))
            except Exception:
                pass
    match = re.search(r"try again in ([0-9.]+)s", detail or "", re.IGNORECASE)
    if match:
        return max(0.5, min(60.0, float(match.group(1)) + 0.5))
    return min(30.0, 2.0 ** attempt)


def validate_timestamps(payload: dict, duration: float | None = None) -> tuple[list, list]:
    """Validate ASR timings after sorting provider rows into chronological order.

    Whisper occasionally returns word rows slightly out of order. Sorting by start
    time is safe because each word keeps its own text and interval; timestamps are
    never fabricated. Bounded end overruns are clipped to the measured duration.
    Invalid/non-finite/reversed/out-of-range intervals still fail.
    """
    result = []
    for key, text_key in (("segments", "text"), ("words", "word")):
        rows = payload.get(key)
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"Transcript is missing {key} timestamps.")
        cleaned = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"Invalid {key} timestamp entry.")
            start, end = row.get("start"), row.get("end")
            if (isinstance(start, bool) or isinstance(end, bool)
                    or not isinstance(start, (int, float)) or not isinstance(end, (int, float))
                    or not math.isfinite(start) or not math.isfinite(end)
                    or start < 0 or end < start
                    or (duration is not None and (start >= duration or end > duration + 1.0))):
                raise ValueError(f"Invalid or out-of-range {key} timestamps: {start}, {end}. "
                                 f"Audio duration: {duration}s; maximum end overrun: 1.0s.")
            text = row.get(text_key)
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"Empty {key} text.")
            if duration is not None:
                end = min(float(end), float(duration))
            cleaned.append({text_key: text.strip(), "start": float(start), "end": float(end)})
        cleaned.sort(key=lambda row: (row["start"], row["end"]))
        result.append(cleaned)
    return tuple(result)
