"""Alpha must survive the segment clip, proxy and native export."""
import shutil
import subprocess

import pytest

from hyperfame.core.project import create_project, save_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.integrations.hyperframes.segments import Segment, insert_segment, validate_video
from hyperfame.preview.server import _browser_video_proxy


def _run(*args):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-threads", "1",
                                    "-filter_threads", "1", *map(str, args)])


@pytest.fixture
def alpha_segment(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg required")
    encoders = subprocess.check_output(["ffmpeg", "-hide_banner", "-encoders"], text=True)
    if "libvpx-vp9" not in encoders:
        pytest.skip("VP9 alpha encoder required")
    file = tmp_path / "overlay.webm"
    # Upper-left is intentionally fully transparent, center is opaque red.
    _run("-f", "lavfi", "-i", "color=black@0:s=64x64:r=10:d=1,format=rgba,"
         "drawbox=x=16:y=16:w=32:h=32:color=red@1:t=fill:replace=1",
         "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-threads", "1", file)
    return file


def _pixel(file, x, y, *, webm=False):
    decoder = ["-c:v", "libvpx-vp9"] if webm else []
    raw = _run(*decoder, "-i", file, "-frames:v", "1",
               "-vf", "format=rgba", "-pix_fmt", "rgba", "-f", "rawvideo", "-")
    offset = (y * 64 + x) * 4
    return tuple(raw[offset:offset + 4])


def test_alpha_segment_validation_and_proxy(tmp_path, alpha_segment):
    doc = create_project(tmp_path / "project", "Alpha", width=64, height=64, fps=10)
    segment = Segment("title", 0, 1)
    assert validate_video(alpha_segment, doc, segment) is False
    proxy = _browser_video_proxy(alpha_segment, tmp_path)
    assert _pixel(proxy, 0, 0, webm=True)[3] < 5
    assert _pixel(proxy, 32, 32, webm=True)[3] > 250

    opaque = tmp_path / "opaque.mp4"
    _run("-f", "lavfi", "-i", "color=black:s=64x64:r=10:d=1",
         "-c:v", "libx264", opaque)
    with pytest.raises(ValueError, match="no alpha channel"):
        validate_video(opaque, doc, segment)


def test_native_export_composites_alpha_over_underlying_media(tmp_path, alpha_segment):
    pytest.importorskip("PySide6")
    from PIL import Image
    from hyperfame.modules.ai_video_studio.engines.native_renderer import render_native_project

    doc = create_project(tmp_path / "project", "Alpha", width=64, height=64, fps=10)
    root = tmp_path / "project"
    base = root / "media" / "base.png"
    Image.new("RGB", (64, 64), "blue").save(base)
    layer = root / "media" / alpha_segment.name
    shutil.copyfile(alpha_segment, layer)
    track = TimelineTrack(name="Visual")
    doc["assets"] = [{"asset_id": "base", "path": str(base), "media_type": "image"}]
    doc["timeline"] = TimelineDocument(fps=10, duration=1, tracks=[track], clips=[
        TimelineClip(asset_id="base", track_id=track.track_id, kind="image", start=0, duration=1)
    ]).to_dict()
    doc = insert_segment(root, doc, Segment("title", 0, 1), layer)
    save_project(root, doc)
    output = root / "exports" / "out.mp4"
    render_native_project(root, output_file=output)
    r, g, b, _ = _pixel(output, 0, 0)
    assert b > 200 and r < 40 and g < 40
    r, g, b, _ = _pixel(output, 32, 32)
    assert r > 200 and b < 40 and g < 40


def test_gpu_worker_refuses_active_alpha_clip_instead_of_losing_transparency(tmp_path):
    from hyperfame.integrations.gpu_worker.adapter import build_concat_manifest, GPUCompatibilityError
    from hyperfame.integrations.hyperframes.segments import set_hyperframes_tracks_enabled

    doc = create_project(tmp_path, "Alpha")
    segment = tmp_path / "media" / "overlay.webm"
    segment.write_bytes(b"fixture")
    doc = insert_segment(tmp_path, doc, Segment("title", 0, 1), segment)
    with pytest.raises(GPUCompatibilityError, match="does not preserve HyperFrames video alpha"):
        build_concat_manifest(tmp_path, doc)
    # A hidden segment must not block the ordinary GPU pipeline.
    disabled = set_hyperframes_tracks_enabled(doc, False)
    assert build_concat_manifest(tmp_path, disabled)["tracks"][0]["visible"] is False
