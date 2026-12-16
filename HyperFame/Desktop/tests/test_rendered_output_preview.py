from __future__ import annotations

from urllib.request import urlopen

from hyperfame.core.timeline import TimelineDocument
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



def test_native_preview_accepts_bounded_range_and_ignores_old_render(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hyperfame.preview.server.application_data_dir",
        lambda: tmp_path / "app-data",
    )
    project_root = tmp_path / "project"
    exports = project_root / "Exports"
    exports.mkdir(parents=True)
    (exports / ".preview_pending.mp4").write_bytes(b"stale-render")
    timeline = TimelineDocument().to_dict()
    timeline["duration"] = 20.0
    document = {
        "title": "C Builder Snapshot",
        "assets": [],
        "timeline": timeline,
    }

    server = PreviewServer()
    try:
        url = server.start(
            project_root,
            document,
            start_seconds=5.0,
            end_seconds=9.0,
            force_native=True,
        )
        assert server.mode == "native"
        with urlopen(url, timeout=5) as response:
            html = response.read().decode("utf-8")
        assert '"start": 5.0' in html
        assert '"end": 9.0' in html
        assert "No visual scenes are available yet" in html
    finally:
        server.stop()
