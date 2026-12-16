from __future__ import annotations

from pathlib import Path

import pytest

from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.integrations.gpu_worker.bundle import prepare_project_bundle, read_bundle_manifest


def test_original_concat_pack_restore_round_trip(tmp_path):
    repository_root = Path(__file__).resolve().parents[3]
    original_packager = repository_root / "Source" / "Scene-Builder" / "cloud_render" / "scenebuilder" / "project_bundle.py"
    if not original_packager.is_file():
        pytest.skip("Original Scene Builder submodule is not initialized in this test job.")

    project_root = tmp_path / "project"
    media = project_root / "media" / "scene.png"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"minimal test image bytes")

    track = TimelineTrack(name="Visuals", kind="video", track_id="track-1", order=0)
    clip = TimelineClip(
        asset_id="asset-1", track_id="track-1", start=0, duration=1,
        kind="image", clip_id="clip-1", label="scene.png",
    )
    project = {
        "schema_version": 1,
        "settings": {"width": 1920, "height": 1080, "fps": 30},
        "assets": [{"asset_id": "asset-1", "path": "media/scene.png", "media_type": "image"}],
        "timeline": TimelineDocument(fps=30, tracks=[track], clips=[clip], duration=1).to_dict(),
    }
    archive = tmp_path / "original-concat.zip"

    result = prepare_project_bundle(project_root, project, archive)
    manifest = read_bundle_manifest(archive)

    assert result["round_trip_verified"] is True
    assert result["bundle_version"] == 1
    assert result["references"] == 1
    assert len(manifest["clips"]) == 1
    assert len(manifest["media"]) == 1
