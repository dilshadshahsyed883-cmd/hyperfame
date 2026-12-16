"""Translate HyperFame's renderer-neutral project into native Concat JSON.

This adapter is intentionally fail-closed. It does not implement a renderer or
invent a second project format; the original Concat GPU validator remains the
authority for native render semantics.
"""
from __future__ import annotations

import json
import math
from copy import deepcopy
from pathlib import Path
from typing import Any

from hyperfame.core.keyframes import normalize_keyframes
from hyperfame.core.timeline import TimelineDocument, TimelineError
from hyperfame.modules.creative_assets.catalog import AssetSourceUnavailable, build_catalogue, resolve_gpu_font_family
from hyperfame.modules.creative_assets.transition_sfx import attach_render_projection


class GPUCompatibilityError(ValueError):
    """The active HyperFame project cannot be represented by the GPU contract."""


_NATIVE_CLIP_FIELDS = {
    "background", "blend", "canvasViewportV1", "crop", "fadeIn", "fadeOut",
    "filters", "flipH", "flipV", "generatedMotionV1", "keys", "mask", "muted",
    "offsetX", "offsetY", "preservePitch", "rotation", "scale", "shape",
    "speedCurve", "stretchX", "stretchY", "text", "transitionIn", "videoEffects",
}
_EDITOR_ONLY_PROPERTIES = {
    "generated_by", "cue_index", "creative_asset_id", "license", "overlay",
    "creative_color_grading", "caption_cue", "caption_preset_id",
    "caption_source_clip_id", "concat_native_clip", "concat_native_kind",
    "concat_native_media_id", "keyframes",
}


def _concat_clip_keys(
    clip_id: str,
    properties: dict[str, Any],
    duration: float,
    clip_start: float = 0.0,
) -> list[dict[str, Any]] | None:
    """Translate HyperFame keyframes into native Concat ClipKey rows.

    HyperFame stores both property-grouped normalized keys (at) and older
    flat local/absolute-time rows (time). Concat expects at as a normalized
    clip fraction and native property/ease names.
    """
    if "keyframes" not in properties:
        return None
    raw = properties.get("keyframes")
    if raw is None:
        return []

    aliases = {
        "scale": ("scale_x", "scale_y"),
        "zoom": ("scale_x", "scale_y"),
        "scaleX": ("scale_x",),
        "scaleY": ("scale_y",),
        "scale_x": ("scale_x",),
        "scale_y": ("scale_y",),
        "positionX": ("position_x",),
        "positionY": ("position_y",),
        "offsetX": ("position_x",),
        "offsetY": ("position_y",),
        "x": ("position_x",),
        "y": ("position_y",),
        "position_x": ("position_x",),
        "position_y": ("position_y",),
        "rotation": ("rotation",),
        "opacity": ("opacity",),
        "volume": ("volume",),
    }
    ease_aliases = {
        "linear": "linear",
        "in": "ease-in",
        "ease-in": "ease-in",
        "out": "ease-out",
        "ease-out": "ease-out",
        "inOut": "ease-in-out",
        "ease-in-out": "ease-in-out",
    }
    preset_beziers = {
        (0.0, 0.0, 1.0, 1.0): "linear",
        (0.42, 0.0, 1.0, 1.0): "ease-in",
        (0.0, 0.0, 0.58, 1.0): "ease-out",
        (0.42, 0.0, 0.58, 1.0): "ease-in-out",
    }
    rows: list[dict[str, Any]] = []

    def append_row(item: Any, grouped_property: str | None = None) -> None:
        if not isinstance(item, dict):
            raise GPUCompatibilityError(f"Clip {clip_id} contains an invalid keyframe row.")
        property_name = str(item.get("property") or grouped_property or "")
        targets = aliases.get(property_name)
        if targets is None:
            raise GPUCompatibilityError(
                f"Clip {clip_id} uses unsupported keyframe property '{property_name}'."
            )
        try:
            if "time" in item:
                local_time = max(0.0, float(item["time"]) - float(clip_start))
            elif "at" in item:
                at = float(item["at"])
                if not math.isfinite(at) or not 0.0 <= at <= 1.0:
                    raise ValueError("normalized keyframe position must be between 0 and 1")
                local_time = at * float(duration)
            else:
                raise ValueError("keyframe row is missing 'time' or 'at'")
            value = float(item["value"])
        except (KeyError, TypeError, ValueError) as exc:
            raise GPUCompatibilityError(f"Clip {clip_id} has an invalid keyframe: {exc}") from exc
        interpolation = item.get("interpolation", "linear")
        if interpolation not in {"linear", "hold", "ease-in", "ease-out", "ease-in-out"}:
            ease = item.get("ease")
            try:
                ease_key = tuple(round(float(part), 6) for part in ease)
            except (TypeError, ValueError):
                ease_key = ()
            if ease_key in preset_beziers:
                interpolation = preset_beziers[ease_key]
            elif isinstance(interpolation, str) and interpolation in ease_aliases:
                interpolation = ease_aliases[interpolation]
            else:
                raise GPUCompatibilityError(
                    f"Clip {clip_id} uses an easing curve not represented by the "
                    "renderer-neutral keyframe model."
                )
        for target in targets:
            rows.append({
                "time": local_time,
                "property": target,
                "value": value,
                "interpolation": interpolation,
            })

    if isinstance(raw, dict):
        for grouped_property, values in raw.items():
            if not isinstance(values, list):
                raise GPUCompatibilityError(
                    f"Clip {clip_id} keyframes for '{grouped_property}' must be a list."
                )
            for item in values:
                append_row(item, str(grouped_property))
    elif isinstance(raw, list):
        for item in raw:
            append_row(item)
    else:
        raise GPUCompatibilityError(f"Clip {clip_id} keyframes must be a list or property map.")

    try:
        frames = normalize_keyframes(rows)
    except (TypeError, ValueError) as exc:
        raise GPUCompatibilityError(f"Clip {clip_id} has invalid keyframes: {exc}") from exc
    if not frames:
        return []

    # Match the native preview's deterministic handling of duplicate keys:
    # the last authored value for a property at a given local time wins.
    deduplicated: dict[tuple[str, float], dict[str, Any]] = {}
    for frame in frames:
        deduplicated[(frame["property"], float(frame["time"]))] = frame
    frames = list(deduplicated.values())

    for frame in frames:
        if float(frame["time"]) > float(duration) + 1e-6:
            raise GPUCompatibilityError(
                f"Clip {clip_id} has a keyframe after its duration "
                f"({frame['time']}s > {duration}s)."
            )
        if frame["interpolation"] == "hold":
            raise GPUCompatibilityError(
                f"Clip {clip_id} uses hold keyframe interpolation, which the native "
                "Concat GPU contract cannot represent. Use linear or an easing preset."
            )

    scale_x = [frame for frame in frames if frame["property"] == "scale_x"]
    scale_y = [frame for frame in frames if frame["property"] == "scale_y"]
    if bool(scale_x) != bool(scale_y):
        raise GPUCompatibilityError(
            f"Clip {clip_id} has non-uniform scale keyframes. The native Concat GPU "
            "contract supports uniform scale keys only; scale_x and scale_y must match."
        )
    if scale_x and scale_y:
        signature_x = [
            (float(frame["time"]), float(frame["value"]), frame["interpolation"])
            for frame in scale_x
        ]
        signature_y = [
            (float(frame["time"]), float(frame["value"]), frame["interpolation"])
            for frame in scale_y
        ]
        if signature_x != signature_y:
            raise GPUCompatibilityError(
                f"Clip {clip_id} has non-uniform scale keyframes. The native Concat GPU "
                "contract supports uniform scale keys only; scale_x and scale_y must match."
            )

    property_map = {
        "position_x": "offsetX",
        "position_y": "offsetY",
        "rotation": "rotation",
        "opacity": "opacity",
        "volume": "volume",
    }
    ease_map = {
        "linear": "linear",
        "ease-in": "in",
        "ease-out": "out",
        "ease-in-out": "inOut",
    }
    native_keys: list[dict[str, Any]] = []
    for frame in frames:
        property_name = frame["property"]
        if property_name == "scale_y":
            # Matching X/Y curves become one native uniform-scale curve.
            continue
        native_property = "scale" if property_name == "scale_x" else property_map.get(property_name)
        if native_property is None:
            raise GPUCompatibilityError(
                f"Clip {clip_id} keyframe property '{property_name}' has no Concat mapping."
            )
        native_keys.append({
            "property": native_property,
            "at": round(float(frame["time"]) / float(duration), 6),
            "value": float(frame["value"]),
            "ease": ease_map[frame["interpolation"]],
        })
    native_keys.sort(key=lambda item: (item["property"], item["at"]))
    return native_keys

def _asset_path(root: Path, value: Any, asset_id: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise GPUCompatibilityError(f"Asset {asset_id} has no media path.")
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise GPUCompatibilityError(f"Media for asset {asset_id} is unavailable: {value}") from exc
    if not resolved.is_file():
        raise GPUCompatibilityError(f"Media for asset {asset_id} is not a file: {resolved}")
    return resolved


def build_concat_manifest(project_root: str | Path, project: dict[str, Any]) -> dict[str, Any]:
    """Build a native Concat manifest without mutating the HyperFame project."""
    root = Path(project_root).expanduser().resolve(strict=True)
    if not isinstance(project, dict):
        raise GPUCompatibilityError("HyperFame project must be a JSON object.")
    if project.get("schema_version") != 1:
        raise GPUCompatibilityError("Unsupported HyperFame project schema version.")

    settings = project.get("settings")
    if not isinstance(settings, dict):
        raise GPUCompatibilityError("Project settings are missing.")
    width = settings.get("width")
    height = settings.get("height")
    fps = settings.get("fps", 30.0)
    if (type(width) is not int or type(height) is not int
            or width != 1920 or height != 1080
            or type(fps) not in (int, float) or not math.isfinite(fps)
            or not math.isclose(float(fps), 30.0, abs_tol=1e-9)):
        raise GPUCompatibilityError(
            "The original GPU worker accepts only 1920x1080, 30 fps, SDR projects."
        )

    raw_timeline = project.get("timeline", {})
    if not isinstance(raw_timeline, dict):
        raise GPUCompatibilityError("HyperFame timeline must be an object.")
    unsupported_timeline_fields = set(raw_timeline) - {"version", "fps", "duration", "tracks", "clips"}
    if unsupported_timeline_fields:
        names = ", ".join(sorted(str(name) for name in unsupported_timeline_fields))
        raise GPUCompatibilityError(
            f"Timeline contains fields not mapped to the Concat worker: {names}."
        )
    try:
        timeline = TimelineDocument.from_dict(raw_timeline)
    except (TimelineError, TypeError, ValueError) as exc:
        raise GPUCompatibilityError(f"Invalid HyperFame timeline: {exc}") from exc
    if timeline.version != 1:
        raise GPUCompatibilityError(f"Unsupported HyperFame timeline version: {timeline.version}.")
    if not timeline.clips:
        raise GPUCompatibilityError("The active timeline contains no clips.")
    if not math.isclose(timeline.fps, float(fps), abs_tol=1e-9):
        raise GPUCompatibilityError("Project and timeline frame rates do not match.")
    last_clip_end = max(clip.end for clip in timeline.clips)
    if timeline.duration > last_clip_end + (1.0 / timeline.fps):
        raise GPUCompatibilityError(
            "The declared timeline has trailing blank duration that the current Concat adapter cannot represent."
        )

    raw_assets = project.get("assets")
    if not isinstance(raw_assets, list):
        raise GPUCompatibilityError("Project assets must be a list.")
    assets: dict[str, dict[str, Any]] = {}
    for item in raw_assets:
        if not isinstance(item, dict):
            raise GPUCompatibilityError("Invalid project asset record.")
        ident = item.get("asset_id")
        if not isinstance(ident, str) or not ident or ident in assets:
            raise GPUCompatibilityError("Project contains a missing or duplicate asset ID.")
        assets[ident] = item

    tracks = []
    track_ids = set()
    for track in sorted(timeline.tracks, key=lambda item: item.order):
        if track.track_id in track_ids:
            raise GPUCompatibilityError(f"Duplicate track ID: {track.track_id}")
        track_ids.add(track.track_id)
        tracks.append({
            "id": track.track_id,
            "name": track.name,
            "kind": track.kind,
            "visible": bool(track.visible),
            "muted": bool(track.muted),
        })

    media: list[dict[str, Any]] = []
    media_ids: set[str] = set()
    clips: list[dict[str, Any]] = []
    look_ids: set[str] | None = None
    for clip in timeline.clips:
        if clip.kind not in {"video", "image", "audio", "text", "layer"}:
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} uses unsupported HyperFame kind '{clip.kind}'. "
                "Only native media, text and effect-layer clips are supported."
            )
        if clip.track_id not in track_ids:
            raise GPUCompatibilityError(f"Clip {clip.clip_id} references an unknown track.")
        properties = clip.properties or {}
        if not isinstance(properties, dict):
            raise GPUCompatibilityError(f"Clip {clip.clip_id} properties must be an object.")
        unknown = set(properties) - _NATIVE_CLIP_FIELDS - _EDITOR_ONLY_PROPERTIES
        if unknown:
            names = ", ".join(sorted(str(name) for name in unknown))
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} contains properties not mapped to the Concat worker: {names}."
            )

        native_original = properties.get("concat_native_clip")
        if native_original is not None and not isinstance(native_original, dict):
            raise GPUCompatibilityError(f"Clip {clip.clip_id} has invalid retained native Concat data.")
        effects = properties.get("videoEffects", [])
        if not effects and isinstance(native_original, dict):
            effects = native_original.get("videoEffects", [])
        if not isinstance(effects, list):
            raise GPUCompatibilityError(f"Clip {clip.clip_id} videoEffects must be a list.")
        clip_look_ids = {
            str(effect.get("id")) for effect in effects
            if isinstance(effect, dict) and str(effect.get("id", "")).startswith("concat.look.")
        }
        if clip_look_ids:
            if clip.kind != "layer":
                raise GPUCompatibilityError(
                    f"Filter looks on clip {clip.clip_id} must use a native layer clip, not individual media."
                )
            if look_ids is None:
                try:
                    look_ids = {item["id"] for item in build_catalogue()["color_looks"]}
                except AssetSourceUnavailable as exc:
                    raise GPUCompatibilityError(str(exc)) from exc
            unknown_looks = clip_look_ids - look_ids
            if unknown_looks:
                raise GPUCompatibilityError(
                    f"Clip {clip.clip_id} uses unknown filter look IDs: {', '.join(sorted(unknown_looks))}."
                )
        if clip.kind == "layer" and not clip_look_ids:
            raise GPUCompatibilityError(
                f"Layer clip {clip.clip_id} must contain at least one supported concat.look effect."
            )
        if clip.kind == "layer":
            track = next((item for item in timeline.tracks if item.track_id == clip.track_id), None)
            if track is None or track.kind != "video":
                raise GPUCompatibilityError(f"Filter look layer {clip.clip_id} must be on a video track.")
        path = None
        if clip.kind == "text":
            if clip.track_id and next(
                (item for item in timeline.tracks if item.track_id == clip.track_id), None
            ).kind != "text":
                raise GPUCompatibilityError(f"Text clip {clip.clip_id} must be on a text track.")
            native_text = deepcopy(properties.get("text") or (native_original.get("text") if isinstance(native_original, dict) else None))
            if isinstance(native_text, str):
                native_text = {"content": native_text, "fontFamily": "Hanken Grotesk", "fontSize": 0.05}
            if not isinstance(native_text, dict) or not isinstance(native_text.get("content"), str):
                raise GPUCompatibilityError(f"Text clip {clip.clip_id} has no native TextStyle content.")
            font_family = native_text.get("fontFamily", "Hanken Grotesk")
            if not isinstance(font_family, str) or not font_family.strip():
                raise GPUCompatibilityError(f"Text clip {clip.clip_id} has an invalid font family.")
            try:
                resolved_family = resolve_gpu_font_family(font_family)
            except AssetSourceUnavailable as exc:
                raise GPUCompatibilityError(str(exc)) from exc
            if resolved_family is None:
                raise GPUCompatibilityError(
                    f"Font '{font_family}' on text clip {clip.clip_id} is not in the pinned GPU font set. "
                    "Install a supported bundled font or choose a portable family; silent substitution is disabled."
                )
            native_text["fontFamily"] = resolved_family
            try:
                font_size = float(native_text.get("fontSize", 0.05))
                font_weight = float(native_text.get("fontWeight", 600))
            except (TypeError, ValueError):
                raise GPUCompatibilityError(f"Text clip {clip.clip_id} has invalid font metrics.")
            if not math.isfinite(font_size) or not 0.005 <= font_size <= 1.0:
                raise GPUCompatibilityError(f"Text clip {clip.clip_id} font size is outside native bounds.")
            if not math.isfinite(font_weight) or not 100 <= font_weight <= 900:
                raise GPUCompatibilityError(f"Text clip {clip.clip_id} font weight is outside native bounds.")
        elif clip.kind != "layer":
            asset = assets.get(clip.asset_id)
            if asset is None:
                raise GPUCompatibilityError(
                    f"Clip {clip.clip_id} references missing asset {clip.asset_id}."
                )
            media_type = asset.get("media_type")
            if media_type != clip.kind:
                raise GPUCompatibilityError(
                    f"Clip {clip.clip_id} is {clip.kind}, but asset {clip.asset_id} is {media_type}."
                )
            path = _asset_path(root, asset.get("relative_path") or asset.get("path"), clip.asset_id)
            if clip.kind == "image" and path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                raise GPUCompatibilityError(
                    f"Image {path.name} is not JPEG or PNG; the worker does not accept this still-image format."
                )
            if clip.asset_id not in media_ids:
                media_ids.add(clip.asset_id)
                media_item = {
                    "id": clip.asset_id,
                    "kind": clip.kind,
                    "path": str(path),
                }
                if asset.get("duration") is not None:
                    media_item["duration"] = asset["duration"]
                if asset.get("has_audio") is not None:
                    media_item["hasAudio"] = bool(asset["has_audio"])
                if asset.get("has_video") is not None:
                    media_item["hasVideo"] = bool(asset["has_video"])
                media.append(media_item)

        converted = {
            "id": clip.clip_id,
            "kind": clip.kind,
            "trackId": clip.track_id,
            "start": float(clip.start),
            "duration": float(clip.duration),
            "sourceStart": float(clip.source_in),
            "speed": float(clip.playback_rate),
            "volume": float(clip.volume),
            "opacity": float(clip.opacity),
            "preservePitch": True,
            "fadeIn": 0.0,
            "fadeOut": 0.0,
            "offsetX": 0.0,
            "offsetY": 0.0,
            "rotation": 0.0,
            "scale": 1.0,
            "filters": [],
            "videoEffects": [],
        }
        if clip.kind not in {"text", "layer"}:
            converted["mediaId"] = clip.asset_id
        if isinstance(native_original, dict):
            for key in _NATIVE_CLIP_FIELDS:
                if key in native_original:
                    converted[key] = deepcopy(native_original[key])
        for key in _NATIVE_CLIP_FIELDS:
            if key in properties:
                converted[key] = deepcopy(properties[key])
        mapped_keys = _concat_clip_keys(clip.clip_id, properties, float(clip.duration), float(clip.start))
        if mapped_keys is not None and (mapped_keys or "keys" not in converted):
            converted["keys"] = mapped_keys
        if clip.kind == "text" and "text" not in converted:
            converted["text"] = deepcopy(native_text)
        clips.append(converted)

    manifest = {
        "version": 1,
        "video": {
            "width": 1920,
            "height": 1080,
            "rateNum": 30,
            "rateDen": 1,
            "colorSpace": "sdr",
        },
        "media": media,
        "tracks": tracks,
        "clips": clips,
        "background": {"kind": "none"},
    }
    metadata = project.get("metadata", {})
    creative = metadata.get("creative_assets", {}) if isinstance(metadata, dict) else {}
    if not isinstance(creative, dict):
        raise GPUCompatibilityError("Project creative asset metadata must be an object.")

    caption_settings = creative.get("caption_preset")
    caption_request = creative.get("gpu_caption_request")
    if caption_settings is not None:
        if not isinstance(caption_settings, dict) or caption_settings.get("version") != 1:
            raise GPUCompatibilityError("Invalid native caption preset settings.")
        caption_settings = deepcopy(caption_settings)
        saved_style = caption_settings.get("style", {})
        if isinstance(saved_style, dict) and saved_style.get("fontFamily"):
            try:
                resolved_family = resolve_gpu_font_family(saved_style["fontFamily"])
            except AssetSourceUnavailable as exc:
                raise GPUCompatibilityError(str(exc)) from exc
            if resolved_family is None:
                raise GPUCompatibilityError(
                    f"Caption preset font '{saved_style['fontFamily']}' is not portable to the GPU worker."
                )
            saved_style["fontFamily"] = resolved_family
        manifest["captionPreset"] = caption_settings
    if caption_request is not None:
        if not isinstance(caption_request, dict) or caption_request.get("version") != 1:
            raise GPUCompatibilityError("Invalid GPU caption request.")
        source_id = caption_request.get("sourceClipId")
        source = next((item for item in timeline.clips if item.clip_id == source_id), None)
        if source is None or source.kind not in {"audio", "video"}:
            raise GPUCompatibilityError("GPU caption request must reference an existing audio/video source clip.")
        if caption_request.get("wordTimestamps") is not True or caption_request.get("model") != "small":
            raise GPUCompatibilityError("GPU captions require the supported small model and word timestamps.")
        try:
            catalogue = build_catalogue()
        except AssetSourceUnavailable as exc:
            raise GPUCompatibilityError(str(exc)) from exc
        preset_ids = {item["id"] for item in catalogue["caption_presets"]}
        if caption_request.get("preset") not in preset_ids:
            raise GPUCompatibilityError("GPU caption request uses an unsupported caption preset ID.")
        style = deepcopy(caption_request.get("style"))
        if not isinstance(style, dict):
            raise GPUCompatibilityError("GPU caption request is missing its renderer style.")
        font_family = style.get("fontFamily", "Hanken Grotesk")
        try:
            resolved_family = resolve_gpu_font_family(font_family)
        except AssetSourceUnavailable as exc:
            raise GPUCompatibilityError(str(exc)) from exc
        if resolved_family is None:
            raise GPUCompatibilityError(
                f"GPU caption font '{font_family}' is not in the pinned font set; custom-font substitution is disabled."
            )
        style["fontFamily"] = resolved_family
        caption_request = deepcopy(caption_request)
        caption_request["style"] = style
        if caption_settings is None:
            raise GPUCompatibilityError("GPU caption request requires saved captionPreset settings.")
        if caption_settings.get("presetId") != caption_request.get("preset"):
            raise GPUCompatibilityError("Caption preset settings and GPU request IDs do not match.")
        word_group = caption_request.get("wordGroup")
        if word_group is not None:
            if (not isinstance(word_group, dict) or type(word_group.get("min")) is not int
                    or type(word_group.get("max")) is not int
                    or not 1 <= word_group["min"] <= word_group["max"] <= 20):
                raise GPUCompatibilityError("GPU caption word grouping is outside supported bounds.")
        manifest["gpuCaptionRequest"] = deepcopy(caption_request)

    try:
        manifest = attach_render_projection(manifest, creative, root)
    except ValueError as exc:
        raise GPUCompatibilityError(str(exc)) from exc

    try:
        json.dumps(manifest, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise GPUCompatibilityError(f"Project contains non-serializable render properties: {exc}") from exc
    return manifest
