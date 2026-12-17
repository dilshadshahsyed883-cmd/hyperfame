"""Caption import/export, GPU request handoff and custom caption presets."""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

from hyperfame.core.settings import application_data_dir
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack

from .catalog import build_catalogue, resolve_gpu_font_family
from .service import (CreativeAssetError, _commit, _open_project, _timeline, _track,
                      add_font_to_project, add_user_font_to_project, list_user_fonts)


_TIMESTAMP = re.compile(r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[,.](\d{1,3})")
_RANGE = re.compile(r"^\s*(\S+)\s+-->\s+(\S+)(?:\s+.*)?$")
_GPU_STYLE_FIELDS = {
    "fontFamily", "fontSize", "fontWeight", "color", "strokeColor",
    "strokeWidth", "shadow", "opacity", "background", "backgroundRadius",
    "backgroundPaddingX", "backgroundPaddingY", "backgroundFit",
    "decoration", "backdrop", "karaoke", "karaokeColor",
    "karaokeBackground", "maxWidth", "maxHeight", "lineHeight",
    "wordSpacing", "maxLines",
}

GPU_ASR_MODELS = ("tiny", "base", "small", "medium", "large-v3", "turbo")


def _timestamp_ms(value: str) -> int:
    match = _TIMESTAMP.fullmatch(value.strip())
    if not match:
        raise CreativeAssetError(f"Invalid subtitle timestamp: {value!r}")
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    millis = int(match.group(4).ljust(3, "0"))
    if minutes >= 60 or seconds >= 60:
        raise CreativeAssetError(f"Out-of-range subtitle timestamp: {value!r}")
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def parse_srt_text(source: str) -> list[dict[str, Any]]:
    """Parse SRT text into ordered millisecond cues; never infer word timing."""
    if not isinstance(source, str):
        raise CreativeAssetError("SRT content must be text.")
    normalized = source.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    cues = []
    seen = set()
    for block in re.split(r"\n[^\S\n]*\n+", normalized) if normalized else ():
        lines = block.strip().split("\n")
        if len(lines) < 3 or not re.fullmatch(r"\d+", lines[0].strip()):
            raise CreativeAssetError("Invalid SRT cue header or missing caption text.")
        index = int(lines[0].strip())
        if index < 1 or index in seen:
            raise CreativeAssetError(f"Invalid or duplicate SRT cue number: {index}")
        match = _RANGE.fullmatch(lines[1].strip())
        if match is None:
            raise CreativeAssetError(f"Invalid SRT timestamp range in cue {index}.")
        start_ms = _timestamp_ms(match.group(1))
        end_ms = _timestamp_ms(match.group(2))
        text = "\n".join(line.rstrip() for line in lines[2:]).strip()
        if end_ms <= start_ms or not text:
            raise CreativeAssetError(f"SRT cue {index} needs text and an increasing time range.")
        cues.append({"index": index, "start_ms": start_ms, "end_ms": end_ms, "text": text, "words": []})
        seen.add(index)
    cues.sort(key=lambda item: (item["start_ms"], item["index"]))
    if any(right["start_ms"] < left["start_ms"] for left, right in zip(cues, cues[1:])):
        raise CreativeAssetError("SRT cues must be ordered by start time.")
    return cues


def parse_srt_file(path: str | Path) -> list[dict[str, Any]]:
    file_path = Path(path).expanduser()
    try:
        return parse_srt_text(file_path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise CreativeAssetError(f"Unable to read SRT file: {exc}") from exc


def _format_timestamp(milliseconds: int) -> str:
    value = max(0, int(milliseconds))
    hours, remainder = divmod(value, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def export_srt_text(cues: list[dict[str, Any]]) -> str:
    rows = []
    ordered = sorted(cues, key=lambda item: (int(item["start_ms"]), int(item.get("index", 0))))
    for index, cue in enumerate(ordered, 1):
        start = int(cue["start_ms"])
        end = int(cue["end_ms"])
        text = str(cue["text"]).strip()
        if start < 0 or end <= start or not text:
            raise CreativeAssetError("Cannot export an invalid caption cue.")
        rows.append(f"{index}\n{_format_timestamp(start)} --> {_format_timestamp(end)}\n{text}")
    return "\n\n".join(rows) + ("\n" if rows else "")


def _parse_toml(raw: str) -> dict[str, Any]:
    try:
        import tomllib
        return tomllib.loads(raw)
    except ImportError:
        current: dict[str, Any] = {}
        result: dict[str, Any] = {}
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                current = result.setdefault(line[1:-1], {})
                continue
            if "=" not in line:
                continue
            key, value = (part.strip() for part in line.split("=", 1))
            if value.lower() in ("true", "false"):
                parsed: Any = value.lower() == "true"
            elif value.startswith('"') and value.endswith('"'):
                parsed = json.loads(value)
            else:
                try:
                    parsed = float(value)
                    if parsed.is_integer():
                        parsed = int(parsed)
                except ValueError:
                    parsed = value
            current[key] = parsed
        return result


def _default_text_style() -> dict[str, Any]:
    return {
        "content": "Your text", "fontFamily": "Cabinet Grotesk", "fontSize": 0.09,
        "fontWeight": 700.0, "italic": False, "color": "#ffffff",
        "karaoke": False, "karaokeColor": "", "karaokeBackground": "",
        "karaokeWords": [], "karaokeWord": None, "align": "center",
        "opacity": 1.0, "strokeWidth": 0.0, "strokeColor": "#000000",
        "shadow": True, "background": "", "backgroundRadius": 0.0135,
        "backgroundPaddingX": 0.0315, "backgroundPaddingY": 0.018,
        "lineHeight": 1.2, "tracking": 0.0, "wordSpacing": 0.0,
        "maxLines": 0, "maxWidth": 0.0, "maxHeight": 0.0,
        "backgroundFit": True, "decoration": None, "backdrop": None,
    }


def builtin_caption_preset(preset_id: str) -> dict[str, Any]:
    catalogue = build_catalogue()
    preset = next((item for item in catalogue["caption_presets"] if item["id"] == preset_id), None)
    if preset is None:
        raise CreativeAssetError(f"Unknown built-in GPU caption preset: {preset_id}")
    raw = _parse_toml(preset["raw"])
    style = _default_text_style()
    source_style = raw.get("style", {})
    if not isinstance(source_style, dict):
        raise CreativeAssetError(f"Caption preset style is malformed: {preset_id}")
    style.update(source_style)
    resolved_family = resolve_gpu_font_family(style.get("fontFamily", "Cabinet Grotesk"))
    if resolved_family is None:
        raise CreativeAssetError(f"Caption preset uses an unsupported custom font family: {style.get('fontFamily')}")
    style["fontFamily"] = resolved_family
    style["content"] = str(style.get("content") or raw.get("sample") or preset["name"])
    style["karaokeWords"] = []
    style["karaokeWord"] = None
    style["backgroundFit"] = True
    position = {
        "anchor": "bottom-center",
        "offsetX": 0.0,
        "offsetY": float(raw.get("offsetY", 0.35)),
        "safeMargin": 0.08,
    }
    transform = raw.get("transform", {})
    if not isinstance(transform, dict):
        transform = {}
    position["offsetX"] = float(transform.get("offsetX", raw.get("offsetX", 0.0)))
    position["offsetY"] = float(transform.get("offsetY", raw.get("offsetY", 0.35)))
    keyframes = raw.get("keys", raw.get("keyframes", []))
    if not isinstance(keyframes, list):
        raise CreativeAssetError(f"Caption preset keyframes are malformed: {preset_id}")
    return {
        "id": preset_id, "name": preset["name"], "style": style,
        "position": position, "keyframes": keyframes,
        "sample": str(raw.get("sample") or preset["name"]),
    }


def _custom_store_path() -> Path:
    return application_data_dir() / "creative-assets" / "caption-presets-v1.json"


def _read_custom_store() -> dict[str, Any]:
    path = _custom_store_path()
    if not path.is_file():
        return {"version": 1, "presets": []}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CreativeAssetError(f"Unable to read custom caption preset library: {exc}") from exc
    if not isinstance(value, dict) or value.get("version") != 1 or not isinstance(value.get("presets"), list):
        raise CreativeAssetError("Custom caption preset library has an unsupported format.")
    return value


def _write_custom_store(value: dict[str, Any]) -> None:
    path = _custom_store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    descriptor, temporary = tempfile.mkstemp(prefix="caption-presets-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _validate_preset_name(value: str) -> str:
    name = str(value).strip()
    if not name or len(name) > 80 or any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise CreativeAssetError("Caption preset name must contain 1–80 printable characters.")
    return name


def _validate_custom_preset(preset: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(preset, dict):
        raise CreativeAssetError("Custom caption preset must be an object.")
    style = preset.get("style", {})
    transform = preset.get("transform", {})
    keyframes = preset.get("keyframes", [])
    if not isinstance(style, dict) or not isinstance(transform, dict) or not isinstance(keyframes, list):
        raise CreativeAssetError("Caption preset style, transform and keyframes have invalid types.")
    if len(keyframes) > 2048:
        raise CreativeAssetError("Caption preset supports at most 2048 keyframes.")
    word_group = preset.get("word_group")
    if word_group is not None and (
        not isinstance(word_group, dict) or set(word_group) != {"min", "max"}
        or type(word_group["min"]) is not int or type(word_group["max"]) is not int
        or not 1 <= word_group["min"] <= word_group["max"] <= 20
    ):
        raise CreativeAssetError("Caption preset word grouping must satisfy 1 <= min <= max <= 20.")
    try:
        json.dumps({
            "style": style, "transform": transform,
            "keyframes": keyframes, "word_group": word_group,
        }, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise CreativeAssetError(f"Caption preset contains invalid data: {exc}") from exc
    return {
        "style": deepcopy(style), "transform": deepcopy(transform),
        "keyframes": deepcopy(keyframes),
        "word_group": deepcopy(preset.get("word_group")),
    }


class CaptionPresetStore:
    """Separate user-owned caption preset library, capped at 256 entries."""

    LIMIT = 256
    PREFIX = "custom-caption."

    def list(self) -> list[dict[str, Any]]:
        return deepcopy(_read_custom_store()["presets"])

    def save(self, name: str, preset: dict[str, Any]) -> dict[str, Any]:
        store = _read_custom_store()
        if len(store["presets"]) >= self.LIMIT:
            raise CreativeAssetError("Custom caption preset limit reached (256).")
        record = {
            "id": self.PREFIX + uuid.uuid4().hex,
            "name": _validate_preset_name(name),
            **_validate_custom_preset(preset),
        }
        store["presets"].append(record)
        _write_custom_store(store)
        return deepcopy(record)

    def update(self, preset_id: str, preset: dict[str, Any]) -> dict[str, Any]:
        store = _read_custom_store()
        for index, current in enumerate(store["presets"]):
            if current.get("id") == preset_id:
                updated = {
                    "id": preset_id, "name": current["name"],
                    **_validate_custom_preset(preset),
                }
                store["presets"][index] = updated
                _write_custom_store(store)
                return deepcopy(updated)
        raise CreativeAssetError(f"Custom caption preset not found: {preset_id}")

    def rename(self, preset_id: str, name: str) -> dict[str, Any]:
        store = _read_custom_store()
        for current in store["presets"]:
            if current.get("id") == preset_id:
                current["name"] = _validate_preset_name(name)
                _write_custom_store(store)
                return deepcopy(current)
        raise CreativeAssetError(f"Custom caption preset not found: {preset_id}")

    def delete(self, preset_id: str) -> bool:
        store = _read_custom_store()
        before = len(store["presets"])
        store["presets"] = [item for item in store["presets"] if item.get("id") != preset_id]
        if len(store["presets"]) == before:
            return False
        _write_custom_store(store)
        return True


def _new_text_clip(
    cue: dict[str, Any],
    style: dict[str, Any],
    *,
    track_id: str,
    start_offset: float,
    preset_id: str,
    words: list[dict[str, Any]] | None = None,
) -> TimelineClip:
    text_style = deepcopy(style)
    text_style["content"] = str(cue["text"])
    text_style["karaokeWords"] = words or []
    text_style["karaokeWord"] = None
    start_ms = int(cue["start_ms"])
    end_ms = int(cue["end_ms"])
    return TimelineClip(
        asset_id="text:" + uuid.uuid4().hex,
        track_id=track_id,
        start=start_offset + start_ms / 1000.0,
        duration=(end_ms - start_ms) / 1000.0,
        kind="text",
        opacity=float(text_style.get("opacity", 1.0)),
        label=str(cue["text"])[:120],
        properties={
            "text": text_style,
            "offsetX": float(cue.get("offset_x", 0.0)),
            "offsetY": float(cue.get("offset_y", 0.35)),
            "keys": deepcopy(cue.get("keys", [])),
            "caption_cue": True,
            "caption_preset_id": preset_id,
        },
    )


def apply_srt_cues(
    context,
    cues: list[dict[str, Any]],
    *,
    preset_id: str = "cuda-caption.classic-subtitle",
    track_id: str | None = None,
    start_offset: float = 0.0,
) -> list[str]:
    if not cues:
        raise CreativeAssetError("The SRT file contains no caption cues.")
    preset = builtin_caption_preset(preset_id)
    if preset["style"].get("karaoke"):
        raise CreativeAssetError("SRT has cue-level timing only. Use a non-karaoke preset or import a GPU word-timing artifact.")
    if not math.isfinite(float(start_offset)) or float(start_offset) < 0:
        raise CreativeAssetError("Caption start offset must be a finite non-negative value.")
    add_font_to_project(context, preset["style"].get("fontFamily", "Hanken Grotesk"))
    root, document = _open_project(context)
    timeline = _timeline(document)
    lane = _track(timeline, "text", "Captions", track_id)
    clips = []
    for cue in cues:
        start_ms = cue.get("start_ms")
        end_ms = cue.get("end_ms")
        text = cue.get("text")
        if type(start_ms) is not int or type(end_ms) is not int or end_ms <= start_ms or not isinstance(text, str) or not text.strip():
            raise CreativeAssetError("SRT cue data is invalid.")
        cue_with_position = dict(
            cue,
            offset_x=float(preset["position"].get("offsetX", 0.0)),
            offset_y=float(preset["position"].get("offsetY", 0.35)),
            keys=deepcopy(preset.get("keyframes", [])),
        )
        clips.append(_new_text_clip(
            cue_with_position, preset["style"], track_id=lane.track_id,
            start_offset=float(start_offset), preset_id=preset_id,
        ))
    timeline.clips.extend(clips)
    timeline.duration = max(timeline.duration, max(clip.end for clip in clips))
    metadata = document.setdefault("metadata", {})
    creative = metadata.setdefault("creative_assets", {})
    tracks = creative.setdefault("caption_tracks", [])
    tracks.append({
        "id": "caption-track-" + uuid.uuid4().hex,
        "source": "srt",
        "preset_id": preset_id,
        "clip_ids": [clip.clip_id for clip in clips],
    })
    creative.pop("gpu_caption_request", None)
    creative.pop("caption_preset", None)
    _commit(context, root, document, timeline, "Import SRT Captions")
    return [clip.clip_id for clip in clips]


def _caption_source_clip(timeline: TimelineDocument, source_clip_id: str) -> TimelineClip:
    clip = next((item for item in timeline.clips if item.clip_id == source_clip_id), None)
    if clip is None or clip.kind not in {"audio", "video"}:
        raise CreativeAssetError("GPU captions require an existing audio or video source clip.")
    return clip


def configure_gpu_caption_request(
    context,
    source_clip_id: str,
    preset_id: str,
    *,
    word_group: dict[str, int] | None = None,
    language: str | None = None,
    model: str = "small",
) -> dict[str, Any]:
    if model not in GPU_ASR_MODELS:
        raise CreativeAssetError(
            "GPU speech model must be one of: " + ", ".join(GPU_ASR_MODELS) + "."
        )
    preset = builtin_caption_preset(preset_id)
    add_font_to_project(context, preset["style"].get("fontFamily", "Hanken Grotesk"))
    root, document = _open_project(context)
    timeline = _timeline(document)
    source_clip = _caption_source_clip(timeline, source_clip_id)
    if word_group is not None:
        if (not isinstance(word_group, dict) or set(word_group) != {"min", "max"}
                or type(word_group["min"]) is not int or type(word_group["max"]) is not int
                or not 1 <= word_group["min"] <= word_group["max"] <= 20):
            raise CreativeAssetError("Word grouping must satisfy 1 <= min <= max <= 20.")
    if language is not None and (not isinstance(language, str) or len(language) > 32):
        raise CreativeAssetError("Caption language must be a short language tag or omitted.")

    style = deepcopy(preset["style"])
    style.pop("content", None)
    style.pop("karaokeWords", None)
    style.pop("karaokeWord", None)
    gpu_style = {key: value for key, value in style.items() if key in _GPU_STYLE_FIELDS}
    position = deepcopy(preset["position"])
    gpu_position = {
        "x": min(1.0, max(0.0, 0.5 + float(position.get("offsetX", 0.0)))),
        "y": min(1.0, max(0.0, 0.5 + float(position.get("offsetY", 0.35)))),
    }
    request = {
        "version": 1,
        "sourceClipId": source_clip.clip_id,
        "model": model,
        "language": language,
        "wordTimestamps": True,
        "preset": preset_id,
        "renderAfter": True,
        "style": gpu_style,
        "position": gpu_position,
    }
    saved_style = deepcopy(preset["style"])
    saved_style.pop("content", None)
    saved_style.pop("karaokeWords", None)
    saved_style.pop("karaokeWord", None)
    settings = {
        "version": 1,
        "presetId": preset_id,
        "generateOnGpu": True,
        "style": saved_style,
        "position": position,
        "sourceClipId": source_clip.clip_id,
        "model": model,
    }
    if word_group is not None:
        request["wordGroup"] = dict(word_group)
        settings["wordGroup"] = dict(word_group)
    metadata = document.setdefault("metadata", {})
    creative = metadata.setdefault("creative_assets", {})
    creative["caption_preset"] = settings
    creative["gpu_caption_request"] = request
    _commit(context, root, document, label="Configure GPU Caption Request")
    return request


def apply_gpu_caption_artifact(context, artifact: dict[str, Any]) -> list[str]:
    if not isinstance(artifact, dict) or artifact.get("version") != 1:
        raise CreativeAssetError("Unsupported GPU caption artifact version.")
    source_clip_id = artifact.get("sourceClipId")
    timeline_start_ms = artifact.get("timelineStartMs")
    preset_id = artifact.get("preset")
    cues = artifact.get("cues")
    if (not isinstance(source_clip_id, str) or type(timeline_start_ms) is not int
            or timeline_start_ms < 0 or not isinstance(cues, list) or not cues or len(cues) > 100000):
        raise CreativeAssetError("GPU caption artifact has an invalid source, start time or cue list.")
    preset = builtin_caption_preset(preset_id)
    add_font_to_project(context, preset["style"].get("fontFamily", "Hanken Grotesk"))
    root, document = _open_project(context)
    timeline = _timeline(document)
    source_clip = _caption_source_clip(timeline, source_clip_id)
    expected_start = round(source_clip.start * 1000)
    if timeline_start_ms != expected_start:
        raise CreativeAssetError("GPU caption artifact source start no longer matches the active project.")
    creative_before = document.get("metadata", {}).get("creative_assets", {})
    pending = creative_before.get("gpu_caption_request") if isinstance(creative_before, dict) else None
    if (not isinstance(pending, dict) or pending.get("sourceClipId") != source_clip_id
            or pending.get("preset") != preset_id):
        raise CreativeAssetError("GPU caption artifact does not match the pending project request.")
    lane = _track(timeline, "text", "Captions")
    clips = []
    previous_end = 0
    for index, cue in enumerate(cues, 1):
        if not isinstance(cue, dict):
            raise CreativeAssetError(f"GPU caption cue {index} is malformed.")
        start_ms, end_ms, text = cue.get("startMs"), cue.get("endMs"), cue.get("text")
        if (type(start_ms) is not int or type(end_ms) is not int
                or start_ms < previous_end or end_ms <= start_ms
                or end_ms > 86_400_000 or not isinstance(text, str)
                or not text.strip() or len(text) > 8192):
            raise CreativeAssetError(f"GPU caption cue {index} has an invalid interval or text.")
        previous_end = end_ms
        words = cue.get("words", [])
        if not isinstance(words, list) or len(words) > 4096:
            raise CreativeAssetError(f"GPU caption cue {index} has an invalid word list.")
        word_rows = []
        previous_word_end = start_ms
        for word in words:
            if not isinstance(word, dict):
                raise CreativeAssetError(f"GPU caption cue {index} has a malformed word.")
            word_start, word_end, word_text = word.get("startMs"), word.get("endMs"), word.get("text")
            if (type(word_start) is not int or type(word_end) is not int
                    or word_start < previous_word_end or word_end <= word_start
                    or word_end > end_ms or not isinstance(word_text, str)
                    or not re.fullmatch(r"\S+", word_text)):
                raise CreativeAssetError(f"GPU caption cue {index} has invalid word timing.")
            word_rows.append({
                "text": word_text,
                "startMs": word_start - start_ms,
                "endMs": word_end - start_ms,
            })
            previous_word_end = word_end
        if word_rows and " ".join(item["text"] for item in word_rows) != " ".join(text.split()):
            raise CreativeAssetError(f"GPU caption cue {index} word timings do not match its text.")
        if preset["style"].get("karaoke") and not word_rows:
            raise CreativeAssetError("The selected karaoke preset requires real GPU word timestamps.")
        cue_style = deepcopy(preset["style"])
        cue_style["content"] = text
        cue_style["karaokeWords"] = word_rows
        cue_style["karaokeWord"] = None
        clip = TimelineClip(
            asset_id="text:" + uuid.uuid4().hex,
            track_id=lane.track_id,
            start=source_clip.start + start_ms / 1000.0,
            duration=(end_ms - start_ms) / 1000.0,
            kind="text",
            opacity=float(cue_style.get("opacity", 1.0)),
            label=text[:120],
            properties={
                "text": cue_style,
                "offsetX": float(preset["position"].get("offsetX", 0.0)),
                "offsetY": float(preset["position"].get("offsetY", 0.35)),
                "keys": deepcopy(preset.get("keyframes", [])),
                "caption_cue": True,
                "caption_preset_id": preset_id,
                "caption_source_clip_id": source_clip_id,
            },
        )
        clips.append(clip)
    timeline.clips.extend(clips)
    timeline.duration = max(timeline.duration, max(clip.end for clip in clips))
    metadata = document.setdefault("metadata", {})
    creative = metadata.setdefault("creative_assets", {})
    creative.setdefault("caption_tracks", []).append({
        "id": "caption-track-" + uuid.uuid4().hex,
        "source": "gpu",
        "source_clip_id": source_clip_id,
        "preset_id": preset_id,
        "clip_ids": [clip.clip_id for clip in clips],
    })
    creative.pop("gpu_caption_request", None)
    _commit(context, root, document, timeline, "Apply GPU Captions")
    return [clip.clip_id for clip in clips]


def export_project_srt(context, clip_ids: list[str] | None = None) -> str:
    if context is None or not getattr(context, "is_open", False):
        raise CreativeAssetError("Open a HyperFame project first.")
    timeline = _timeline(context.document)
    wanted = set(clip_ids or [])
    cues = []
    for clip in timeline.clips:
        if wanted and clip.clip_id not in wanted:
            continue
        properties = clip.properties or {}
        if clip.kind != "text" or not properties.get("caption_cue"):
            continue
        style = properties.get("text", {})
        text = style.get("content", "") if isinstance(style, dict) else ""
        cues.append({
            "start_ms": round(clip.start * 1000),
            "end_ms": round(clip.end * 1000),
            "text": str(text),
            "index": len(cues) + 1,
        })
    if not cues:
        raise CreativeAssetError("The project has no editable caption cues to export.")
    return export_srt_text(cues)


def export_word_timings_json(context, clip_ids: list[str] | None = None) -> str:
    if context is None or not getattr(context, "is_open", False):
        raise CreativeAssetError("Open a HyperFame project first.")
    timeline = _timeline(context.document)
    wanted = set(clip_ids or [])
    cues = []
    for clip in timeline.clips:
        if wanted and clip.clip_id not in wanted:
            continue
        properties = clip.properties or {}
        if clip.kind != "text" or not properties.get("caption_cue"):
            continue
        style = properties.get("text", {})
        if not isinstance(style, dict):
            continue
        words = style.get("karaokeWords", [])
        cues.append({
            "clip_id": clip.clip_id,
            "start_ms": round(clip.start * 1000),
            "end_ms": round(clip.end * 1000),
            "text": str(style.get("content", "")),
            "words": words if isinstance(words, list) else [],
        })
    return json.dumps({"version": 1, "cues": cues}, ensure_ascii=False, indent=2)


def add_title_clip(
    context,
    text: str,
    preset_id: str,
    *,
    start: float = 0.0,
    duration: float = 5.0,
    track_id: str | None = None,
) -> str:
    """Create an editable native text clip from a shipped text preset."""
    if not isinstance(text, str) or not text.strip() or len(text) > 8192:
        raise CreativeAssetError("Title text must contain 1–8192 characters.")
    catalogue = build_catalogue()
    preset = next((item for item in catalogue["text_presets"] if item["id"] == preset_id), None)
    if preset is None:
        raise CreativeAssetError(f"Unknown text preset: {preset_id}")
    raw = _parse_toml(preset["raw"])
    style = _default_text_style()
    source_style = raw.get("style", {})
    if not isinstance(source_style, dict):
        raise CreativeAssetError(f"Text preset style is malformed: {preset_id}")
    style.update(source_style)
    resolved_family = resolve_gpu_font_family(style.get("fontFamily", "Cabinet Grotesk"))
    if resolved_family is None:
        raise CreativeAssetError(f"Text preset uses an unsupported custom font family: {style.get('fontFamily')}")
    style["fontFamily"] = resolved_family
    style["content"] = text.strip()
    style["karaokeWords"] = []
    style["karaokeWord"] = None
    style["backgroundFit"] = True
    add_font_to_project(context, style.get("fontFamily", "Hanken Grotesk"))
    root, document = _open_project(context)
    timeline = _timeline(document)
    lane = _track(timeline, "text", "Titles", track_id)
    clip_start = float(start)
    clip_duration = float(duration)
    if not math.isfinite(clip_start) or clip_start < 0 or not math.isfinite(clip_duration) or clip_duration <= 0:
        raise CreativeAssetError("Title clip start and duration must be valid positive timeline values.")
    clip = TimelineClip(
        asset_id="text:" + uuid.uuid4().hex,
        track_id=lane.track_id,
        start=clip_start,
        duration=clip_duration,
        kind="text",
        opacity=float(style.get("opacity", 1.0)),
        label=text[:120],
        properties={
            "text": style,
            "offsetX": float(raw.get("transform", {}).get("offsetX", raw.get("offsetX", 0.0))),
            "offsetY": float(raw.get("transform", {}).get("offsetY", raw.get("offsetY", 0.0))),
            "scale": float(raw.get("transform", {}).get("scale", raw.get("scale", 1.0))),
            "rotation": float(raw.get("transform", {}).get("rotation", raw.get("rotation", 0.0))),
            "keys": raw.get("keys", raw.get("keyframes", [])),
            "caption_preset_id": preset_id,
        },
    )
    timeline.clips.append(clip)
    timeline.duration = max(timeline.duration, clip.end)
    _commit(context, root, document, timeline, "Add Title Clip")
    return clip.clip_id


def apply_builtin_caption_preset(context, preset_id: str, clip_ids: list[str]) -> list[str]:
    """Apply a shipped caption style to selected text clips in one undoable edit."""
    if not clip_ids:
        raise CreativeAssetError("Select at least one text clip.")
    preset = builtin_caption_preset(preset_id)
    add_font_to_project(context, preset["style"].get("fontFamily", "Hanken Grotesk"))
    root, document = _open_project(context)
    timeline = _timeline(document)
    wanted = set(clip_ids)
    applied = []
    for clip in timeline.clips:
        if clip.clip_id not in wanted:
            continue
        if clip.kind != "text":
            raise CreativeAssetError(f"Clip {clip.clip_id} is not a text/caption clip.")
        properties = deepcopy(clip.properties or {})
        current = properties.get("text", {})
        if not isinstance(current, dict):
            raise CreativeAssetError(f"Text clip {clip.clip_id} has invalid TextStyle data.")
        words = current.get("karaokeWords", [])
        if preset["style"].get("karaoke") and not words:
            raise CreativeAssetError(
                "This karaoke style needs real word timestamps. Generate GPU captions first."
            )
        style = deepcopy(preset["style"])
        style["content"] = current.get("content", clip.label)
        style["karaokeWords"] = words
        style["karaokeWord"] = current.get("karaokeWord")
        properties["text"] = style
        properties["offsetX"] = float(preset["position"].get("offsetX", 0.0))
        properties["offsetX"] = float(preset["position"].get("offsetX", 0.0))
        properties["offsetY"] = float(preset["position"].get("offsetY", 0.35))
        properties["keys"] = deepcopy(preset.get("keyframes", []))
        properties["caption_preset_id"] = preset_id
        clip.opacity = float(style.get("opacity", clip.opacity))
        clip.properties = properties
        applied.append(clip.clip_id)
    if set(applied) != wanted:
        raise CreativeAssetError("Some selected IDs are not text/caption clips.")
    _commit(context, root, document, timeline, "Apply Built-in Caption Preset")
    return applied


def capture_caption_preset_from_clip(context, clip_id: str, name: str, *, word_group: dict[str, int] | None = None) -> dict[str, Any]:
    """Capture editable style, transform and keyframes from any native text clip."""
    if context is None or not getattr(context, "is_open", False):
        raise CreativeAssetError("Open a HyperFame project first.")
    timeline = _timeline(context.document)
    clip = next((item for item in timeline.clips if item.clip_id == clip_id), None)
    if clip is None or clip.kind != "text":
        raise CreativeAssetError("Choose an existing caption or independent text clip.")
    properties = clip.properties or {}
    style = properties.get("text", {})
    if not isinstance(style, dict):
        raise CreativeAssetError("Selected text clip has no editable native TextStyle.")
    saved_style = deepcopy(style)
    saved_style.pop("content", None)
    saved_style.pop("karaokeWords", None)
    saved_style.pop("karaokeWord", None)
    transform = {
        "offsetX": float(properties.get("offsetX", 0.0)),
        "offsetY": float(properties.get("offsetY", 0.0)),
        "scale": float(properties.get("scale", 1.0)),
        "rotation": float(properties.get("rotation", 0.0)),
        "opacity": float(clip.opacity),
    }
    keyframes = properties.get("keys", properties.get("keyframes", []))
    if not isinstance(keyframes, list):
        raise CreativeAssetError("Selected text clip has invalid keyframe data.")
    return CaptionPresetStore().save(
        name, {
            "style": saved_style, "transform": transform,
            "keyframes": keyframes, "word_group": word_group,
        }
    )


def apply_custom_caption_preset(context, preset_id: str, clip_ids: list[str]) -> list[str]:
    """Apply a saved style and transform to selected independent text/caption clips."""
    if not clip_ids:
        raise CreativeAssetError("Select at least one text clip.")
    preset = next((item for item in CaptionPresetStore().list() if item.get("id") == preset_id), None)
    if preset is None:
        raise CreativeAssetError(f"Custom caption preset not found: {preset_id}")
    font_family = preset.get("style", {}).get("fontFamily", "Hanken Grotesk")
    resolved_family = resolve_gpu_font_family(font_family)
    if resolved_family is not None:
        add_font_to_project(context, resolved_family)
    else:
        user_font = next((item for item in list_user_fonts() if item["family"] == font_family), None)
        if user_font is None:
            raise CreativeAssetError(
                f"Custom caption font '{font_family}' is not installed in the local font library."
            )
        add_user_font_to_project(context, user_font["id"])
        resolved_family = font_family
    root, document = _open_project(context)
    timeline = _timeline(document)
    wanted = set(clip_ids)
    applied = []
    for clip in timeline.clips:
        if clip.clip_id not in wanted:
            continue
        if clip.kind != "text":
            raise CreativeAssetError(f"Clip {clip.clip_id} is not a text/caption clip.")
        properties = deepcopy(clip.properties or {})
        current = properties.get("text", {})
        if not isinstance(current, dict):
            raise CreativeAssetError(f"Text clip {clip.clip_id} has invalid style data.")
        if preset["style"].get("karaoke") and not current.get("karaokeWords"):
            raise CreativeAssetError(
                f"Text clip {clip.clip_id} has no word timestamps required by this karaoke preset."
            )
        next_style = deepcopy(preset["style"])
        next_style["fontFamily"] = resolved_family
        next_style["content"] = current.get("content", clip.label)
        next_style["karaokeWords"] = current.get("karaokeWords", [])
        next_style["karaokeWord"] = current.get("karaokeWord")
        properties["text"] = next_style
        transform = preset.get("transform", {})
        for key in ("offsetX", "offsetY", "scale", "rotation"):
            if key in transform:
                properties[key] = float(transform[key])
        if "opacity" in transform:
            clip.opacity = float(transform["opacity"])
        properties["keys"] = deepcopy(preset.get("keyframes", []))
        properties["caption_preset_id"] = preset_id
        clip.properties = properties
        applied.append(clip.clip_id)
    if set(applied) != wanted:
        missing = wanted - set(applied)
        raise CreativeAssetError("Some selected IDs are not text clips: " + ", ".join(sorted(missing)))
    _commit(context, root, document, timeline, "Apply Custom Caption Preset")
    return applied


def update_custom_caption_preset_from_clip(
    context, preset_id: str, clip_id: str,
) -> dict[str, Any]:
    """Replace a saved custom preset with the current style of a text clip."""
    if context is None or not getattr(context, "is_open", False):
        raise CreativeAssetError("Open a HyperFame project first.")
    timeline = _timeline(context.document)
    clip = next((item for item in timeline.clips if item.clip_id == clip_id), None)
    if clip is None or clip.kind != "text":
        raise CreativeAssetError("Choose an existing caption or independent text clip.")
    properties = clip.properties or {}
    style = properties.get("text", {})
    if not isinstance(style, dict):
        raise CreativeAssetError("Selected text clip has no editable native TextStyle.")
    saved_style = deepcopy(style)
    saved_style.pop("content", None)
    saved_style.pop("karaokeWords", None)
    saved_style.pop("karaokeWord", None)
    transform = {
        "offsetX": float(properties.get("offsetX", 0.0)),
        "offsetY": float(properties.get("offsetY", 0.0)),
        "scale": float(properties.get("scale", 1.0)),
        "rotation": float(properties.get("rotation", 0.0)),
        "opacity": float(clip.opacity),
    }
    keyframes = properties.get("keyframes", [])
    if not isinstance(keyframes, list):
        raise CreativeAssetError("Selected text clip has invalid keyframe data.")
    existing = next(
        (item for item in CaptionPresetStore().list() if item.get("id") == preset_id), None
    )
    if existing is None:
        raise CreativeAssetError(f"Custom caption preset not found: {preset_id}")
    return CaptionPresetStore().update(
        preset_id, {
            "style": saved_style, "transform": transform,
            "keyframes": keyframes, "word_group": existing.get("word_group"),
        }
    )
