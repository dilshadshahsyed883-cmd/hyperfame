"""Run inside the HyperFame worker image with --gpus all. Requires NVDEC and NVENC."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile


def main():
    from cloud_render.scenebuilder.hybrid.render import render_project

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source = root / "source.mp4"
        output = root / "render.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
            "-frames:v", "30", "-c:v", "h264_nvenc", "-pix_fmt", "yuv420p", str(source),
        ], check=True, timeout=60)
        project = {
            "version": 1,
            "video": {"width": 1920, "height": 1080, "rateNum": 30, "rateDen": 1, "colorSpace": "sdr"},
            "tracks": [{"id": "v1", "visible": True}],
            "media": [{"id": "src", "kind": "video", "path": str(source), "duration": 1,
                       "hasAudio": False, "hasVideo": True, "width": 1280, "height": 720}],
            "clips": [{"id": "c1", "kind": "video", "mediaId": "src", "trackId": "v1",
                       "start": 0, "duration": 1, "sourceStart": 0,
                       "videoEffects": [{"id": "concat.gaussian-blur", "enabled": True,
                                         "params": {"radius": 3}}]}],
        }
        (root / "concat.json").write_text(json.dumps(project), encoding="utf-8")
        result = render_project(root, output)
        stream, = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
            "-show_entries", "stream=codec_name,width,height,nb_read_frames,avg_frame_rate",
            "-of", "json", str(output),
        ], timeout=60))["streams"]
        if (result["encoder"] != "nvenc-h264" or stream != {
            "codec_name": "h264", "width": 1920, "height": 1080,
            "avg_frame_rate": "30/1", "nb_read_frames": "30",
        }):
            raise RuntimeError(f"Unexpected hardware render: {result}, {stream}")
        print(json.dumps({"render": result, "stream": stream}))


if __name__ == "__main__":
    main()
