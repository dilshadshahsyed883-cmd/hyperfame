from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Callable

from mutagen.mp3 import MP3

SYNTH_TIMEOUT_SECONDS = 240

async def list_voices():
    import edge_tts
    rows = await asyncio.wait_for(edge_tts.list_voices(), timeout=30)
    # Only expose English voices in this app. Locale matching is explicit,
    # so en-US, en-GB, en-AU, en-IN, etc. remain available.
    english_rows = [
        r for r in rows
        if r.get("ShortName") and r.get("Locale", "").lower().startswith("en-")
    ]
    return sorted(
        english_rows,
        key=lambda r: (r.get("Locale", ""), r.get("ShortName", ""))
    )

def duration_ms(path: Path) -> int:
    return int(MP3(path).info.length * 1000)

async def synthesize_section(
    text: str,
    voice: str,
    rate: int,
    pitch: int,
    volume: int,
    output_path: Path,
    stopped: Callable[[], bool] = lambda: False,
    boundary_callback: Callable[[dict], None] = lambda item: None,
):
    """Stream Edge TTS audio directly to MP3; do not decode/re-encode the section."""
    import edge_tts

    output_path.parent.mkdir(parents=True, exist_ok=True)
    partial = output_path.with_suffix(".partial.mp3")
    written = 0
    communicate = edge_tts.Communicate(
        text,
        voice=voice,
        rate=f"{rate:+d}%",
        pitch=f"{pitch:+d}Hz",
        volume=f"{volume:+d}%",
    )
    try:
        with partial.open("wb") as handle:
            async for event in communicate.stream():
                if stopped():
                    raise RuntimeError("Generation cancelled by user.")
                if event.get("type") == "audio":
                    chunk = event.get("data", b"")
                    written += len(chunk)
                    if written > 128 * 1024 * 1024:
                        raise RuntimeError("A section exceeded the 128 MB safety limit.")
                    handle.write(chunk)
                elif event.get("type") == "WordBoundary":
                    boundary_callback({
                        "text": event.get("text", ""),
                        "offset": event.get("offset", 0),
                        "duration": event.get("duration", 0),
                    })
        if not partial.exists() or partial.stat().st_size == 0:
            raise RuntimeError("Edge TTS returned an empty audio section.")
        os_replace(partial, output_path)
        return {
            "bytes": output_path.stat().st_size,
            "duration_ms": duration_ms(output_path),
        }
    finally:
        partial.unlink(missing_ok=True)

def os_replace(source: Path, target: Path):
    import os
    os.replace(source, target)

async def synthesize_with_retry(*args, attempts: int = 3, **kwargs):
    last_error = None
    for attempt in range(attempts):
        try:
            return await asyncio.wait_for(
                synthesize_section(*args, **kwargs),
                timeout=SYNTH_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            last_error = exc
            stopped = kwargs.get("stopped")
            if callable(stopped) and stopped():
                raise RuntimeError("Generation cancelled by user.") from exc
            if attempt + 1 < attempts:
                await asyncio.sleep(1.25 * (attempt + 1))
    raise RuntimeError(f"Section failed after {attempts} attempts: {last_error}") from last_error
