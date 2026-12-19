"""Native render speed regressions: retain effects and honest throughput metrics."""
import inspect
import shutil
import subprocess

import pytest

from hyperfame.core.project import create_project, save_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.modules.ai_video_studio.engines.native_renderer import (
    _transform_filters, render_native_project,
)


def test_static_transforms_skip_per_frame_filters_but_animation_does_not():
    static = _transform_filters("1920", "1080", "0.00000000", animated_scale=False)
    assert "eval=init" in static
    assert "rotate=" not in static
    animated = _transform_filters("1920*(1+t)", "1080", "t", animated_scale=True)
    assert "eval=frame" in animated
    assert "rotate=angle='t*PI/180'" in animated
    rotated = _transform_filters("1920", "1080", "10", animated_scale=False)
    assert "rotate=" in rotated
    assert inspect.signature(render_native_project).parameters["preset"].default == "veryfast"


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg required")
def test_static_render_keeps_duration_and_does_not_report_output_fps_as_throughput(tmp_path):
    from PIL import Image
    doc = create_project(tmp_path, "Native render", width=320, height=180, fps=24)
    file = tmp_path / "media" / "still.png"
    Image.new("RGB", (320, 180), "red").save(file)
    asset_id = "still"
    track = TimelineTrack("Visuals")
    doc["assets"] = [{"asset_id": asset_id, "relative_path": "media/still.png", "media_type": "image"}]
    doc["timeline"] = TimelineDocument(fps=24, tracks=[track], clips=[
        TimelineClip(asset_id=asset_id, track_id=track.track_id, start=0, duration=1, kind="image")
    ], duration=1).to_dict()
    save_project(tmp_path, doc)
    events = []
    result = render_native_project(tmp_path, output_file=tmp_path / "result.mp4", progress=events.append)
    assert result["encoder_preset"] == "veryfast"
    assert result["duration_seconds"] == pytest.approx(1, abs=0.1)
    assert (tmp_path / "result.mp4").stat().st_size > 0
    assert any("Finalizing MP4" in event["stage"] for event in events)
    assert any("Verifying output" in event["stage"] for event in events)
    assert events[-1]["output_fps"] == 24
    assert "fps" not in events[-1]
    pixels = subprocess.check_output([
        shutil.which("ffmpeg"), "-v", "error", "-ss", "0.5", "-i", str(tmp_path / "result.mp4"),
        "-frames:v", "1", "-vf", "crop=4:4:10:10", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])
    assert pixels[0] > 200 and pixels[1] < 30 and pixels[2] < 30
