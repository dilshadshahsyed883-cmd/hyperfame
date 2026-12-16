from __future__ import annotations

from hyperfame.ui.browser_preview import BrowserPreviewPanel


def _document():
    return {
        "assets": [
            {"asset_id": "a1", "filename": "base.mp4"},
            {"asset_id": "a2", "filename": "top.jpg"},
        ],
        "timeline": {
            "version": 1,
            "fps": 30,
            "duration": 10,
            "tracks": [
                {"track_id": "base", "name": "Base", "kind": "video", "order": 0},
                {"track_id": "top", "name": "Top", "kind": "video", "order": 1},
            ],
            "clips": [
                {
                    "clip_id": "clip-base", "asset_id": "a1", "track_id": "base",
                    "start": 0, "duration": 10, "kind": "video",
                    "source_in": 0, "playback_rate": 1, "volume": 1, "opacity": 1,
                    "label": "Base shot", "properties": {},
                },
                {
                    "clip_id": "clip-top", "asset_id": "a2", "track_id": "top",
                    "start": 2, "duration": 5, "kind": "image",
                    "source_in": 0, "playback_rate": 1, "volume": 1, "opacity": 1,
                    "label": "Portrait", "properties": {},
                },
            ],
        },
    }


def test_clip_for_playhead_selects_topmost_active_visual_clip():
    selected = BrowserPreviewPanel._clip_for_playhead(_document(), 3.0)
    assert selected == {
        "id": "clip-top",
        "assetId": "a2",
        "number": 2,
        "label": "Portrait",
        "assetName": "top.jpg",
        "kind": "image",
    }


def test_clip_for_playhead_returns_none_outside_visual_clip_interval():
    assert BrowserPreviewPanel._clip_for_playhead(_document(), 9.0) is not None
    assert BrowserPreviewPanel._clip_for_playhead(_document(), 10.0) is None


def test_clip_for_playhead_ignores_hidden_tracks():
    document = _document()
    document["timeline"]["tracks"][1]["visible"] = False
    selected = BrowserPreviewPanel._clip_for_playhead(document, 3.0)
    assert selected["id"] == "clip-base"


def test_clip_for_playhead_selects_image_asset_on_overlay_layer():
    document = _document()
    document["assets"][1]["media_type"] = "image"
    document["timeline"]["clips"][1]["kind"] = "overlay"
    selected = BrowserPreviewPanel._clip_for_playhead(document, 3.0)
    assert selected is not None
    assert selected["id"] == "clip-top"
    assert selected["kind"] == "image"
