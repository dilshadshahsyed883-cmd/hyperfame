from __future__ import annotations

import pytest

from hyperfame.core.keyframes import evaluate_keyframes, normalize_keyframes


def test_keyframe_interpolation_and_hold_are_deterministic():
    frames = [
        {"time": 0, "property": "position_x", "value": 0, "interpolation": "linear"},
        {"time": 2, "property": "position_x", "value": 20, "interpolation": "linear"},
        {"time": 4, "property": "position_x", "value": 40, "interpolation": "hold"},
        {"time": 6, "property": "position_x", "value": 60, "interpolation": "linear"},
    ]
    assert evaluate_keyframes(frames, "position_x", 1) == 10
    assert evaluate_keyframes(frames, "position_x", 3) == 30
    assert evaluate_keyframes(frames, "position_x", 5) == 40


def test_easing_presets_and_defaults():
    frames = [
        {"time": 0, "property": "opacity", "value": 0, "interpolation": "ease-in"},
        {"time": 2, "property": "opacity", "value": 1, "interpolation": "linear"},
    ]
    assert evaluate_keyframes(frames, "opacity", 1) == pytest.approx(0.25)
    assert evaluate_keyframes([], "scale_x", 1) == 1.0


def test_keyframe_validation_rejects_unknown_properties_and_nonfinite_values():
    with pytest.raises(ValueError):
        normalize_keyframes([{"time": 0, "property": "unsupported", "value": 1}])
    with pytest.raises(ValueError):
        normalize_keyframes([{"time": 0, "property": "opacity", "value": float("nan")}])
