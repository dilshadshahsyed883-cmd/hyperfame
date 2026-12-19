from pathlib import Path

import pytest

from hyperfame.core.project import create_project
from hyperfame.integrations.hyperframes.segments import discover_segments, prepare_segment, insert_segment
from hyperfame.integrations.hyperframes.project_sync import WORKSPACE_DIRECTORY


def test_render_segment_snapshot_and_upsert(tmp_path):
    doc = create_project(tmp_path, "Demo")
    workspace = tmp_path / WORKSPACE_DIRECTORY
    (workspace / "compositions").mkdir(parents=True)
    (workspace / "compositions/intro.html").write_text(
        '<template><div id="root" data-composition-id="intro"><div data-start="0" data-duration="3"></div></div></template>')
    original = '<div class="clip" data-composition-id="intro" data-composition-src="compositions/intro.html" data-start="7" data-duration="3"></div>'
    (workspace / "index.html").write_text(original)
    segment, = discover_segments(tmp_path, doc)
    assert (segment.start, segment.duration) == (7, 3)
    snapshot = tmp_path / "snapshot"
    prepare_segment(tmp_path, doc, segment, snapshot)
    assert (workspace / "index.html").read_text() == original
    assert 'data-start="0" data-duration="3.000000"' in (snapshot / "index.html").read_text()
    assert (snapshot / "compositions/intro.html").exists()
    assert "background:transparent" in (snapshot / "index.html").read_text()
    assert "background:#000" not in (snapshot / "index.html").read_text()
    first = tmp_path / "media/first.mp4"
    first.write_bytes(b"video")
    updated = insert_segment(tmp_path, doc, segment, first)
    clip, = updated["timeline"]["clips"]
    assert clip["start"] == 7 and clip["duration"] == 3
    assert updated["timeline"]["duration"] == 10
    second = tmp_path / "media/second.mp4"
    second.write_bytes(b"new video")
    updated = insert_segment(tmp_path, updated, segment, second)
    assert len(updated["timeline"]["clips"]) == len(updated["assets"]) == 1
    assert updated["timeline"]["clips"][0]["clip_id"] == clip["clip_id"]
    assert updated["assets"][0]["relative_path"] == "media/second.mp4"
    assert not doc["timeline"]["clips"]


def test_missing_render_does_not_insert(tmp_path):
    doc = create_project(tmp_path, "Demo")
    from hyperfame.integrations.hyperframes.segments import Segment
    with pytest.raises(ValueError):
        insert_segment(tmp_path, doc, Segment("intro", 0, 2), tmp_path / "missing.mp4")


def test_track_toggle_persists_for_future_segments_and_gpu_manifest(tmp_path):
    from hyperfame.core.timeline import TimelineTrack, TimelineClip, TimelineDocument
    from hyperfame.integrations.hyperframes.segments import (
        Segment, hyperframes_track_state, set_hyperframes_tracks_enabled,
    )
    from hyperfame.integrations.gpu_worker.adapter import build_concat_manifest

    doc = create_project(tmp_path, "Track toggle")
    regular = TimelineTrack(name="Visuals", track_id="regular")
    regular_file = tmp_path / "media/regular.mp4"
    regular_file.write_bytes(b"regular")
    doc["assets"] = [{"asset_id": "regular", "path": str(regular_file),
                      "media_type": "video", "duration": 10, "width": 1920, "height": 1080}]
    doc["timeline"] = TimelineDocument(tracks=[regular], clips=[
        TimelineClip(asset_id="regular", track_id="regular", start=0, duration=10)
    ], duration=10).to_dict()
    doc = set_hyperframes_tracks_enabled(doc, False)
    assert hyperframes_track_state(doc) == (False, 0, 0)

    file = tmp_path / "media/hf.mp4"
    file.write_bytes(b"segment")
    doc = insert_segment(tmp_path, doc, Segment("intro", 2, 4), file)
    doc = insert_segment(tmp_path, doc, Segment("overlap", 4, 2), file)
    assert hyperframes_track_state(doc) == (False, 2, 2)
    tracks = {track["track_id"]: track for track in doc["timeline"]["tracks"]}
    assert tracks["regular"]["visible"] and not tracks["regular"]["muted"]
    assert all(not track["visible"] and track["muted"] for ident, track in tracks.items() if ident != "regular")
    manifest = build_concat_manifest(tmp_path, doc)
    gpu_tracks = {track["id"]: track for track in manifest["tracks"]}
    assert all(not track["visible"] and track["muted"] for ident, track in gpu_tracks.items() if ident != "regular")

    enabled = set_hyperframes_tracks_enabled(doc, True)
    assert hyperframes_track_state(enabled) == (True, 2, 2)
    assert enabled["timeline"]["clips"] == doc["timeline"]["clips"]
    assert enabled["assets"] == doc["assets"]
    assert all(track["visible"] and not track["muted"] for track in enabled["timeline"]["tracks"])
    assert not doc["timeline"]["tracks"][1]["visible"]  # no in-place mutation


def test_snapshot_resolves_bundled_anton_and_keeps_linked_css(tmp_path, monkeypatch):
    from hyperfame.integrations.hyperframes import segments

    doc = create_project(tmp_path, "Fonts")
    workspace = tmp_path / WORKSPACE_DIRECTORY
    folder = workspace / "compositions"
    folder.mkdir(parents=True)
    (folder / "style.css").write_text(".title { font-family: Anton, sans-serif; color: red; }")
    original = '<template><link rel="stylesheet" href="style.css"><div id="root" data-composition-id="intro"><div class="title">Test</div></div></template>'
    child = folder / "intro.html"
    child.write_text(original)
    (workspace / "index.html").write_text('<div data-composition-id="intro" data-composition-src="compositions/intro.html" data-start="0" data-duration="2"></div>')
    font_source = tmp_path / "font-library"
    font_source.mkdir()
    (font_source / "Anton-Regular.ttf").write_bytes(b"fixture-font")
    (font_source / "LICENSE-Anton.txt").write_text("fixture notice")
    monkeypatch.setattr(segments, "_bundled_font_inventory", lambda: (font_source, [{
        "family": "Anton", "files": [{"path": "Anton-Regular.ttf", "weight": 400, "italic": False}],
        "license_path": "LICENSE-Anton.txt",
    }]))
    snapshot = tmp_path / "snapshot"
    segment, = segments.discover_segments(tmp_path, doc)
    segments.prepare_segment(tmp_path, doc, segment, snapshot)
    normalized = (snapshot / "compositions/intro.html").read_text()
    assert "@font-face" in normalized and 'font-family: "Anton"' in normalized
    assert "../assets/hyperfame-managed-fonts/Anton-Regular.ttf" in normalized
    assert "color: red" in normalized
    assert (snapshot / "assets/hyperfame-managed-fonts/Anton-Regular.ttf").read_bytes() == b"fixture-font"
    assert (snapshot / "assets/hyperfame-managed-fonts/LICENSE-Anton.txt").exists()
    assert child.read_text() == original
    segments.provision_segment_fonts(snapshot)
    assert (snapshot / "compositions/intro.html").read_text() == normalized
