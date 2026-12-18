from __future__ import annotations

from pathlib import Path

import hyperfame.integrations.gpu_worker.adapter as adapter
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack


def _project(root: Path, clips, tracks, assets=None, metadata=None):
    return {
        "schema_version": 1,
        "project_id": "gpu-compatibility-test",
        "title": "GPU Compatibility Test",
        "settings": {"width": 1920, "height": 1080, "fps": 30},
        "assets": assets or [],
        "timeline": TimelineDocument(
            fps=30, tracks=tracks, clips=clips,
            duration=max((clip.end for clip in clips), default=0.0),
        ).to_dict(),
        "metadata": metadata or {},
    }


def test_c_builder_visual_controls_map_to_native_gpu_contract(tmp_path):
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    (media_dir / "wide.png").write_bytes(b"test")
    (media_dir / "portrait.png").write_bytes(b"test")

    track = TimelineTrack(name="Visuals", kind="video", track_id="V1", order=0)
    first = TimelineClip(
        asset_id="wide", track_id="V1", start=0, duration=2,
        kind="image", clip_id="visual-1",
        properties={
            "c_builder_generated": True, "role": "visual",
            "fit_mode": "contain", "background_color": "#101820",
            "opacity": 0.8, "transition": "cut",
            "keywords": ["football"], "match_score": 0.8,
        },
    )
    second = TimelineClip(
        asset_id="portrait", track_id="V1", start=2, duration=2,
        kind="image", clip_id="visual-2",
        properties={
            "c_builder_generated": True, "role": "visual",
            "fit_mode": "cover", "background_color": "#101820",
            "opacity": 0.65, "scaleX": 1.2, "scaleY": 0.8, "transition": "cross-fade",
            "transition_duration": 0.4,
        },
    )
    assets = [
        {"asset_id": "wide", "path": "media/wide.png", "media_type": "image",
         "width": 1920, "height": 1080},
        {"asset_id": "portrait", "path": "media/portrait.png", "media_type": "image",
         "width": 1080, "height": 1920},
    ]
    manifest = adapter.build_concat_manifest(
        tmp_path, _project(tmp_path, [first, second], [track], assets)
    )
    by_id = {clip["id"]: clip for clip in manifest["clips"]}

    assert by_id["visual-1"]["opacity"] == 0.8
    assert by_id["visual-1"]["background"] == {"kind": "color", "color": "#101820"}
    assert by_id["visual-1"]["canvasRole"] == "backdrop"
    assert "crop" not in by_id["visual-1"]
    assert by_id["visual-2"]["opacity"] == 0.65
    assert by_id["visual-2"]["stretchX"] == 1.2
    assert by_id["visual-2"]["stretchY"] == 0.8
    assert by_id["visual-2"]["crop"]["top"] == by_id["visual-2"]["crop"]["bottom"]
    assert by_id["visual-2"]["transitionIn"] == {
        "id": "concat.cross-dissolve", "duration": 0.4
    }


def test_c_builder_caption_style_and_animation_keys_are_preserved(tmp_path, monkeypatch):
    monkeypatch.setattr(adapter, "resolve_gpu_font_family", lambda family: "Inter")
    track = TimelineTrack(name="Captions", kind="text", track_id="T1", order=0)
    clip = TimelineClip(
        asset_id="caption:1", track_id="T1", start=0, duration=3,
        kind="text", clip_id="caption-1", label="Caption",
        properties={
            "c_builder_generated": True, "role": "caption",
            "text": "A test caption",
            "style": {
                "font": "Arial", "size": 48, "fontWeight": 700, "align": "left",
                "italic": True, "color": "#ffffff", "outline": "#000000",
                "strokeWidth": 2, "shadow": True, "position": "bottom",
                "background": "#112233", "backgroundOpacity": 0.5,
                "backgroundPaddingX": 0.02, "backgroundPaddingY": 0.01,
                "backgroundRadius": 0.01, "tracking": 0.0,
                "lineHeight": 1.2, "opacity": 0.9, "maxWidth": 0.84,
            },
            "keyframes": [
                {"property": "opacity", "at": 0.0, "value": 0.0, "interpolation": "ease-out"},
                {"property": "opacity", "at": 0.2, "value": 1.0, "interpolation": "ease-out"},
            ],
        },
    )
    manifest = adapter.build_concat_manifest(
        tmp_path, _project(tmp_path, [clip], [track])
    )
    native = manifest["clips"][0]

    assert native["kind"] == "text"
    assert native["text"]["content"] == "A test caption"
    assert native["text"]["fontFamily"] == "Inter"
    assert native["text"]["fontSize"] == 48 / 1080
    assert native["text"]["fontWeight"] == 700
    assert native["text"]["align"] == "left"
    assert native["text"]["italic"] is True
    assert native["text"]["strokeColor"] == "#000000"
    assert native["text"]["strokeWidth"] == 2 / 1080
    assert native["text"]["background"] == "#11223380"
    assert native["offsetY"] == 0.35
    assert [key["property"] for key in native["keys"]] == ["opacity", "opacity"]


def test_imported_native_shape_layer_and_compound_metadata_are_not_flattened(tmp_path):
    track = TimelineTrack(name="Overlay", kind="overlay", track_id="O1", order=0)
    shape = TimelineClip(
        asset_id="concat-native:shape-1", track_id="O1", start=0, duration=2,
        kind="overlay", clip_id="shape-1",
        properties={
            "concat_native_kind": "shape",
            "concat_native_clip": {
                "id": "shape-1", "kind": "shape", "trackId": "O1",
                "shape": {"kind": "square", "size": 0.4, "fill": "#ffffff"},
                "mask": {"shape": "circle", "width": 0.5, "height": 0.5},
                "blend": "screen",
            },
        },
    )
    native_document = {
        "concat": "0.1.0", "version": 1, "name": "Original",
        "video": {"width": 1920, "height": 1080, "rateNum": 30, "rateDen": 1},
        "media": [], "tracks": [], "clips": [], "fonts": [],
        "timelines": [{
            "id": "TL1", "name": "Timeline 1",
            "video": {"width": 1920, "height": 1080, "rateNum": 30, "rateDen": 1},
            "tracks": [], "clips": [],
            "concatCompoundStylesV1": {"group-1": {"opacity": 0.8}},
            "concatCompoundGeometryV1": {"group-1": {"x": 0.1, "y": 0.2}},
        }],
        "activeTimelineId": "TL1",
    }
    project = _project(
        tmp_path, [shape], [track],
        metadata={"concat_bridge": {"document": native_document, "active_timeline_id": "TL1"}},
    )
    manifest = adapter.build_concat_manifest(tmp_path, project)

    assert manifest["clips"][0]["kind"] == "shape"
    assert manifest["clips"][0]["shape"]["kind"] == "square"
    assert manifest["clips"][0]["mask"]["shape"] == "circle"
    assert manifest["clips"][0]["blend"] == "screen"
    assert manifest["timelines"][0]["concatCompoundStylesV1"]["group-1"]["opacity"] == 0.8
    assert manifest["timelines"][0]["concatCompoundGeometryV1"]["group-1"]["x"] == 0.1


def test_non_native_resolution_is_rejected_with_specific_compatibility_message(tmp_path):
    project = {
        "schema_version": 1,
        "settings": {"width": 3840, "height": 2160, "fps": 30},
        "assets": [],
        "timeline": {"version": 1, "fps": 30, "duration": 0, "tracks": [], "clips": []},
    }
    try:
        adapter.build_concat_manifest(tmp_path, project)
    except adapter.GPUCompatibilityError as exc:
        assert "1920x1080, 30 fps SDR" in str(exc)
    else:
        raise AssertionError("The fixed-resolution worker must reject unsupported project dimensions.")


def test_unmapped_desktop_properties_fail_closed(tmp_path):
    track = TimelineTrack(name="Visuals", kind="video", track_id="V1", order=0)
    clip = TimelineClip(
        asset_id="missing", track_id="V1", start=0, duration=1,
        kind="video", clip_id="unknown-property",
        properties={"experimental_filter": {"strength": 0.5}},
    )
    project = _project(
        tmp_path, [clip], [track],
        assets=[{"asset_id": "missing", "path": "media.mp4", "media_type": "video"}],
    )
    try:
        adapter.build_concat_manifest(tmp_path, project)
    except adapter.GPUCompatibilityError as exc:
        assert "experimental_filter" in str(exc)
    else:
        raise AssertionError("Unknown Desktop render properties must never be silently discarded.")


def test_raw_ffmpeg_filtergraphs_are_rejected_instead_of_dropped(tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"placeholder")
    track = TimelineTrack(name="Visuals", kind="video", track_id="V1", order=0)
    clip = TimelineClip(
        asset_id="clip", track_id="V1", start=0, duration=1,
        kind="video", clip_id="raw-filter",
        properties={"filter": "eq=contrast=1.2"},
    )
    project = _project(
        tmp_path, [clip], [track],
        assets=[{"asset_id": "clip", "path": "clip.mp4", "media_type": "video"}],
    )
    try:
        adapter.build_concat_manifest(tmp_path, project)
    except adapter.GPUCompatibilityError as exc:
        assert "raw FFmpeg filter string" in str(exc)
    else:
        raise AssertionError("Raw FFmpeg filtergraphs must be rejected before GPU upload.")

def _write_gpu_transition_catalogue(root: Path, monkeypatch, transition_ids):
    catalogue = root / "cloud_render" / "scenebuilder" / "hybrid" / "gpu_ui_capabilities.json"
    catalogue.parent.mkdir(parents=True)
    import json

    catalogue.write_text(json.dumps({"transitions": transition_ids}), encoding="utf-8")
    monkeypatch.setattr(adapter, "source_root", lambda: root)


def test_full_scene_builder_transition_id_and_controls_map_without_loss(tmp_path, monkeypatch):
    _write_gpu_transition_catalogue(tmp_path, monkeypatch, ["concat.blur-dissolve"])
    (tmp_path / "first.png").write_bytes(b"first")
    (tmp_path / "second.png").write_bytes(b"second")
    track = TimelineTrack(name="Visuals", kind="video", track_id="V1", order=0)
    first = TimelineClip(
        asset_id="first", track_id="V1", start=0, duration=2,
        kind="image", clip_id="visual-1",
    )
    second = TimelineClip(
        asset_id="second", track_id="V1", start=2, duration=2,
        kind="image", clip_id="visual-2",
        properties={
            "transition": {
                "id": "concat.blur-dissolve",
                "duration": 0.6,
                "params": {"softness": 1.2, "strength": 45},
            },
        },
    )
    assets = [
        {"asset_id": "first", "path": "first.png", "media_type": "image"},
        {"asset_id": "second", "path": "second.png", "media_type": "image"},
    ]

    manifest = adapter.build_concat_manifest(
        tmp_path, _project(tmp_path, [first, second], [track], assets)
    )
    native = next(item for item in manifest["clips"] if item["id"] == "visual-2")

    assert native["transitionIn"] == {
        "id": "concat.blur-dissolve",
        "duration": 0.6,
        "params": {"softness": 1.2, "strength": 45},
    }


def test_unknown_scene_builder_transition_is_rejected_before_packaging(tmp_path, monkeypatch):
    _write_gpu_transition_catalogue(tmp_path, monkeypatch, ["concat.blur-dissolve"])
    (tmp_path / "first.png").write_bytes(b"first")
    (tmp_path / "second.png").write_bytes(b"second")
    track = TimelineTrack(name="Visuals", kind="video", track_id="V1", order=0)
    first = TimelineClip(
        asset_id="first", track_id="V1", start=0, duration=2,
        kind="image", clip_id="visual-1",
    )
    second = TimelineClip(
        asset_id="second", track_id="V1", start=2, duration=2,
        kind="image", clip_id="visual-2",
        properties={"transition": "concat.not-a-real-transition"},
    )
    assets = [
        {"asset_id": "first", "path": "first.png", "media_type": "image"},
        {"asset_id": "second", "path": "second.png", "media_type": "image"},
    ]

    try:
        adapter.build_concat_manifest(
            tmp_path, _project(tmp_path, [first, second], [track], assets)
        )
    except adapter.GPUCompatibilityError as exc:
        assert "not present in the pinned Scene Builder GPU catalogue" in str(exc)
    else:
        raise AssertionError("Unknown native GPU transitions must fail before ZIP creation.")


def test_imported_native_effects_transitions_masks_and_motion_survive_gpu_export(tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"video placeholder")
    track = TimelineTrack(name="Visuals", kind="video", track_id="V1", order=0)
    native_clip = {
        "id": "native-clip",
        "kind": "video",
        "trackId": "V1",
        "mediaId": "asset-1",
        "videoEffects": [
            {"id": "concat.adjust", "params": {"exposure": 0.5}, "enabled": True},
            {"id": "concat.lut-teal-orange", "params": {"intensity": 75}, "enabled": True},
            {"id": "concat.particles-snow", "params": {"amount": 0.4}, "enabled": True},
        ],
        "transitionIn": {
            "id": "concat.blur-dissolve",
            "duration": 0.5,
            "params": {"softness": 1.1, "strength": 42},
        },
        "mask": {"shape": "rounded-rectangle", "width": 0.8, "height": 0.8},
        "keys": [
            {"property": "scale", "at": 0.0, "value": 1.0, "ease": "linear"},
            {"property": "scale", "at": 1.0, "value": 1.2, "ease": "out"},
        ],
        "speedCurve": [{"at": 0.0, "speed": 1.0}, {"at": 1.0, "speed": 1.5}],
        "blend": "screen",
    }
    clip = TimelineClip(
        asset_id="asset-1", track_id="V1", start=0, duration=2,
        kind="video", clip_id="native-clip",
        properties={"concat_native_clip": native_clip, "concat_native_kind": "video"},
    )
    assets = [{
        "asset_id": "asset-1", "path": str(media), "media_type": "video",
        "duration": 3, "has_audio": True, "has_video": True,
    }]

    manifest = adapter.build_concat_manifest(
        tmp_path, _project(tmp_path, [clip], [track], assets)
    )
    exported = manifest["clips"][0]

    assert exported["videoEffects"] == native_clip["videoEffects"]
    assert exported["transitionIn"] == native_clip["transitionIn"]
    assert exported["mask"] == native_clip["mask"]
    assert exported["keys"] == native_clip["keys"]
    assert exported["speedCurve"] == native_clip["speedCurve"]
    assert exported["blend"] == "screen"


def test_desktop_edits_override_imported_clip_without_mutating_it(tmp_path):
    media = tmp_path / "scene.mp4"
    media.write_bytes(b"video")
    original = {
        "offsetX": 0, "offsetY": 4,
        "transitionIn": {"id": "concat.push", "duration": .4},
        "videoEffects": [{"id": "concat.gaussian-blur", "params": {"radius": 3}}],
        "crop": {"left": .2, "right": 0, "top": 0, "bottom": 0},
    }
    track = TimelineTrack(name="Visuals", kind="video", track_id="V1", order=0)
    clip = TimelineClip(
        asset_id="a", track_id="V1", start=0, duration=2, kind="video", clip_id="v",
        properties={"concat_native_clip": original, "transform": {"x": 100},
                    "blur": 20, "fit_mode": "cover", "transition": "cut"},
    )
    assets = [{"asset_id": "a", "path": str(media), "media_type": "video",
               "width": 1920, "height": 1080, "duration": 2}]
    project = _project(tmp_path, [clip], [track], assets)
    result = adapter.build_concat_manifest(tmp_path, project)["clips"][0]
    assert (result["offsetX"], result["offsetY"]) == (100, 4)
    assert "transitionIn" not in result
    assert result["videoEffects"][0]["params"]["radius"] == 20
    assert original["videoEffects"][0]["params"]["radius"] == 3
    assert result["crop"]["left"] == .2
    assert abs(result["crop"]["top"] - .1) < 1e-8
    assert abs(result["crop"]["bottom"] - .1) < 1e-8


def test_zero_blur_keeps_unrelated_effects():
    native = {"videoEffects": [{"id": "concat.gaussian-blur"}, {"id": "concat.contrast"}]}
    adapter._map_desktop_visual_properties(None, {"blur": 0}, native, "video", None, 1920, 1080)
    assert native["videoEffects"] == [{"id": "concat.contrast"}]
