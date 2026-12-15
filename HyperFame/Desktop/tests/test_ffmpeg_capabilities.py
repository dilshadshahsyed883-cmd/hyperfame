from __future__ import annotations

from hyperfame.modules.ai_video_studio.engines.video_renderer import check_render_capability


def test_ffmpeg_capability_requires_original_pipeline_artifacts(tmp_path):
    ready, missing = check_render_capability(tmp_path)
    assert not ready
    assert "Narration/narration.mp3" in missing
    assert "Analysis/transcript.json" in missing
    assert "pipeline images or extracted video clips" in missing


def test_ffmpeg_capability_accepts_complete_original_pipeline_inputs(tmp_path):
    narration = tmp_path / "Narration" / "narration.mp3"
    transcript = tmp_path / "Analysis" / "transcript.json"
    image = tmp_path / "Ratio_Studio_Images" / "scene.png"
    for path in (narration, transcript, image):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test")

    ready, missing = check_render_capability(tmp_path)
    assert ready
    assert missing == []
