from __future__ import annotations

from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from hyperfame.preview.server import PreviewServer, _project_fingerprint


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


def test_hyperframes_preview_is_confined_to_synchronized_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hyperfame.preview.server.application_data_dir",
        lambda: tmp_path / "app-data",
    )
    project_root = tmp_path / "project"
    workspace = project_root / ".hyperfame" / "hyperframes"
    workspace.mkdir(parents=True)
    (workspace / "index.html").write_text("<html>official composition</html>", encoding="utf-8")
    (project_root / "private.txt").write_text("not for preview", encoding="utf-8")
    document = {"assets": [], "timeline": {}}
    (workspace / "hyperfame-sync.json").write_text(
        __import__("json").dumps({"native_project_sha256": _project_fingerprint(document)}),
        encoding="utf-8",
    )

    server = PreviewServer()
    try:
        preview_url = server.start(project_root, document)
        assert server.mode == "hyperframes"
        with urlopen(preview_url, timeout=5) as response:
            assert b"official composition" in response.read()

        parsed = urlsplit(preview_url)
        prefix = parsed.path.rsplit("hf/index.html", 1)[0]
        traversal = f"{server.origin}{prefix}hf/%2e%2e/%2e%2e/private.txt"
        try:
            urlopen(traversal, timeout=5)
            assert False, "Static preview paths must remain within the synchronized workspace."
        except HTTPError as exc:
            assert exc.code == 404
    finally:
        server.stop()


def test_stale_hyperframes_workspace_falls_back_to_current_native_project(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hyperfame.preview.server.application_data_dir",
        lambda: tmp_path / "app-data",
    )
    project_root = tmp_path / "project"
    workspace = project_root / ".hyperfame" / "hyperframes"
    workspace.mkdir(parents=True)
    (workspace / "index.html").write_text("<html>old composition</html>", encoding="utf-8")
    (workspace / "hyperfame-sync.json").write_text(
        '{"native_project_sha256":"stale"}', encoding="utf-8"
    )
    document = {"title": "Current project", "assets": [], "timeline": {"clips": []}}

    server = PreviewServer()
    try:
        server.start(project_root, document)
        assert server.mode == "native"
    finally:
        server.stop()
