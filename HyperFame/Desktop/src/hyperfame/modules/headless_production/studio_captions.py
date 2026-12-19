"""Generate editable Studio captions from the selected audible timeline sources."""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import math
import re
import tempfile
from uuid import uuid4

from hyperfame.core.timeline import TimelineClip, TimelineDocument
from hyperfame.core.timeline_ops import add_track
from .audio_adjustments import _role
from .canvas_presets import is_companion


def caption_sources(project, options):
    timeline = TimelineDocument.from_dict(project["timeline"])
    tracks = {t.track_id: t for t in timeline.tracks}
    assets = {a.get("asset_id", a.get("id")): a for a in project.get("assets", [])}
    result = []
    for clip in sorted(timeline.clips, key=lambda c: c.start):
        track = tracks[clip.track_id]
        asset = assets.get(clip.asset_id, {})
        role = _role(clip, track, asset)
        native = clip.properties.get("concat_native_clip", {})
        if (role not in {"narration", "supporting"} or not options.get(role)
                or not track.visible or track.muted or not clip.volume
                or clip.properties.get("muted") or native.get("muted") or is_companion(clip)):
            continue
        result.append((clip, asset, role))
    return result


def _source_path(root, asset):
    for key in ("path", "relative_path", "original_path"):
        if asset.get(key):
            path = Path(root) / Path(asset[key]).expanduser()
            if path.is_file():
                return path
    raise FileNotFoundError(f"Caption source is missing: {asset.get('filename', asset.get('asset_id', 'unknown'))}")


def word_cues(words, clip, group_size, fps):
    """Map trim-local Groq word times back to the timeline, accounting for speed."""
    if not 3 <= group_size <= 6:
        raise ValueError("Caption groups must contain 3–6 words.")
    groups, current = [], []
    limit = clip.duration * clip.playback_rate
    for word in sorted(words, key=lambda w: w["start"]):
        if word["start"] >= limit:
            continue
        if current and (len(current) >= group_size or word["start"] - current[-1]["end"] > .55):
            groups.append(current)
            current = []
        current.append(word)
    if current:
        groups.append(current)
    previous_end = clip.start
    for index, group in enumerate(groups):
        start = max(previous_end, clip.start + max(0, group[0]["start"]) / clip.playback_rate)
        end = min(clip.end, clip.start + max(w["end"] for w in group) / clip.playback_rate)
        next_start = (clip.start + groups[index + 1][0]["start"] / clip.playback_rate
                      if index + 1 < len(groups) else clip.end)
        if next_start > start:
            end = min(end, next_start)
        if end - start < 1 / fps:
            # Keep extremely short spoken groups visible rather than dropping words.
            end = min(clip.end, start + 1 / fps)
        if end <= start:
            raise ValueError("Word timestamps overlap beyond the clip playback window.")
        yield start, end, " ".join(w["word"].strip() for w in group)
        previous_end = end


def _extract_audio_chunk(*args):
    from hyperfame.modules.ai_video_studio.engines.groq_transcriber import _extract_audio_chunk as extract
    return extract(*args)


def transcribe_audio_file(*args, **kwargs):
    from hyperfame.modules.ai_video_studio.engines.groq_transcriber import transcribe_audio_file as transcribe
    return transcribe(*args, **kwargs)


def _project_file(root, relative):
    """Resolve only ordinary project-relative files, never an escaped cache path."""
    if not isinstance(relative, str) or not relative:
        return None
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        return None
    candidate = root / path
    try:
        if candidate.is_symlink() or not candidate.is_file():
            return None
        resolved = candidate.resolve()
        return resolved if resolved.is_relative_to(root) else None
    except OSError:
        return None


def _section_manifest(root):
    path = _project_file(root, "Narration/narration_sections.json")
    if path:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(manifest, dict) and isinstance(manifest.get("sections"), list):
                return manifest
        except (OSError, ValueError):
            pass
    return {}


def _cached_section_words(root, section):
    """Accept only source-local, validated word timings for the exact section audio."""
    sid = section.get("section_id")
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", sid) or sid in {".", ".."}:
        return None
    audio = _project_file(root, section.get("audio_file"))
    # Prefer the manifest's reference; recover an existing canonical JSON even
    # if transcription was interrupted before the manifest was updated.
    target = _project_file(root, section.get("transcript_file")) or _project_file(root, f"Analysis/Sections/{sid}.json")
    if not audio or not target:
        return None
    try:
        duration = float(section["duration_ms"]) / 1000
        if not math.isfinite(duration) or duration <= 0:
            return None
        payload = json.loads(target.read_text(encoding="utf-8-sig"))
        if (payload.get("section_id") != sid or payload.get("timestamp_origin") != "section_audio_start"
                or payload.get("time_unit") != "seconds"
                or _project_file(root, payload.get("audio_file")) != audio):
            return None
        with audio.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != payload.get("audio_sha256") or digest != section.get("audio_sha256"):
            return None
        from hyperfame.modules.ai_video_studio.engines.groq_transcriber import validate_timestamps
        _, words = validate_timestamps(payload, duration)
        return words
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _section_ranges(root, manifest, source, clip):
    """Return (section, source offset, source start, source end) for this trim.

    Section files have offset zero; assembled narration uses the exact measured
    audio offsets from Edge TTS, including any inserted gaps.
    """
    start, end = clip.source_in, clip.source_in + clip.duration * clip.playback_rate
    sections = [s for s in manifest.get("sections", []) if isinstance(s, dict)]
    for section in sections:
        if _project_file(root, section.get("audio_file")) == source:
            return [(section, 0., start, end)]
    if manifest.get("status") != "completed" or _project_file(root, manifest.get("assembled_audio")) != source:
        return None
    ranges = []
    previous_end = 0.
    try:
        for section in sections:
            offset, finish = float(section["timeline_start"]), float(section["timeline_end"])
            if not (math.isfinite(offset) and math.isfinite(finish) and previous_end <= offset < finish):
                return None
            previous_end = finish
            left, right = max(start, offset), min(end, finish)
            if right > left:
                ranges.append((section, offset, left, right))
    except (KeyError, ValueError, TypeError):
        return None
    return ranges if sections else None


def _trim_words(words, offset, start, end, clip_start):
    """Transform section-local or extracted-chunk words into clip-trim-local seconds."""
    result = []
    for word in words:
        left, right = max(start, offset + word["start"]), min(end, offset + word["end"])
        if right > left:
            result.append({**word, "start": left - clip_start, "end": right - clip_start})
    return result


def _caption_words(root, manifest, source, clip, role, options, key, audio, cache, cancel_event):
    start, end = clip.source_in, clip.source_in + clip.duration * clip.playback_rate
    ranges = _section_ranges(root, manifest, source, clip) if role == "narration" else None
    if ranges is None:
        ranges = [(None, start, start, end)]
    words = []
    for section, offset, left, right in ranges:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Caption generation cancelled.")
        cached = None
        if section is not None:
            sid = section.get("section_id")
            if isinstance(sid, str):
                if sid not in cache:
                    cache[sid] = _cached_section_words(root, section)
                cached = cache[sid]
        if cached is not None:
            words.extend(_trim_words(cached, offset, left, right, start))
            continue
        if not key or not key.strip():
            raise ValueError("A transcript is missing or invalid. Save a Groq API key in Settings to transcribe the missing audio.")
        # Only upload the missing part, not already transcribed sections.
        _extract_audio_chunk(source, audio, left, right - left)
        transcript = transcribe_audio_file(audio, key, model=options.get("model", "whisper-large-v3-turbo"),
                                           language=options.get("language", "en"), cancel_event=cancel_event)
        words.extend(_trim_words(transcript["words"], left, left, right, start))
        audio.unlink(missing_ok=True)
    return words


def generate_captions(root, project, options, key, *, cancel_event=None, progress=lambda *_: None):
    """Prepare a new document; never save it until the caller checks the revision."""
    sources = caption_sources(project, options)
    if not sources:
        raise ValueError("No audible narration or supporting clips match the selection.")
    group_size = int(options.get("words", 5))
    size = int(options.get("size", 50))
    if not 3 <= group_size <= 6 or not 12 <= size <= 160:
        raise ValueError("Invalid caption group size or font size.")
    result = deepcopy(project)
    timeline = TimelineDocument.from_dict(result["timeline"])
    generated = []
    root = Path(root).resolve()
    manifest = _section_manifest(root)
    cache = {}
    with tempfile.TemporaryDirectory(prefix="hyperfame-captions-") as tmp:
        for index, (clip, asset, role) in enumerate(sources, 1):
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Caption generation cancelled.")
            progress(index - 1, len(sources))
            if clip.properties.get("concat_native_clip", {}).get("speedCurve"):
                raise ValueError("Variable-speed clips need a rendered audio source before captioning.")
            audio = Path(tmp) / f"{index}.mp3"
            words = _caption_words(root, manifest, _source_path(root, asset).resolve(), clip, role,
                                   options, key, audio, cache, cancel_event)
            cues = list(word_cues(words, clip, group_size, timeline.fps))
            if not cues:
                raise ValueError(f"No timed speech found in {clip.label or clip.clip_id}.")
            generated.extend((clip.clip_id, role, cue) for cue in cues)
            audio.unlink(missing_ok=True)
            progress(index, len(sources))
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Caption generation cancelled.")
    # Replace only our generated captions for the selected source IDs; other
    # generated scopes and manually authored captions are left untouched.
    ids = {clip.clip_id for clip, _, _ in sources}
    locked = {track.track_id for track in timeline.tracks if track.locked}
    if any(c.track_id in locked and c.properties.get("generated_by") == "studio_captions" and c.properties.get("caption_source_clip_id") in ids for c in timeline.clips):
        raise ValueError("Unlock the existing generated caption track before regenerating.")
    timeline.clips = [c for c in timeline.clips if not (c.properties.get("generated_by") == "studio_captions" and c.properties.get("caption_source_clip_id") in ids)]
    height = float(result.get("settings", {}).get("height", 1080) or 1080)
    # Size follows the established 1080p baseline, proportionally at other resolutions.
    style = {"fontFamily": "Hanken Grotesk", "fontSize": size / 1080,
             "fontSizePx": size * height / 1080, "fontWeight": 600,
             "color": "#ffffff", "strokeColor": "#000000", "strokeWidth": .003,
             "shadow": True, "opacity": 1.0, "position": "bottom"}
    lanes = {}
    for source, role, (start, end, content) in generated:
        if role not in lanes:
            name = "Studio Captions — " + ("Narration" if role == "narration" else "Supporting Clips")
            track = next((t for t in timeline.tracks if t.kind == "text" and t.name == name
                          and not t.locked and t.visible), None)
            lanes[role] = track or add_track(timeline, name, kind="text")
        ident = str(uuid4())
        timeline.clips.append(TimelineClip(f"text:{ident}", lanes[role].track_id,
            start, end - start, kind="text", clip_id=ident, label=content,
            properties={"text": content, "caption": True, "style": dict(style), "offsetY": .35,
                        "generated_by": "studio_captions", "caption_source_clip_id": source, "caption_cue": True,
                        "concat_native_clip": {"offsetY": .35, "text": {**{k: v for k, v in style.items() if k not in {"position", "fontSizePx"}}, "content": content}}}))
    result["timeline"] = timeline.to_dict()
    result.setdefault("metadata", {})["studio_caption_settings"] = dict(options)
    return result, len(generated)
