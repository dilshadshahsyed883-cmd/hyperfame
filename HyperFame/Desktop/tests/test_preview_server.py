from __future__ import annotations

import json
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from hyperfame.preview.server import PreviewServer, _preview_keyframes
from hyperfame.integrations.hyperframes.project_sync import is_current_sync, _project_fingerprint, sync_project


def _project(root):
    media = root / "media"
    media.mkdir(parents=True)
    (media / "sample.mp4").write_bytes(b"0123456789")
    return {
        "title": "Preview Security Test",
        "assets": [{
            "asset_id": "clip-1",
            "filename": "sample.mp4",
            "media_type": "video",
            "path": "media/sample.mp4",
        }],
        "timeline": {
            "version": 1,
            "fps": 30,
            "duration": 2,
            "tracks": [{
                "track_id": "track-1",
                "name": "Video",
                "kind": "video",
                "order": 0,
            }],
            "clips": [{
                "clip_id": "scene-1",
                "asset_id": "clip-1",
                "track_id": "track-1",
                "start": 0,
                "duration": 2,
                "kind": "video",
                "source_in": 0,
                "playback_rate": 1,
                "volume": 1,
                "opacity": 1,
                "label": "Opening scene",
                "properties": {},
            }],
        },
    }


def test_native_preview_serves_only_allowlisted_project_assets(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hyperfame.preview.server.application_data_dir",
        lambda: tmp_path / "app-data",
    )
    project_root = tmp_path / "project"
    project_root.mkdir()
    document = _project(project_root)
    server = PreviewServer()
    try:
        preview_url = server.start(project_root, document)
        parsed = urlsplit(preview_url)
        assert parsed.hostname == "127.0.0.1"
        assert server.port == parsed.port

        with urlopen(preview_url, timeout=5) as response:
            html = response.read().decode("utf-8")
        assert "Native composition preview" in html
        assert "Opening scene" in html

        asset_url = f"{server.origin}{server.token_prefix}assets/clip-1"
        request = Request(asset_url, headers={"Range": "bytes=2-5"})
        with urlopen(request, timeout=5) as response:
            assert response.status == 206
            assert response.headers["Content-Range"] == "bytes 2-5/10"
            assert response.read() == b"2345"

        traversal = f"{server.origin}{server.token_prefix}assets/%2e%2e%2fsecret.txt"
        try:
            urlopen(traversal, timeout=5)
            assert False, "Unlisted asset identifiers must not be served."
        except HTTPError as exc:
            assert exc.code == 404
    finally:
        server.stop()


def test_hyperframes_sync_manifest_matches_current_project(tmp_path):
    project_root = tmp_path / "project"
    workspace = project_root / ".hyperfame" / "hyperframes"
    workspace.mkdir(parents=True)
    document = {"title": "Current", "assets": [], "timeline": {"clips": []}}
    manifest = {
        "schema_version": 2,
        "native_project_sha256": _project_fingerprint(document),
    }
    (workspace / "hyperfame-sync.json").write_text(json.dumps(manifest), encoding="utf-8")

    assert is_current_sync(workspace, document)
    changed = {**document, "title": "Changed after sync"}
    assert not is_current_sync(workspace, changed)


def test_stale_hyperframes_sync_manifest_is_not_current(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "hyperfame-sync.json").write_text(
        '{"native_project_sha256":"stale"}', encoding="utf-8"
    )
    assert not is_current_sync(workspace, {"assets": [], "timeline": {}})

def test_native_preview_contains_selected_object_keyframe_animation(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hyperfame.preview.server.application_data_dir",
        lambda: tmp_path / "app-data",
    )
    project_root = tmp_path / "project"
    project_root.mkdir()
    document = _project(project_root)
    document["timeline"]["clips"][0]["properties"] = {
        "keyframes": [
            {"time": 0, "property": "position_x", "value": 0, "interpolation": "linear"},
            {"time": 2, "property": "position_x", "value": 320, "interpolation": "ease-out"},
        ]
    }
    server = PreviewServer()
    try:
        url = server.start(project_root, document)
        with urlopen(url, timeout=5) as response:
            html = response.read().decode("utf-8")
        assert "animatedValue" in html
        assert "position_x" in html
        assert "ease-out" in html
    finally:
        server.stop()


def test_native_preview_normalizes_bulk_animation_keyframe_map():
    frames = _preview_keyframes({
        "keyframes": {
            "scale": [
                {"at": 0.0, "value": 1.0, "interpolation": "linear"},
                {"at": 0.85, "value": 1.18, "interpolation": "ease-in-out"},
            ]
        }
    }, 2.0)

    assert [row["property"] for row in frames] == [
        "scale_x", "scale_y", "scale_x", "scale_y"
    ]
    assert [row["time"] for row in frames] == [0.0, 0.0, 1.7, 1.7]
    assert all(row["interpolation"] in {"linear", "ease-in-out"} for row in frames)


def test_hyperframes_sync_exports_bulk_image_animation_as_seekable_css(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    source = media / "still.png"
    source.write_bytes(b"image-fixture")
    document = {
        "title": "Animated Still",
        "project_id": "animation-preview-test",
        "settings": {"width": 1920, "height": 1080, "fps": 30},
        "assets": [{
            "asset_id": "image-asset",
            "filename": "still.png",
            "media_type": "image",
            "path": str(source),
            "relative_path": "media/still.png",
        }],
        "timeline": {
            "version": 1,
            "fps": 30,
            "duration": 2,
            "tracks": [{
                "track_id": "image-track",
                "name": "Images",
                "kind": "image",
                "order": 0,
            }],
            "clips": [{
                "clip_id": "animated-image",
                "asset_id": "image-asset",
                "track_id": "image-track",
                "start": 0,
                "duration": 2,
                "kind": "image",
                "source_in": 0,
                "playback_rate": 1,
                "volume": 1,
                "opacity": 1,
                "label": "Animated still",
                "properties": {
                    "keyframes": {
                        "scale": [
                            {"at": 0.0, "value": 1.0, "interpolation": "linear"},
                            {"at": 0.85, "value": 1.18, "interpolation": "ease-in-out"},
                        ]
                    }
                },
            }],
        },
    }

    result = sync_project(tmp_path, document)
    html = result.composition_file.read_text(encoding="utf-8")

    assert "data-start=\"0.000000\" data-duration=\"2.000000\"" in html
    assert "@keyframes hf-motion-" in html
    assert "85.000000%" in html
    assert "scale(1.180000,1.180000)" in html
    assert "animation-fill-mode:both" in html
    manifest = json.loads(result.manifest_file.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 2
