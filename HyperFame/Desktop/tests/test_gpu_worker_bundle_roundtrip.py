from __future__ import annotations

import json
import zipfile
from pathlib import Path

from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.integrations.gpu_worker.bundle import prepare_project_bundle, read_bundle_manifest


def _project(tmp_path: Path):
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
        "assets": [{
            "asset_id": "asset-1",
            "path": "media/scene.png",
            "media_type": "image",
        }],
        "timeline": TimelineDocument(
            fps=30, tracks=[track], clips=[clip], duration=1
        ).to_dict(),
    }
    return project_root, project


def test_native_concat_pack_restore_round_trip_without_scene_builder(tmp_path):
    project_root, project = _project(tmp_path)
    archive = tmp_path / "native-concat.zip"

    result = prepare_project_bundle(project_root, project, archive)
    manifest = read_bundle_manifest(archive)

    assert result["round_trip_verified"] is True
    assert result["bundle_version"] == 1
    assert result["references"] == 1
    assert result["render_contract"]["id"] == "concat-cuda-hybrid-v1"
    assert result["render_contract"]["version"] == 2
    assert len(manifest["clips"]) == 1
    assert len(manifest["media"]) == 1

    with zipfile.ZipFile(archive, "r") as bundle:
        names = set(bundle.namelist())
        control = json.loads(bundle.read("bundle.json"))
        assert "project/concat.json" in names
        assert len(names) == 3
        assert control["version"] == 1
        assert control["references"][0]["member"].startswith("media/")


def test_native_packager_preserves_source_project_and_media(tmp_path):
    project_root, project = _project(tmp_path)
    original_manifest = project_root / "concat.json"
    original_manifest.write_text(json.dumps({
        "version": 1,
        "media": [{"id": "existing", "path": str(project_root / "media" / "scene.png")}],
        "tracks": [],
        "clips": [],
    }), encoding="utf-8")
    original_bytes = original_manifest.read_bytes()
    media_path = project_root / "media" / "scene.png"
    original_media = media_path.read_bytes()

    from hyperfame.integrations.gpu_worker.packager import pack
    archive = tmp_path / "preserve.zip"
    pack(project_root, archive)

    assert original_manifest.read_bytes() == original_bytes
    assert media_path.read_bytes() == original_media


def test_native_packager_rejects_overwrite(tmp_path):
    project_root, project = _project(tmp_path)
    archive = tmp_path / "existing.zip"
    archive.write_bytes(b"keep")
    from hyperfame.integrations.gpu_worker.packager import pack

    try:
        pack(project_root, archive)
    except ValueError:
        pass
    else:
        raise AssertionError("Native packager must not overwrite an existing archive.")
    assert archive.read_bytes() == b"keep"


def test_bundle_progress_and_same_count_corruption(tmp_path, monkeypatch):
    from hyperfame.integrations.gpu_worker import bundle
    root, project = _project(tmp_path)
    output = tmp_path / "bad.zip"
    real_restore = bundle.restore
    updates = []

    def corrupt(archive, target, **kwargs):
        real_restore(archive, target, **kwargs)
        path = target / "concat.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["timelines"][0]["clips"][0]["opacity"] = .2
        path.write_text(json.dumps(document), encoding="utf-8")

    monkeypatch.setattr(bundle, "restore", corrupt)
    try:
        prepare_project_bundle(root, project, output, progress=lambda n, msg: updates.append(n))
    except bundle.BundleError as exc:
        assert "round-trip" in str(exc)
    else:
        raise AssertionError("Changed properties must invalidate the ZIP")
    assert updates == sorted(updates)
    assert any(25 <= n <= 65 for n in updates)
    assert any(65 < n <= 95 for n in updates)
    assert not output.exists()
