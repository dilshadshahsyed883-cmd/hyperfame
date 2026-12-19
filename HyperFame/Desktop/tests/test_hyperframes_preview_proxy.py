import copy
import json
import shutil
import subprocess
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from hyperfame.preview.server import PreviewServer, _browser_video_proxy


def test_hyperframes_proxy_is_cached_and_served_without_changing_project(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("FFmpeg and FFprobe required")
    encoders = subprocess.check_output([ffmpeg, "-hide_banner", "-encoders"], text=True)
    if not all(codec in encoders for codec in ("libvpx-vp9", "libopus", "libx264")):
        pytest.skip("Compatible FFmpeg encoders required")
    source = tmp_path / "title.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                    "color=red:s=320x180:r=30:d=1", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=1", "-c:v", "libx264",
                    "-c:a", "aac", "-shortest", str(source)], check=True)
    original = source.read_bytes()
    doc = {"assets": [
        {"asset_id": "hf", "path": str(source), "media_type": "video"},
        {"asset_id": "ordinary", "path": str(source), "media_type": "video"},
    ], "timeline": {"duration": 1, "tracks": [
        {"track_id": "hf-track", "name": "HyperFrames", "order": 1},
        {"track_id": "normal-track", "name": "Visuals"},
    ], "clips": [
        {"asset_id": "hf", "track_id": "hf-track", "kind": "video", "start": 0,
         "duration": 1, "properties": {"hyperframes_segment": "title"}},
        {"asset_id": "ordinary", "track_id": "normal-track", "kind": "video",
         "start": 0, "duration": 1},
    ]}}
    before = copy.deepcopy(doc)
    server = PreviewServer()
    try:
        page = server.start(tmp_path, doc)
        prefix = server.origin + server.token_prefix
        with urlopen(page) as response:
            html = response.read().decode()
        assert "preview-proxy/hf" in html
        assert "preview-proxy/ordinary" not in html
        assert "prepareProxy(item)" in html
        cache = tmp_path / "cache" / ".hyperfame-managed" / "browser"
        assert not list(cache.glob("hf-proxy-*.webm"))
        url = prefix + "preview-proxy/hf"
        with urlopen(Request(url, method="HEAD"), timeout=30) as response:
            assert response.headers["Content-Type"] == "video/webm"
        proxy, = list(cache.glob("hf-proxy-*.webm"))
        first_mtime = proxy.stat().st_mtime_ns
        with urlopen(Request(url, headers={"Range": "bytes=0-3"})) as response:
            assert response.status == 206
            assert response.read() == b"\x1a\x45\xdf\xa3"
        assert proxy.stat().st_mtime_ns == first_mtime
        metadata = json.loads(subprocess.check_output(
            [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(proxy)]))
        codecs = {stream["codec_name"] for stream in metadata["streams"]}
        assert codecs == {"vp9", "opus"}
        assert abs(float(metadata["format"]["duration"]) - 1) < .1
        with urlopen(prefix + "assets/hf") as response:
            assert response.read() == original
        with pytest.raises(HTTPError) as exc:
            urlopen(prefix + "preview-proxy/ordinary")
        assert exc.value.code == 404
        assert doc == before and source.read_bytes() == original
        server.start(tmp_path, doc)
        with urlopen(Request(server.origin + server.token_prefix + "preview-proxy/hf", method="HEAD")):
            pass
        assert proxy.stat().st_mtime_ns == first_mtime
    finally:
        server.stop()


def test_failed_proxy_conversion_does_not_publish_partial_output(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required")
    source = tmp_path / "broken.mp4"
    source.write_bytes(b"not an MP4")
    with pytest.raises(subprocess.CalledProcessError):
        _browser_video_proxy(source, tmp_path)
    assert list(tmp_path.iterdir()) == [source]
