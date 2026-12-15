from __future__ import annotations

from pathlib import Path
import math
import re
import time
import threading
import email.utils
from datetime import datetime, timezone
import requests

GROQ_TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
DEFAULT_GROQ_MODEL = "whisper-large-v3-turbo"
_REQUEST_PACE_LOCK = threading.Lock()
_NEXT_REQUEST_AT = 0.0
_MIN_REQUEST_INTERVAL_SECONDS = 3.2  # safely below the common 20 RPM on-demand limit


def transcribe_audio_file(
    audio_path: Path,
    api_key: str,
    model: str = DEFAULT_GROQ_MODEL,
    language: str = "en",
    timeout: int = 180,
    max_attempts: int = 6,
) -> dict:
    """Transcribe one generated audio section using Groq's OpenAI-compatible API."""
    if not api_key or not api_key.strip():
        raise ValueError("Groq API key is required when section transcription is enabled.")
    audio_path = Path(audio_path)
    if not audio_path.is_file():
        raise FileNotFoundError(f"Audio section not found: {audio_path}")

    headers = {"Authorization": f"Bearer {api_key.strip()}"}
    data = {"model": model.strip() or DEFAULT_GROQ_MODEL, "response_format": "verbose_json",
            "timestamp_granularities[]": ["segment", "word"]}
    if language.strip():
        data["language"] = language.strip()

    # A single worker is used by the pipeline. Retry transient API/network failures
    # here as well, so a 429 never permanently fails an otherwise valid section.
    response = None
    for attempt in range(1, max(1, max_attempts) + 1):
        try:
            global _NEXT_REQUEST_AT
            with _REQUEST_PACE_LOCK:
                wait_for = _NEXT_REQUEST_AT - time.monotonic()
                if wait_for > 0:
                    time.sleep(wait_for)
                _NEXT_REQUEST_AT = time.monotonic() + _MIN_REQUEST_INTERVAL_SECONDS
            with audio_path.open("rb") as audio_file:
                response = requests.post(
                    GROQ_TRANSCRIPTION_URL,
                    headers=headers,
                    data=data,
                    files={"file": (audio_path.name, audio_file, "audio/mpeg")},
                    timeout=timeout,
                )
        except (requests.Timeout, requests.ConnectionError) as exc:
            if attempt >= max_attempts:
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
        if not transient or attempt >= max_attempts:
            raise RuntimeError(f"Groq transcription failed ({status}): {detail}")
        wait = _retry_delay(response, attempt, detail)
        time.sleep(wait)
    if response is None or not response.ok:
        raise RuntimeError("Groq transcription failed without a usable response.")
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
            # Clamp bounded end overruns (<=1 second); never move the word start.
            if duration is not None:
                end = min(float(end), float(duration))
            cleaned.append({text_key: text.strip(), "start": float(start), "end": float(end)})
        cleaned.sort(key=lambda row: (row["start"], row["end"]))
        result.append(cleaned)
    return tuple(result)
