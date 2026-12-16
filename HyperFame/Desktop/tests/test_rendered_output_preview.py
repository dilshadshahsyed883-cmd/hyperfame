from __future__ import annotations

from urllib.request import urlopen

from hyperfame.preview.server import PreviewServer


def test_latest_ffmpeg_output_is_available_in_embedded_preview(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hyperfame.preview.server.application_data_dir",
        lambda: tmp_path / "app-data",
    )
    project_root = tmp_path / "project"
    exports = project_root / "Exports"
    exports.mkdir(parents=True)
    output = exports / ".preview_pending.mp4"
    output.write_bytes(b"fake-mp4-bytes")

    server = PreviewServer()
    try:
        url = server.start(
            project_root,
            {"title": "Rendered Project", "assets": [], "timeline": {"clips": []}},
        )
        assert server.mode == "rendered-output"
        with urlopen(url, timeout=5) as response:
            html = response.read().decode("utf-8")
        assert "<video controls" in html
        assert "rendered-output" in html

        with urlopen(f"{server.origin}{server.token_prefix}assets/rendered-output", timeout=5) as response:
            assert response.read() == b"fake-mp4-bytes"
    finally:
        server.stop()


def test_rendered_output_symlink_cannot_escape_project(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hyperfame.preview.server.application_data_dir",
        lambda: tmp_path / "app-data",
    )
    project_root = tmp_path / "project"
    exports = project_root / "Exports"
    exports.mkdir(parents=True)
    outside = tmp_path / "private.mp4"
    outside.write_bytes(b"private")
    try:
        (exports / "final_video.mp4").symlink_to(outside)
    except (OSError, NotImplementedError):
        return

    server = PreviewServer()
    try:
        server.start(project_root, {"assets": [], "timeline": {"clips": []}})
        assert server.mode == "native"
        assert "private" not in server.url
    finally:
        server.stop()
