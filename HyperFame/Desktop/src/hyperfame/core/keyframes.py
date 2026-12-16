"""Renderer-neutral keyframe data and deterministic interpolation helpers."""

from __future__ import annotations

import math
from typing import Any


KEYFRAME_PROPERTIES = (
    "position_x",
    "position_y",
    "scale_x",
    "scale_y",
    "rotation",
    "opacity",
    "volume",
)
INTERPOLATIONS = ("linear", "hold", "ease-in", "ease-out", "ease-in-out")
DEFAULT_VALUES = {
    "position_x": 0.0,
    "position_y": 0.0,
    "scale_x": 1.0,
    "scale_y": 1.0,
    "rotation": 0.0,
    "opacity": 1.0,
    "volume": 1.0,
}


def normalize_keyframes(values: Any) -> list[dict[str, Any]]:
    """Validate and sort project keyframes by local time and property."""
    if values is None:
        return []
    if not isinstance(values, list):
        raise ValueError("Keyframes must be stored as a list.")

    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(values):
        if not isinstance(item, dict):
            raise ValueError(f"Keyframe {index + 1} must be an object.")
        property_name = str(item.get("property", ""))
        interpolation = str(item.get("interpolation", "linear"))
        try:
            time_value = float(item.get("time", 0))
            value = float(item.get("value", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Keyframe {index + 1} has a non-numeric time or value.") from exc
        if property_name not in KEYFRAME_PROPERTIES:
            raise ValueError(f"Unsupported keyframe property: {property_name}")
        if interpolation not in INTERPOLATIONS:
            raise ValueError(f"Unsupported keyframe interpolation: {interpolation}")
        if not math.isfinite(time_value) or time_value < 0:
            raise ValueError("Keyframe time must be a finite non-negative number.")
        if not math.isfinite(value):
            raise ValueError("Keyframe value must be finite.")
        normalized.append({
            "time": round(time_value, 6),
            "property": property_name,
            "value": value,
            "interpolation": interpolation,
        })
    normalized.sort(key=lambda item: (item["time"], item["property"]))
    return normalized


def evaluate_keyframes(
    keyframes: Any,
    property_name: str,
    local_time: float,
    default: float | None = None,
) -> float:
    """Evaluate a property at local clip time using deterministic easing."""
    if property_name not in KEYFRAME_PROPERTIES:
        raise ValueError(f"Unsupported keyframe property: {property_name}")
    fallback = DEFAULT_VALUES[property_name] if default is None else float(default)
    frames = [
        frame for frame in normalize_keyframes(keyframes)
        if frame["property"] == property_name
    ]
    if not frames:
        return fallback
    time_value = max(0.0, float(local_time))
    if time_value <= frames[0]["time"]:
        return float(frames[0]["value"])
    if time_value >= frames[-1]["time"]:
        return float(frames[-1]["value"])

    for left, right in zip(frames, frames[1:]):
        if left["time"] <= time_value <= right["time"]:
            if left["interpolation"] == "hold":
                return float(left["value"])
            span = right["time"] - left["time"]
            if span <= 0:
                return float(right["value"])
            progress = (time_value - left["time"]) / span
            easing = left["interpolation"]
            if easing == "ease-in":
                progress = progress * progress
            elif easing == "ease-out":
                progress = 1 - (1 - progress) * (1 - progress)
            elif easing == "ease-in-out":
                progress = progress * progress * (3 - 2 * progress)
            return float(left["value"]) + (
                float(right["value"]) - float(left["value"])
            ) * progress
    return float(frames[-1]["value"])
