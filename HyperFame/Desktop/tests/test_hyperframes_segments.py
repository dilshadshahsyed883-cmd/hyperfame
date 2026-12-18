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
