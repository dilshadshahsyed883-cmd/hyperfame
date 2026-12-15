"""Word-timed caption composition authoring for the official HyperFrames runtime."""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from hyperfame.core.transcript import parse_subtitles
from .context import project_context, service_value
from .narration import _load_payload
from .hyperframes import compose


def _word_rows(root: Path, transcript: str, workspace_service: Any = None) -> tuple[list[dict[str, Any]], bool, str | None]:
    source = Path(transcript).expanduser()
    if not source.is_absolute():
        source = root / source
    source = Path(workspace_service.resolve(str(source))) if workspace_service is not None else source.resolve(strict=True)
    try:
        source.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError("Caption transcript must be a project-local file.") from exc
    if source.suffix.lower() == ".json":
        payload = _load_payload(source)
        if payload["words"]:
            return payload["words"], False, payload.get("sourceClipId")
        cues = payload["segments"]
    else:
        cues = [{"text": cue.text, "start": cue.start, "end": cue.end}
                for cue in parse_subtitles(source)]
    words: list[dict[str, Any]] = []
    for cue in cues:
        tokens = str(cue["text"]).split()
        if not tokens:
            continue
        weights = [max(1, len(token.strip(".,!?;:")) or 1) for token in tokens]
        total = sum(weights)
        cursor = float(cue["start"])
        duration = float(cue["end"]) - cursor
        for token, weight in zip(tokens, weights):
            end = cursor + duration * weight / total
            words.append({"word": token, "start": cursor, "end": end})
            cursor = end
    return words, True, payload.get("sourceClipId") if source.suffix.lower() == ".json" else None


def create_captions(
    path: str,
    transcript: str,
    *,
    composition_id: str = "hyperfame-captions",
    style: str = "karaoke",
    words_per_group: int = 4,
    font_size: float = 54,
    bottom_margin: float = 90,
    start: float = 0.0,
    replace_existing: bool = False,
    source_clip_id: str | None = None,
    services: Any = None,
) -> dict[str, Any]:
    if style not in {"clean", "highlighted", "karaoke", "editorial"}:
        raise ValueError("Unsupported caption style.")
    if type(words_per_group) is not int or not 3 <= words_per_group <= 6:
        raise ValueError("wordsPerGroup must be between 3 and 6.")
    if not 16 <= float(font_size) <= 160:
        raise ValueError("fontSize must be between 16 and 160 pixels.")
    if not 0 <= float(bottom_margin) <= 500:
        raise ValueError("bottomMargin must be between 0 and 500 pixels.")
    root, project, _revision = project_context(path, services)
    workspace_service = service_value(services, "workspace")
    words, estimated, inferred_clip_id = _word_rows(root, transcript, workspace_service)
    source_clip_id = source_clip_id or inferred_clip_id
    host_start = float(start)
    host_duration = None
    if source_clip_id:
        clip = next((row for row in (project.get("timeline") or {}).get("clips", [])
                     if isinstance(row, dict) and (row.get("clip_id") or row.get("id")) == source_clip_id), None)
        if clip is None or clip.get("kind") != "audio":
            raise ValueError(f"sourceClipId is not an audio clip in this project: {source_clip_id}")
        source_in = float(clip.get("source_in", 0))
        rate = float(clip.get("playback_rate", 1))
        clip_duration = float(clip.get("duration", 0))
        if rate <= 0 or clip_duration <= 0:
            raise ValueError("Narration clip needs a positive duration and playback rate.")
        source_end = source_in + clip_duration * rate
        mapped = []
        for word in words:
            if float(word["end"]) <= source_in or float(word["start"]) >= source_end:
                continue
            local_start = (max(float(word["start"]), source_in) - source_in) / rate
            local_end = (min(float(word["end"]), source_end) - source_in) / rate
            mapped.append({**word, "start": local_start, "end": local_end})
        words = mapped
        host_start = float(clip.get("start", 0)) + float(start)
        host_duration = clip_duration
    if not words:
        raise ValueError("Transcript contains no usable words.")
    chunks = [words[index:index + words_per_group] for index in range(0, len(words), words_per_group)]
    caption_rows = []
    for chunk in chunks:
        cue_start = float(chunk[0]["start"])
        cue_end = float(chunk[-1]["end"])
        spans = []
        for word in chunk:
            text = html.escape(str(word["word"]))
            word_start = float(word["start"])
            word_duration = max(0.001, float(word["end"]) - word_start)
            spans.append(
                f'<span class="word" data-start="{word_start:.6f}" '
                f'data-duration="{word_duration:.6f}">{text}</span>'
            )
        caption_rows.append(
            f'<div class="caption" data-start="{cue_start:.6f}" '
            f'data-duration="{max(0.001, cue_end - cue_start):.6f}">'
            + " ".join(spans) + "</div>"
        )
    emphasis = "text-shadow:0 2px 12px rgba(0,0,0,.7);" if style != "clean" else ""
    highlighted = ".word{display:inline-block;padding:0 .04em}.word[data-active=true]{color:#ffe36e}" if style in {"highlighted", "karaoke"} else ".word{display:inline-block}"
    if style == "editorial":
        emphasis += "letter-spacing:.015em;text-transform:none;"
    source_html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<style>
html,body{{margin:0;width:100%;height:100%;background:transparent;overflow:hidden}}
#root{{position:relative;width:1920px;height:1080px;background:transparent}}
.caption{{position:absolute;left:8%;right:8%;bottom:{float(bottom_margin):.1f}px;text-align:center;
font-family:Arial,sans-serif;font-size:{float(font_size):.1f}px;font-weight:700;color:#fff;
line-height:1.22;{emphasis}}}
{highlighted}
</style></head><body>
<template><div id="root" data-composition-id="{html.escape(composition_id, quote=True)}"
data-width="1920" data-height="1080" data-duration="{max(float(row['end']) for row in words):.6f}">
{''.join(caption_rows)}
</div></template></body></html>"""
    result = compose(
        str(root), composition_id, source_html, start=host_start,
        duration=host_duration or max(float(row["end"]) for row in words),
        replace_existing=replace_existing, services=services,
    )
    return {
        **result,
        "transcript": str((root / transcript).resolve()) if not Path(transcript).is_absolute() else str(Path(transcript).resolve()),
        "sourceClipId": source_clip_id,
        "timelineStart": host_start,
        "wordCount": len(words),
        "captionGroupCount": len(chunks),
        "style": style,
        "wordTimingEstimated": estimated,
        "timingNote": "Word timings were estimated within subtitle cue boundaries." if estimated else "Supplied word-level timings were preserved.",
    }
