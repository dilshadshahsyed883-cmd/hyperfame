"""Translate HyperFame's renderer-neutral project into native Concat JSON.

This adapter is intentionally fail-closed. It does not implement a renderer or
invent a second project format; the original Concat GPU validator remains the
authority for native render semantics.
"""
from __future__ import annotations

import json
import math
import re
from copy import deepcopy
from pathlib import Path
import tempfile
from typing import Any

from hyperfame.core.keyframes import normalize_keyframes
from hyperfame.core.timeline import TimelineDocument, TimelineError
from hyperfame.modules.creative_assets.catalog import (
    AssetSourceUnavailable, build_catalogue, resolve_gpu_font_family, source_root,
)
from hyperfame.modules.creative_assets.transition_sfx import attach_render_projection


class GPUCompatibilityError(ValueError):
    """The active HyperFame project cannot be represented by the GPU contract."""


_NATIVE_CLIP_FIELDS = {
    "audioStream", "background", "blend", "canvasOwner", "canvasRole",
    "canvasViewportV1", "captionPresetHidden", "captionWords", "crop", "fadeIn",
    "fadeOut", "filters", "flipH", "flipV", "generatedMotionV1", "gpuCaptionSource",
    "keys", "mask", "muted", "offsetX", "offsetY", "preservePitch", "rotation",
    "scale", "shape", "speedCurve", "stretchX", "stretchY", "text", "transitionIn",
    "videoEffects",
}
_EDITOR_ONLY_PROPERTIES = {
    "generated_by", "cue_index", "creative_asset_id", "license", "overlay",
    "creative_color_grading", "caption", "caption_cue", "caption_preset_id",
    "caption_source_clip_id", "concat_native_clip", "concat_native_kind",
    "concat_native_media_id", "keyframes", "c_builder_generated", "role", "keywords",
    "match_score", "fit_mode", "fitMode", "scaleX", "scaleY", "background_color", "transition",
    "transition_duration", "transition_params", "transition_intensity",
    "style", "textStyle", "content", "transform", "blur", "hyperframes_segment",
    "filter", "headless_generated_motion", "headless_canvas_original", "canvas", "opacity", "section_id", "ducked_for_supporting", "caption_animation", "anchor_seconds", "source_filename",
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



_GPU_TEXT_STYLE_FIELDS = {
    "content", "fontFamily", "fontSize", "fontWeight", "italic", "color",
    "opacity", "strokeWidth", "strokeColor", "shadow", "align",
    "background", "backgroundRadius", "backgroundPaddingX",
    "backgroundPaddingY", "karaoke", "karaokeColor", "karaokeBackground",
    "karaokeWords", "maxWidth", "maxHeight", "lineHeight", "wordSpacing",
    "maxLines", "decoration", "backdrop", "backgroundFit", "tracking",
}


def _native_clip_kind(clip, properties: dict[str, Any], assets: dict[str, dict[str, Any]]) -> str:
    """Recover the real Concat kind hidden by HyperFame's renderer-neutral overlay kind."""
    if clip.kind == "overlay":
        retained = properties.get("concat_native_kind")
        if retained in {"layer", "shape"}:
            return retained
        if properties.get("text") is not None or properties.get("content"):
            return "text"
        if properties.get("shape") is not None:
            return "shape"
        asset = assets.get(clip.asset_id, {})
        media_type = str(asset.get("media_type") or "").casefold()
        if media_type in {"video", "image", "audio"}:
            return media_type
        if properties.get("videoEffects"):
            return "layer"
        raise GPUCompatibilityError(
            f"Overlay clip {clip.clip_id} has no retained native kind, text, shape or media asset."
        )
    if clip.kind == "layer" and (properties.get("text") is not None or properties.get("content")):
        return "text"
    return clip.kind


def _map_text_style(
    clip_id: str,
    properties: dict[str, Any],
    native_clip: dict[str, Any],
    canvas_height: int,
) -> None:
    """Translate Desktop/C Builder typography into the worker's shared text contract."""
    raw_text = properties.get("text", native_clip.get("text"))
    if isinstance(raw_text, str):
        style: dict[str, Any] = {"content": raw_text}
    elif isinstance(raw_text, dict):
        style = deepcopy(raw_text)
    elif isinstance(properties.get("content"), str):
        style = {"content": properties["content"]}
    else:
        raise GPUCompatibilityError(f"Text clip {clip_id} has no text content.")

    legacy = properties.get("textStyle")
    if not isinstance(legacy, dict):
        legacy = properties.get("style")
    if isinstance(legacy, dict):
        legacy_pixel_style = any(key in legacy for key in ("font", "size", "outline"))
        aliases = {
            "font": "fontFamily",
            "outline": "strokeColor",
            "outlineColor": "strokeColor",
            "outlineWidth": "strokeWidth",
        }
        for key, value in legacy.items():
            if key == "position":
                position = str(value).strip().casefold()
                if position not in {"top", "center", "bottom"}:
                    raise GPUCompatibilityError(
                        f"Text clip {clip_id} uses unsupported caption position '{value}'."
                    )
                native_clip.setdefault(
                    "offsetY", {"top": -0.35, "center": 0.0, "bottom": 0.35}[position]
                )
                continue
            if key == "size":
                try:
                    size = float(value)
                except (TypeError, ValueError) as exc:
                    raise GPUCompatibilityError(f"Text clip {clip_id} has invalid font size.") from exc
                style["fontSize"] = size / canvas_height if size > 1 else size
                continue
            if key == "fontSizePx":
                try:
                    style["fontSize"] = float(value) / canvas_height
                except (TypeError, ValueError) as exc:
                    raise GPUCompatibilityError(f"Text clip {clip_id} has invalid pixel font size.") from exc
                continue
            if key == "backgroundOpacity":
                background = style.get("background")
                try:
                    opacity = max(0.0, min(1.0, float(value)))
                except (TypeError, ValueError) as exc:
                    raise GPUCompatibilityError(f"Text clip {clip_id} has invalid background opacity.") from exc
                if isinstance(background, str) and len(background) == 7 and background.startswith("#"):
                    style["background"] = background + f"{round(opacity * 255):02x}"
                continue
            target = aliases.get(key, key)
            if target == "fontSize" and isinstance(value, (int, float)) and value > 1:
                value = float(value) / canvas_height
            if target == "strokeWidth" and isinstance(value, (int, float)) and (legacy_pixel_style or value > 0.2):
                value = float(value) / canvas_height
            style[target] = deepcopy(value)

    if not isinstance(style.get("content"), str):
        raise GPUCompatibilityError(f"Text clip {clip_id} has invalid text content.")
    style.setdefault("fontFamily", "Hanken Grotesk")
    style.setdefault("fontSize", 0.05)
    style.setdefault("fontWeight", 600)
    style.setdefault("italic", False)
    style.setdefault("color", "#ffffff")
    style.setdefault("opacity", 1.0)
    style.setdefault("align", "center")
    unsupported = set(style) - _GPU_TEXT_STYLE_FIELDS
    if unsupported:
        names = ", ".join(sorted(str(name) for name in unsupported))
        raise GPUCompatibilityError(
            f"Text clip {clip_id} uses typography properties not supported by the GPU renderer: {names}."
        )
    font_family = style.get("fontFamily")
    if not isinstance(font_family, str) or not font_family.strip():
        raise GPUCompatibilityError(f"Text clip {clip_id} has an invalid font family.")
    try:
        resolved_family = resolve_gpu_font_family(font_family)
    except AssetSourceUnavailable as exc:
        raise GPUCompatibilityError(str(exc)) from exc
    if resolved_family is None:
        raise GPUCompatibilityError(
            f"Font '{font_family}' on text clip {clip_id} is not in the pinned GPU font set. "
            "Bundle a supported font or choose a portable family; silent substitution is disabled."
        )
    style["fontFamily"] = resolved_family
    try:
        font_size = float(style["fontSize"])
        font_weight = float(style["fontWeight"])
        stroke_width = float(style.get("strokeWidth", 0))
    except (TypeError, ValueError) as exc:
        raise GPUCompatibilityError(f"Text clip {clip_id} has invalid font metrics.") from exc
    if not math.isfinite(font_size) or not 0.005 <= font_size <= 0.5:
        raise GPUCompatibilityError(f"Text clip {clip_id} font size is outside GPU bounds.")
    if not math.isfinite(font_weight) or not 100 <= font_weight <= 900:
        raise GPUCompatibilityError(f"Text clip {clip_id} font weight is outside GPU bounds.")
    if not math.isfinite(stroke_width) or not 0 <= stroke_width <= 32 / canvas_height:
        raise GPUCompatibilityError(f"Text clip {clip_id} outline width is outside GPU bounds.")
    native_clip["text"] = style


_LEGACY_GPU_TRANSITIONS = {
    "cross-fade": "concat.cross-dissolve",
    "fade-black": "concat.fade-black",
    "fade-white": "concat.fade-white",
    "push": "concat.push",
    "wipe": "concat.linear-wipe",
    "zoom": "concat.smooth-zoom",
}


def _supported_gpu_transition_ids() -> set[str]:
    """Read transition IDs from the pinned Scene Builder GPU capability contract."""
    try:
        path = source_root() / "cloud_render/scenebuilder/hybrid/gpu_ui_capabilities.json"
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (AssetSourceUnavailable, OSError, ValueError):
        from hyperfame.modules.headless_production.adjustments import CAPABILITIES
        payload = CAPABILITIES
    values = payload.get("transitions") if isinstance(payload, dict) else None
    if (not isinstance(values, list) or not values
            or any(not isinstance(item, str) or not item.startswith("concat.") for item in values)):
        raise GPUCompatibilityError("The pinned Scene Builder GPU transition catalogue is malformed.")
    # These two native IDs are accepted by the worker's validator even though
    # they are not exposed in the pinned desktop transition gallery.
    return set(values) | {"concat.push", "concat.linear-wipe"}


def _transition_spec(clip, properties: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize HyperFame transition controls into the Scene Builder native schema."""
    raw = properties.get("transition")
    if raw is None:
        return None
    if isinstance(raw, dict) and str(raw.get("id", "")).strip().casefold() in {"cut", "none"}:
        return None
    if isinstance(raw, str):
        mode = raw.strip().casefold()
        if mode in {"", "cut", "none"}:
            return None
        transition_id = _LEGACY_GPU_TRANSITIONS.get(mode)
        if transition_id is None:
            transition_id = mode
            if transition_id not in _supported_gpu_transition_ids():
                raise GPUCompatibilityError(
                    f"Clip {clip.clip_id} uses a transition not present in the pinned "
                    f"Scene Builder GPU catalogue: '{raw}'."
                )
        duration = properties.get("transition_duration", 0.35)
        params = properties.get("transition_params")
        intensity = properties.get("transition_intensity")
    elif isinstance(raw, dict):
        allowed = {"id", "duration", "params", "intensity"}
        if set(raw) - allowed:
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} has unsupported transition fields: "
                + ", ".join(sorted(set(raw) - allowed))
            )
        transition_id = raw.get("id")
        if isinstance(transition_id, str):
            transition_id = _LEGACY_GPU_TRANSITIONS.get(
                transition_id.strip().casefold(), transition_id.strip()
            )
        if (not isinstance(transition_id, str)
                or transition_id not in _supported_gpu_transition_ids()):
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} uses an unknown Scene Builder GPU transition ID: "
                f"{transition_id!r}."
            )
        duration = raw.get("duration", properties.get("transition_duration", 0.35))
        params = raw.get("params", properties.get("transition_params"))
        intensity = raw.get("intensity", properties.get("transition_intensity"))
    else:
        raise GPUCompatibilityError(
            f"Clip {clip.clip_id} transition must be a native transition ID or object."
        )

    if (not isinstance(transition_id, str) or not transition_id
            or type(duration) not in (int, float)
            or not math.isfinite(float(duration)) or float(duration) <= 0):
        raise GPUCompatibilityError(f"Clip {clip.clip_id} has invalid transition ID or duration.")
    if params is not None and not isinstance(params, dict):
        raise GPUCompatibilityError(f"Clip {clip.clip_id} transition params must be an object.")
    spec: dict[str, Any] = {"id": transition_id, "duration": float(duration)}
    if params:
        spec["params"] = deepcopy(params)
    if intensity is not None:
        if (type(intensity) not in (int, float)
                or not math.isfinite(float(intensity))
                or not 0 <= float(intensity) <= 1):
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} transition intensity must be between 0 and 1."
            )
        spec["intensity"] = float(intensity)
    return spec


def _map_desktop_visual_properties(
    clip,
    properties: dict[str, Any],
    native_clip: dict[str, Any],
    native_kind: str,
    asset: dict[str, Any] | None,
    canvas_width: int,
    canvas_height: int,
    previous_visual: Any = None,
) -> None:
    """Map renderer-neutral Desktop controls to equivalent native Concat fields."""
    if "opacity" in properties:
        try:
            native_clip["opacity"] = float(properties["opacity"])
        except (TypeError, ValueError) as exc:
            raise GPUCompatibilityError(f"Clip {clip.clip_id} has invalid opacity.") from exc

    transform = properties.get("transform")
    if transform is not None:
        if not isinstance(transform, dict):
            raise GPUCompatibilityError(f"Clip {clip.clip_id} transform must be an object.")
        for source, target in (
            ("x", "offsetX"), ("y", "offsetY"), ("rotation", "rotation"),
            ("scale", "scale"),
        ):
            if source in transform:
                native_clip[target] = deepcopy(transform[source])
        if native_kind == "text" and ("scaleX" in transform or "scaleY" in transform):
            try:
                sx = float(transform.get("scaleX", transform.get("scale", 1.0)))
                sy = float(transform.get("scaleY", transform.get("scale", 1.0)))
            except (TypeError, ValueError) as exc:
                raise GPUCompatibilityError(f"Text clip {clip.clip_id} has invalid scale.") from exc
            if not math.isclose(sx, sy, rel_tol=1e-9, abs_tol=1e-9):
                raise GPUCompatibilityError(
                    f"Text clip {clip.clip_id} uses non-uniform scale, which the GPU text renderer cannot represent."
                )
            native_clip["scale"] = sx
        else:
            for source, target in (("scaleX", "stretchX"), ("scaleY", "stretchY")):
                if source in transform:
                    native_clip[target] = deepcopy(transform[source])

    if "scaleX" in properties or "scaleY" in properties:
        try:
            scale_x = float(properties.get("scaleX", properties.get("scale", 1.0)))
            scale_y = float(properties.get("scaleY", properties.get("scale", 1.0)))
        except (TypeError, ValueError) as exc:
            raise GPUCompatibilityError(f"Clip {clip.clip_id} has invalid non-uniform scale.") from exc
        if (
            not math.isfinite(scale_x) or not math.isfinite(scale_y)
            or not 0.1 <= scale_x <= 10 or not 0.1 <= scale_y <= 10
        ):
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} non-uniform scale must be between 0.1 and 10."
            )
        if native_kind == "text":
            if not math.isclose(scale_x, scale_y, rel_tol=1e-9, abs_tol=1e-9):
                raise GPUCompatibilityError(
                    f"Text clip {clip.clip_id} uses non-uniform scale, which the GPU text renderer cannot represent."
                )
            native_clip["scale"] = scale_x
        elif math.isclose(scale_x, scale_y, rel_tol=1e-9, abs_tol=1e-9):
            native_clip["scale"] = scale_x
            native_clip["stretchX"] = 1.0
            native_clip["stretchY"] = 1.0
        else:
            native_clip["scale"] = 1.0
            native_clip["stretchX"] = scale_x
            native_clip["stretchY"] = scale_y

    if "blur" in properties:
        try:
            blur = float(properties["blur"])
        except (TypeError, ValueError) as exc:
            raise GPUCompatibilityError(f"Clip {clip.clip_id} has invalid blur strength.") from exc
        if not math.isfinite(blur) or not 0 <= blur <= 50:
            raise GPUCompatibilityError(f"Clip {clip.clip_id} blur must be between 0 and 50.")
        if blur > 0 and native_kind not in {"image", "video", "layer"}:
            raise GPUCompatibilityError(f"GPU blur is unsupported on {native_kind} clips.")
        effects = native_clip.get("videoEffects", [])
        if not isinstance(effects, list):
            raise GPUCompatibilityError(f"Clip {clip.clip_id} has invalid video effects.")
        effects = deepcopy(effects)
        matches = [i for i, effect in enumerate(effects)
                   if isinstance(effect, dict) and effect.get("id") == "concat.gaussian-blur"]
        if blur == 0:
            for index in reversed(matches):
                del effects[index]
        else:
            if not matches:
                matches.append(len(effects))
                effects.append({"id": "concat.gaussian-blur"})
            effect = effects[matches[0]]
            params = effect.setdefault("params", {})
            if not isinstance(params, dict):
                raise GPUCompatibilityError(f"Clip {clip.clip_id} has invalid blur parameters.")
            effect["enabled"] = True
            params["radius"] = max(1, round(blur))
        if matches:
            native_clip["videoEffects"] = effects

    raw_filter = properties.get("filter")
    if isinstance(raw_filter, str) and raw_filter.strip():
        raise GPUCompatibilityError(
            f"Clip {clip.clip_id} uses a raw FFmpeg filter string. Select a native GPU effect instead; "
            "raw filtergraphs are not portable to the CUDA renderer."
        )

    if native_kind in {"image", "video"} and asset:
        fit_mode = properties.get("fit_mode", properties.get("fitMode"))
        if fit_mode is not None:
            mode = str(fit_mode).strip().casefold()
            if mode not in {"contain", "cover", "stretch"}:
                raise GPUCompatibilityError(f"Clip {clip.clip_id} uses unsupported fit mode '{fit_mode}'.")
            if mode != "contain":
                try:
                    source_width = int(asset.get("width") or 0)
                    source_height = int(asset.get("height") or 0)
                except (TypeError, ValueError):
                    source_width = source_height = 0
                if source_width < 1 or source_height < 1:
                    raise GPUCompatibilityError(
                        f"Clip {clip.clip_id} needs probed media dimensions to preserve '{mode}' fit mode."
                    )
                # The worker crops in source coordinates before fitting.
                edges = ("left", "top", "right", "bottom")
                crop = native_clip.get("crop")
                if crop is None:
                    crop = dict.fromkeys(edges, 0.0)
                if (not isinstance(crop, dict) or set(crop) != set(edges)
                        or any(type(v) not in (int, float) or not 0 <= v <= .9 for v in crop.values())):
                    raise GPUCompatibilityError(f"Clip {clip.clip_id} has invalid crop fractions.")
                left, top, right, bottom = (crop[k] for k in edges)
                w, h = 1 - left - right, 1 - top - bottom
                if min(w, h) < .1 - 1e-9:
                    raise GPUCompatibilityError(f"Clip {clip.clip_id} exceeds GPU crop limits.")
                ratio = (source_width * w / (source_height * h)) / (canvas_width / canvas_height)
                if mode == "cover":
                    dx = w * (1 - 1 / ratio) / 2 if ratio > 1 else 0
                    dy = h * (1 - ratio) / 2 if ratio < 1 else 0
                    if min(w - 2 * dx, h - 2 * dy) < .1 - 1e-9:
                        raise GPUCompatibilityError(f"Clip {clip.clip_id} cover exceeds GPU crop limits.")
                    native_clip["crop"] = {"left": left + dx, "right": right + dx,
                                           "top": top + dy, "bottom": bottom + dy}
                else:
                    axis = "stretchY" if ratio > 1 else "stretchX"
                    native_clip[axis] = float(native_clip.get(axis, 1)) * max(ratio, 1 / ratio)

    background_color = properties.get("background_color")
    if background_color:
        if native_kind not in {"image", "video"}:
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} Canvas background is unsupported on {native_kind} clips."
            )
        color = str(background_color).strip()
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} background color must be #RRGGBB."
            )
        native_clip["background"] = {"kind": "color", "color": color}
        native_clip["canvasRole"] = "backdrop"

    transition_spec = _transition_spec(clip, properties)
    if transition_spec is None and "transition" in properties:
        native_clip.pop("transitionIn", None)
    if transition_spec is not None:
        if native_kind not in {"image", "video"}:
            raise GPUCompatibilityError(
                f"Transition '{transition_spec['id']}' is supported only between image/video clips."
            )
        if previous_visual is None:
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} requests a transition but has no preceding visual clip on its track."
            )
        previous, previous_kind = previous_visual
        if (previous_kind not in {"image", "video"}
                or previous.track_id != clip.track_id
                or abs(previous.end - clip.start) >= 0.5 / 30.0):
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} requests a transition without an adjacent image/video clip "
                "on the same track."
            )
        native_clip["transitionIn"] = transition_spec


def build_concat_manifest(project_root: str | Path, project: dict[str, Any]) -> dict[str, Any]:
    """Export the complete native Concat document, then add only lossless Desktop mappings."""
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
    if (
        type(width) is not int or type(height) is not int
        or width != 1920 or height != 1080
        or type(fps) not in (int, float) or not math.isfinite(fps)
        or not math.isclose(float(fps), 30.0, abs_tol=1e-9)
    ):
        raise GPUCompatibilityError(
            "The CUDA worker currently accepts 1920x1080, 30 fps SDR projects only. "
            "Change the project output settings before preparing a GPU bundle."
        )

    raw_timeline = project.get("timeline", {})
    if not isinstance(raw_timeline, dict):
        raise GPUCompatibilityError("HyperFame timeline must be an object.")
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
            "The declared timeline has trailing blank duration that the current GPU worker cannot render."
        )

    assets: dict[str, dict[str, Any]] = {}
    for item in project.get("assets", []):
        if not isinstance(item, dict):
            raise GPUCompatibilityError("Invalid project asset record.")
        ident = item.get("asset_id")
        if not isinstance(ident, str) or not ident or ident in assets:
            raise GPUCompatibilityError("Project contains a missing or duplicate asset ID.")
        assets[ident] = item

    # The current remote CUDA worker decodes video into RGB and fills alpha
    # with 1. Fail clearly rather than silently exporting an opaque overlay.
    tracks_by_id = {track.track_id: track for track in timeline.tracks}
    for clip in timeline.clips:
        track = tracks_by_id.get(clip.track_id)
        if not clip.properties.get("hyperframes_segment") or (track and not track.visible):
            continue
        asset = assets.get(clip.asset_id, {})
        suffix = Path(str(asset.get("relative_path") or asset.get("path") or "")).suffix.lower()
        if suffix in {".webm", ".mov"}:
            raise GPUCompatibilityError(
                "The current remote GPU worker does not preserve HyperFrames video alpha. "
                "Use Studio Local Render for transparent overlays."
            )

    # Reuse the C Builder's loss-aware export so imported Concat compounds,
    # shapes, native effects, keyframe payloads, timeline metadata and inactive
    # snapshots survive into the GPU package instead of being flattened away.
    from hyperfame.modules.c_builder.concat_bridge import export_concat_document

    with tempfile.TemporaryDirectory(prefix="hyperfame-gpu-native-") as temporary:
        native_path = Path(temporary) / "concat.json"
        try:
            export_concat_document(project, native_path)
            document = json.loads(native_path.read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError, KeyError) as exc:
            raise GPUCompatibilityError(f"Unable to export the native Concat render contract: {exc}") from exc

    if not isinstance(document, dict) or document.get("version") != 1:
        raise GPUCompatibilityError("The native Concat export produced an unsupported document.")
    timelines = document.get("timelines")
    if not isinstance(timelines, list) or not timelines:
        raise GPUCompatibilityError("The native Concat export has no timeline.")
    active_id = document.get("activeTimelineId")
    active_index = next(
        (index for index, item in enumerate(timelines)
         if isinstance(item, dict) and item.get("id") == active_id),
        None,
    )
    if active_index is None or not isinstance(timelines[active_index], dict):
        raise GPUCompatibilityError("The native Concat export has no active timeline.")
    active = deepcopy(timelines[active_index])
    if active.get("video") != document.get("video"):
        raise GPUCompatibilityError("The active timeline and project video settings do not match.")
    native_clips = active.get("clips")
    native_tracks = active.get("tracks")
    if not isinstance(native_clips, list) or not isinstance(native_tracks, list):
        raise GPUCompatibilityError("The native Concat timeline has invalid tracks or clips.")

    native_by_id = {
        str(item.get("id")): item for item in native_clips
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    previous_by_track: dict[str, tuple[Any, str]] = {}
    ordered_clips = sorted(timeline.clips, key=lambda item: (item.order if hasattr(item, "order") else 0, item.start, item.clip_id))
    for clip in ordered_clips:
        properties = clip.properties if isinstance(clip.properties, dict) else {}
        unknown = set(properties) - _NATIVE_CLIP_FIELDS - _EDITOR_ONLY_PROPERTIES
        if unknown:
            names = ", ".join(sorted(str(name) for name in unknown))
            raise GPUCompatibilityError(
                f"Clip {clip.clip_id} contains properties not mapped to the GPU renderer: {names}."
            )
        native_clip = native_by_id.get(clip.clip_id)
        if native_clip is None:
            raise GPUCompatibilityError(f"Native Concat export omitted timeline clip {clip.clip_id}.")
        native_kind = _native_clip_kind(clip, properties, assets)
        if native_kind not in {"video", "image", "audio", "text", "layer", "shape"}:
            raise GPUCompatibilityError(f"Clip {clip.clip_id} uses unsupported GPU kind '{native_kind}'.")
        native_clip["kind"] = native_kind
        native_clip["trackId"] = clip.track_id
        native_clip["start"] = float(clip.start)
        native_clip["duration"] = float(clip.duration)
        native_clip["sourceStart"] = float(clip.source_in)
        native_clip["speed"] = float(clip.playback_rate)
        native_clip["volume"] = float(clip.volume)
        native_clip["opacity"] = float(properties.get("opacity", clip.opacity))
        native_clip.setdefault("preservePitch", True)

        if native_kind in {"text", "layer", "shape"}:
            native_clip["mediaId"] = ""
        else:
            asset = assets.get(clip.asset_id)
            if asset is None:
                raise GPUCompatibilityError(
                    f"Clip {clip.clip_id} references missing asset {clip.asset_id}."
                )
            media_type = str(asset.get("media_type") or "").casefold()
            if media_type != native_kind:
                raise GPUCompatibilityError(
                    f"Clip {clip.clip_id} is {native_kind}, but asset {clip.asset_id} is {media_type}."
                )
            native_clip["mediaId"] = clip.asset_id

        native_original = properties.get("concat_native_clip")
        if native_original is not None and not isinstance(native_original, dict):
            raise GPUCompatibilityError(f"Clip {clip.clip_id} has invalid retained native Concat data.")
        canvas = native_clip.pop("canvasPreset", None)
        if canvas is not None and "canvasViewportV1" not in native_clip:
            raise GPUCompatibilityError(f"Clip {clip.clip_id} has an unexpanded Canvas preset.")
        for key in _NATIVE_CLIP_FIELDS:
            if key in properties:
                native_clip[key] = deepcopy(properties[key])

        mapped_keys = _concat_clip_keys(
            clip.clip_id, properties, float(clip.duration), float(clip.start)
        )
        if mapped_keys is not None and (mapped_keys or "keys" not in native_clip):
            native_clip["keys"] = mapped_keys

        if native_kind == "text":
            _map_text_style(clip.clip_id, properties, native_clip, height)

        asset = assets.get(clip.asset_id)
        previous = previous_by_track.get(clip.track_id)
        _map_desktop_visual_properties(
            clip, properties, native_clip, native_kind, asset, width, height, previous
        )
        if native_kind in {"image", "video"}:
            previous_by_track[clip.track_id] = (clip, native_kind)

    active["clips"] = [native_by_id[clip.clip_id] for clip in timeline.clips]
    timelines = list(timelines)
    timelines[active_index] = active
    document["timelines"] = timelines
    document["activeTimelineId"] = active_id
    document["video"] = deepcopy(active["video"])
    document["tracks"] = deepcopy(active["tracks"])
    document["clips"] = deepcopy(active["clips"])

    media = document.get("media")
    if not isinstance(media, list):
        raise GPUCompatibilityError("Native Concat media table is invalid.")
    media_by_id = {
        str(item.get("id")): item for item in media
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    for ident, asset in assets.items():
        if ident not in media_by_id:
            continue
        media_item = media_by_id[ident]
        raw_path = asset.get("path") or asset.get("relative_path") or media_item.get("path")
        resolved = _asset_path(root, raw_path, ident)
        media_item["path"] = str(resolved)
        media_item["kind"] = str(asset.get("media_type") or media_item.get("kind") or "")
        if asset.get("duration") is not None:
            media_item["duration"] = asset["duration"]
        if asset.get("has_audio") is not None:
            media_item["hasAudio"] = bool(asset["has_audio"])
        if asset.get("has_video") is not None:
            media_item["hasVideo"] = bool(asset["has_video"])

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
        document["captionPreset"] = caption_settings
    if caption_request is not None:
        if not isinstance(caption_request, dict) or caption_request.get("version") != 1:
            raise GPUCompatibilityError("Invalid GPU caption request.")
        source_id = caption_request.get("sourceClipId")
        source = next((item for item in timeline.clips if item.clip_id == source_id), None)
        if source is None or source.kind not in {"audio", "video"}:
            raise GPUCompatibilityError("GPU captions must reference an existing audio/video source clip.")
        supported_asr_models = {"tiny", "base", "small", "medium", "large-v3", "turbo"}
        if (caption_request.get("wordTimestamps") is not True
                or caption_request.get("model") not in supported_asr_models):
            raise GPUCompatibilityError(
                "GPU captions require a Scene Builder-supported CUDA ASR model "
                "and real word timestamps."
            )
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
            if (
                not isinstance(word_group, dict)
                or type(word_group.get("min")) is not int
                or type(word_group.get("max")) is not int
                or not 1 <= word_group["min"] <= word_group["max"] <= 20
            ):
                raise GPUCompatibilityError("GPU caption word grouping is outside supported bounds.")
        document["gpuCaptionRequest"] = deepcopy(caption_request)

    try:
        document = attach_render_projection(document, creative, root)
    except ValueError as exc:
        raise GPUCompatibilityError(str(exc)) from exc

    try:
        json.dumps(document, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise GPUCompatibilityError(f"Project contains non-serializable render properties: {exc}") from exc
    return document
