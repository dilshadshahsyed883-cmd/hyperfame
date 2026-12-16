from __future__ import annotations

import json
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from hyperfame.preview.server import PreviewServer
from hyperfame.integrations.hyperframes.project_sync import is_current_sync, sync_project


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
    from hyperfame.core.timeline import TimelineDocument

    project_root = tmp_path / "project"
    project_root.mkdir()
    document = {
        "schema_version": 1,
        "project_id": "preview-sync-test",
        "title": "Current",
        "settings": {"width": 1920, "height": 1080, "fps": 30},
        "assets": [],
        "timeline": TimelineDocument().to_dict(),
        "metadata": {},
    }
    result = sync_project(project_root, document)
    workspace = result.workspace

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


def test_native_preview_uses_project_canvas_and_clip_presentation_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hyperfame.preview.server.application_data_dir",
        lambda: tmp_path / "app-data",
    )
    project_root = tmp_path / "project"
    project_root.mkdir()
    document = _project(project_root)
    document["settings"] = {"width": 1080, "height": 1920, "background_color": "#123456"}
    document["timeline"]["clips"][0]["properties"] = {
        "fit_mode": "contain",
        "blur": 0,
        "videoEffects": [{"id": "concat.blur", "parameters": {"radius": 8}}],
        "filter": "grayscale(0.2)",
        "transition": "cross-fade",
    }
    server = PreviewServer()
    try:
        url = server.start(project_root, document)
        with urlopen(url, timeout=5) as response:
            html = response.read().decode("utf-8")
        assert '"width": 1080' in html
        assert '"height": 1920' in html
        assert '"background": "#123456"' in html
        assert "stage.style.aspectRatio=canvasWidth+' / '+canvasHeight" in html
        assert "objectFit" in html
        assert '"blur": 8.0' in html
        assert "blur(" in html
        assert "playbackRate" in html
        assert "cross-fade" in html
    finally:
        server.stop()


def test_missing_media_warning_is_visible_in_preview(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hyperfame.preview.server.application_data_dir",
        lambda: tmp_path / "app-data",
    )
    project_root = tmp_path / "project"
    project_root.mkdir()
    document = _project(project_root)
    document["assets"][0]["path"] = "media/not-found.mp4"
    server = PreviewServer()
    try:
        url = server.start(project_root, document)
        with urlopen(url, timeout=5) as response:
            html = response.read().decode("utf-8")
        assert "#status{display:block" in html
        assert "Missing media:" in html
        assert "Opening scene" in html
    finally:
        server.stop()
