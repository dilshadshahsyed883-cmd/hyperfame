from __future__ import annotations

import json
from pathlib import Path

import pytest

from hyperfame.core.media_library import MediaAsset
from hyperfame.core.project import load_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.modules.c_builder.manifest import _load_package_metadata
from hyperfame.modules.headless_production.c_builder import (
    CBuilderHeadless,
    CBuilderHeadlessError,
)


def make_story(root: Path) -> tuple[Path, Path]:
    narration = root / "Narration"
    clips = root / "Clips"
    narration.mkdir(parents=True)
    clips.mkdir(parents=True)
    audio = narration / "sample.mp3"
    audio.write_bytes(b"fake-mp3-for-headless-test")
    (narration / "sample.json").write_text(json.dumps({
        "segments": [
            {"id": "s1", "start": 0.0, "end": 2.0, "text": "Opening line"},
            {"id": "s2", "start": 2.0, "end": 4.0, "text": "Closing line"},
        ]
    }), encoding="utf-8")
    (clips / "city.png").write_bytes(b"fake-image-one")
    (clips / "stadium.png").write_bytes(b"fake-image-two")
    return audio, clips


def patch_audio_duration(monkeypatch):
    import hyperfame.modules.headless_production.c_builder as module
    monkeypatch.setattr(module, "probe_audio_duration", lambda _path: 4.0)


def test_inspect_returns_stable_inventory_and_native_template(tmp_path, monkeypatch):
    patch_audio_duration(monkeypatch)
    make_story(tmp_path)
    service = CBuilderHeadless({"allowed_roots": [tmp_path]})

    first = service.inspect({"projectFolder": str(tmp_path)})
    second = service.inspect({"projectFolder": str(tmp_path)})

    assert first["revision"] == second["revision"]
    assert first["story"] == "sample"
    assert first["narrationCount"] == 2
    assert first["timelinePlanSchema"] == "concat.cbuilder.timeline-plan"
    assert first["timelineTemplate"]["concat"] == "0.1.0"
    assert len(first["mediaInventory"]) == 3
    assert first["mediaInventoryCount"] == 3
    assert first["timelineTemplate"]["timelines"][0]["clips"][0]["kind"] == "audio"


def test_inspect_requires_exact_story_when_multiple_pairs_exist(tmp_path, monkeypatch):
    patch_audio_duration(monkeypatch)
    make_story(tmp_path)
    narration = tmp_path / "Narration"
    (narration / "second.mp3").write_bytes(b"second-mp3")
    (narration / "second.json").write_text(json.dumps({
        "segments": [{"start": 0, "end": 4, "text": "Second story"}]
    }), encoding="utf-8")

    service = CBuilderHeadless({"allowed_roots": [tmp_path], "c_builder_root": str(tmp_path)})
    result = service.inspect({"projectFolder": str(tmp_path)})
    assert result["selectionRequired"] is True
    assert result["stories"] == ["sample", "second"]

    selected = service.inspect({"story": "second"})
    assert selected["story"] == "second"


def test_legacy_generation_creates_native_project_and_archives_only_used_visuals(tmp_path, monkeypatch):
    patch_audio_duration(monkeypatch)
    audio, clips = make_story(tmp_path)
    service = CBuilderHeadless({"allowed_roots": [tmp_path]})
    inspected = service.inspect({"projectFolder": str(tmp_path)})

    result = service.generate({
        "projectFolder": str(tmp_path),
        "expectedRevision": inspected["revision"],
        "confirm": True,
    })

    project_root = Path(result["projectPath"])
    loaded_root, project = load_project(project_root)
    assert loaded_root == project_root
    assert result["rendered"] is False
    assert result["exported"] is False
    assert len(project["timeline"]["clips"]) >= 3
    assert audio.is_file()  # narration is never archived
    archived = clips / "used"
    assert archived.is_dir()
    visual_assets = [row for row in project["assets"] if row["media_type"] == "image"]
    used_asset_ids = {
        clip["asset_id"] for clip in project["timeline"]["clips"]
        if clip["kind"] in {"image", "video"}
    }
    assert used_asset_ids
    for asset in visual_assets:
        asset_path = Path(asset["path"])
        assert asset_path.is_file()
        if asset["asset_id"] in used_asset_ids:
            assert archived in asset_path.parents
        else:
            assert asset_path.parent == clips
    assert result["archive"]["movedCount"] == len(used_asset_ids)
    assert result["archive"]["expectedCount"] == len(used_asset_ids)


def test_timeline_plan_imports_complete_native_timeline_and_archives_collision_safely(tmp_path, monkeypatch):
    patch_audio_duration(monkeypatch)
    _audio, clips = make_story(tmp_path)
    (clips / "used").mkdir()
    (clips / "used" / "city.png").write_bytes(b"pre-existing-archive")
    service = CBuilderHeadless({"allowed_roots": [tmp_path]})
    inspected = service.inspect({"projectFolder": str(tmp_path)})
    template = inspected["timelineTemplate"]
    inventory = {row["filename"]: row for row in inspected["mediaInventory"]}
    image = inventory["city.png"]
    document = json.loads(json.dumps(template))
    timeline = document["timelines"][0]
    timeline["tracks"].append({
        "id": "T1", "name": "Visuals", "visible": True, "muted": False,
    })
    document["media"].append({
        "id": "visual-city", "path": image["path"], "name": image["filename"],
        "kind": "image", "hasAudio": False,
    })
    timeline["clips"].append({
        "id": "city-shot", "trackId": "T1", "mediaId": "visual-city",
        "name": "City", "kind": "image", "start": 0.0, "duration": 2.0,
        "sourceStart": 0.0, "speed": 1.0, "volume": 1.0, "opacity": 1.0,
    })
    plan = {
        "schema": "concat.cbuilder.timeline-plan",
        "version": 1,
        "source": {
            "builderRevision": inspected["revision"],
            "assetIds": [image["assetId"]],
            "story": inspected["story"],
        },
        "document": document,
        "editorialNotes": "Native timeline test",
    }

    result = service.generate({
        "projectFolder": str(tmp_path),
        "expectedRevision": inspected["revision"],
        "confirm": True,
        "timelinePlan": plan,
    })
    project_root = Path(result["projectPath"])
    _, project = load_project(project_root)
    city_asset = next(row for row in project["assets"] if row["asset_id"] == image["assetId"])
    archived = Path(city_asset["path"])
    assert archived.is_file()
    assert archived.name == "city (2).png"
    assert city_asset["relative_path"] == archived.relative_to(tmp_path).as_posix()
    assert (clips / "used" / "city.png").read_bytes() == b"pre-existing-archive"
    assert (project_root / "timeline-plan.json").is_file()
    assert result["rendered"] is False


def test_timeline_plan_rejects_stale_revision_before_creating_project(tmp_path, monkeypatch):
    patch_audio_duration(monkeypatch)
    make_story(tmp_path)
    service = CBuilderHeadless({"allowed_roots": [tmp_path]})
    inspected = service.inspect({"projectFolder": str(tmp_path)})
    plan = {
        "schema": "concat.cbuilder.timeline-plan", "version": 1,
        "source": {"builderRevision": "0" * 64, "assetIds": []},
        "document": inspected["timelineTemplate"],
    }

    with pytest.raises(CBuilderHeadlessError, match="stale inventory revision"):
        service.generate({
            "projectFolder": str(tmp_path),
            "expectedRevision": inspected["revision"],
            "confirm": True,
            "timelinePlan": plan,
        })
    output = tmp_path / "Zip and Project Folder"
    assert not output.exists()


def test_generation_requires_explicit_confirmation(tmp_path, monkeypatch):
    patch_audio_duration(monkeypatch)
    make_story(tmp_path)
    service = CBuilderHeadless({"allowed_roots": [tmp_path]})
    inspected = service.inspect({"projectFolder": str(tmp_path)})
    with pytest.raises(CBuilderHeadlessError, match="confirm:true"):
        service.generate({
            "projectFolder": str(tmp_path),
            "expectedRevision": inspected["revision"],
        })


def test_interrupted_archive_is_rolled_back_before_next_inspection(tmp_path, monkeypatch):
    import hashlib
    import os

    from hyperfame.core.project import create_project, save_project
    from hyperfame.core.timeline import TimelineClip, TimelineDocument
    from hyperfame.core.timeline_ops import add_clip, add_track
    from hyperfame.modules.headless_production.engine import project_revision

    patch_audio_duration(monkeypatch)
    _audio, clips = make_story(tmp_path)
    source = clips / "city.png"
    output = tmp_path / "Zip and Project Folder"
    output.mkdir()
    project_root = output / "Interrupted Project"
    project = create_project(project_root, "Interrupted Project")
    timeline = TimelineDocument.from_dict(project["timeline"])
    track = add_track(timeline, "Visuals", kind="video")
    clip = TimelineClip(asset_id="asset-city", track_id=track.track_id,
                        start=0, duration=2, kind="image", label="City")
    add_clip(timeline, clip)
    project["timeline"] = timeline.to_dict()
    project["assets"] = [{
        "asset_id": "asset-city", "filename": "city.png", "path": str(source),
        "media_type": "image", "duration": None, "width": 1920, "height": 1080,
    }]
    save_project(project_root, project)
    before_bytes = (project_root / "hyperfame.project.json").read_bytes()
    before_revision = project_revision(project)

    target = clips / "used" / "city.png"
    target.parent.mkdir()
    os.rename(source, target)
    project["assets"][0]["path"] = str(target)
    save_project(project_root, project)
    after_revision = project_revision(project)

    backup = project_root / ".hyperfame-cbuilder-project.backup"
    backup.write_bytes(before_bytes)
    journal = tmp_path / ".hyperfame-cbuilder-used.json"
    journal.write_text(json.dumps({
        "version": 1, "state": "pending", "project": str(project_root),
        "backup": str(backup), "backupSha256": hashlib.sha256(before_bytes).hexdigest(),
        "beforeProjectRevision": before_revision, "afterProjectRevision": after_revision,
        "moves": [{
            "source": str(source), "target": str(target),
            "sha256": hashlib.sha256(b"fake-image-one").hexdigest(),
        }],
        "transactions": [],
    }), encoding="utf-8")

    CBuilderHeadless({"allowed_roots": [tmp_path]}).inspect({
        "projectFolder": str(tmp_path),
    })

    assert source.is_file()
    assert not target.exists()
    _, restored = load_project(project_root)
    assert Path(restored["assets"][0]["path"]) == source
    state = json.loads(journal.read_text(encoding="utf-8"))
    assert state["state"] == "rolled_back"
    assert not backup.exists()


def test_project_package_metadata_applies_speed_text_and_sfx_with_supporting_time_map(tmp_path):
    clips = tmp_path / "Clips"
    sfx_folder = tmp_path / "SFX"
    clips.mkdir()
    sfx_folder.mkdir()
    video_path = clips / "scene.mp4"
    audio_path = sfx_folder / "click.wav"
    video_path.write_bytes(b"test-video")
    audio_path.write_bytes(b"test-audio")

    video_asset = MediaAsset(
        asset_id="video-asset",
        path=str(video_path.resolve()),
        relative_path="scene.mp4",
        filename="scene.mp4",
        media_type="video",
        extension=".mp4",
        size_bytes=video_path.stat().st_size,
        duration=5.0,
        has_video=True,
    )
    sfx_asset = MediaAsset(
        asset_id="sfx-asset",
        path=str(audio_path.resolve()),
        relative_path="click.wav",
        filename="click.wav",
        media_type="audio",
        extension=".wav",
        size_bytes=audio_path.stat().st_size,
        duration=5.0,
        has_audio=True,
    )
    assets = [video_asset, sfx_asset]
    payload = {
        "planning": {
            "version": 1,
            "overallVideoPercent": 70,
            "curve": [{"at": 0.0, "video": 0.6}, {"at": 1.0, "video": 0.2}],
            "imageSeconds": [2.0, 4.0],
            "videoSeconds": [3.0, 6.0],
            "maxVideos": 2,
            "maxImages": 3,
            "repeatLimit": 1,
            "allowRepeats": True,
            "seed": 7,
            "videoIntroSeconds": 2.0,
            "ratioBySeconds": True,
            "pins": [],
            "mediaSelection": {},
        },
        "videoSpeeds": [{"mediaFilename": "scene.mp4", "occurrence": 1, "speed": 2.0}],
        "typography": [{
            "text": "Opening title", "startSeconds": 1.0, "durationSeconds": 2.0,
            "style": {"fontFamily": "Inter"}, "offsetX": 0.1, "offsetY": 0.2, "scale": 1.1,
        }],
        "captions": [{
            "text": "A caption", "startSeconds": 2.0, "endSeconds": 3.0,
            "style": {"fontSize": 48},
        }],
        "soundEffects": [{
            "mediaFilename": "click.wav", "startSeconds": 1.5, "durationSeconds": 1.0,
            "sourceStartSeconds": 0.25, "volume": 0.8, "fadeInSeconds": 0.2,
            "fadeOutSeconds": 0.2,
        }],
    }
    package_metadata = _load_package_metadata(
        payload, tmp_path, assets, {}, narration_duration=4.0
    )

    service = CBuilderHeadless({})
    preference_values, compatibility = service._planning_profile_preferences(
        package_metadata["planning_profile"]
    )
    assert preference_values["video_percent"] == 70
    assert preference_values["image_percent"] == 30
    assert preference_values["opening_video_percent"] == 60
    assert preference_values["ending_video_percent"] == 20
    assert preference_values["image_min_seconds"] == 2
    assert preference_values["video_max_seconds"] == 6
    assert "ratioBySeconds" in compatibility["preservedOnlyFields"]
    assert "pins" in compatibility["preservedOnlyFields"]

    timeline = TimelineDocument(
        duration=4.0,
        tracks=[TimelineTrack(name="Video", kind="video", track_id="V1", order=0)],
        clips=[TimelineClip(
            asset_id="video-asset", track_id="V1", start=0.0, duration=4.0,
            kind="video", label="Scene",
        )],
    )
    project = {
        "timeline": timeline.to_dict(),
        "assets": [video_asset.to_dict()],
        "metadata": {"c_builder": {"plan_summary": {"intro_duration": 0.5}}},
    }
    supporting = [{
        "anchor_seconds": 2.0, "source_start": 0.0, "source_end": 1.0,
        "enabled": True,
    }]
    applied = service._apply_package_metadata(
        project, assets, package_metadata, supporting
    )

    updated = TimelineDocument.from_dict(project["timeline"])
    video_clip = next(clip for clip in updated.clips if clip.kind == "video")
    assert video_clip.playback_rate == 2.0
    typography = [clip for clip in updated.clips if clip.properties.get("role") == "typography"]
    captions = [clip for clip in updated.clips if clip.properties.get("role") == "caption"]
    sound_effects = [clip for clip in updated.clips if clip.properties.get("role") == "sound_effect"]
    assert sorted(round(clip.start, 2) for clip in typography) == [1.5, 3.5]
    assert [round(clip.start, 2) for clip in captions] == [3.5]
    assert sorted(round(clip.start, 2) for clip in sound_effects) == [2.0, 3.5]
    assert sorted(round(clip.source_in, 2) for clip in sound_effects) == [0.25, 0.75]
    assert len([asset for asset in project["assets"] if asset["asset_id"] == "sfx-asset"]) == 1
    assert updated.duration == 4.5
    assert applied == {
        "videoSpeedClips": 1,
        "typographyClips": 2,
        "captionClips": 1,
        "soundEffectClips": 2,
    }

