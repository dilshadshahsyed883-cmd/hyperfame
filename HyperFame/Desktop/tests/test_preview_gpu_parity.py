from __future__ import annotations

import json
import re

from hyperfame.preview.server import _native_preview_html, _preview_keyframes


def payload(properties, *, settings=None, kind="image"):
    doc = {
        "title": "Parity",
        "settings": settings or {},
        "assets": [{"asset_id": "asset", "media_type": kind, "filename": "portrait.jpg"}],
        "timeline": {
            "fps": 30, "duration": 2,
            "tracks": [{"track_id": "track", "name": "Media", "kind": "video", "order": 0}],
            "clips": [{"clip_id": "clip", "track_id": "track", "asset_id": "asset",
                       "kind": kind, "start": 0, "duration": 2, "properties": properties}],
        },
    }
    html = _native_preview_html(doc, {"asset": "/asset"})
    return json.loads(re.search(r'id="composition-data" type="application/json">(.*?)</script>', html).group(1))


def test_portrait_uses_gpu_contain_even_with_legacy_cover():
    result = payload({"fit_mode": "cover"})
    assert result["scenes"][0]["properties"]["fitMode"] == "contain"
    assert result["canvas"]["background"] == "#000000"


def test_uniform_scale_survives_preview_serialization():
    props = payload({"scale": 1.6})["scenes"][0]["properties"]
    assert props["scaleX"] == props["scaleY"] == 1.6


def test_native_picture_geometry_is_authoritative():
    crop = {"left": .15, "right": .1, "top": 0, "bottom": .2}
    props = payload({"scale": 1, "offsetX": 0, "concat_native_clip": {
        "scale": 1.4, "offsetX": .2, "offsetY": -.1, "rotation": 30,
        "stretchX": 1.2, "stretchY": .9, "crop": crop, "flipH": True,
        "background": {"kind": "color", "color": "#102030"},
    }})["scenes"][0]["properties"]
    assert props["scaleX"] == props["scaleY"] == 1.4
    assert (props["offsetX"], props["offsetY"], props["rotation"]) == (.2, -.1, 30)
    assert (props["stretchX"], props["stretchY"], props["crop"], props["flipH"]) == (1.2, .9, crop, True)
    assert props["canvasBackground"]["color"] == "#102030"


def test_native_easing_keeps_destination_curve_and_supported_keys():
    keys = _preview_keyframes({"concat_native_clip": {"keys": [
        {"property": "scale", "at": 0, "value": 1},
        {"property": "scale", "at": 1, "value": 2, "ease": [.2, .3, .8, .9]},
        {"property": "maskX", "at": 1, "value": .1},
    ]}}, 2)
    assert len(keys) == 4
    assert all(k["destinationEase"] for k in keys)
    assert all(k["nativeEase"] == [.2, .3, .8, .9] for k in keys if k["time"] == 2)


def test_unsupported_native_features_are_disclosed():
    result = payload({"concat_native_clip": {"mask": {"width": .5},
                     "background": {"kind": "blur", "amount": .5}}})
    assert "masks" in result["approximations"]
    assert "Canvas blur" in result["approximations"]
