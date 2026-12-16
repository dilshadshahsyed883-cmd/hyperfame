from copy import deepcopy
from pathlib import Path

from hyperfame.core.media_library import MediaAsset
from hyperfame.core.timeline import TimelineDocument
from hyperfame.core.transcript import TranscriptCue
from hyperfame.modules.c_builder.engine import (
    _weighted_visual_plan,
    build_timeline,
    validate_production_readiness,
)
from hyperfame.modules.c_builder.models import CBuilderPreferences


def _asset(asset_id: str, media_type: str, duration: float | None = None) -> MediaAsset:
    extension = {"video": ".mp4", "image": ".jpg", "audio": ".wav"}[media_type]
    filename = f"{asset_id}{extension}"
    return MediaAsset(
        asset_id=asset_id,
        path=f"/virtual-media/{filename}",
        relative_path=filename,
        filename=filename,
        media_type=media_type,
        extension=extension,
        size_bytes=1024,
        duration=duration,
        has_audio=media_type == "audio",
        has_video=media_type == "video",
    )


def _visual_assets(count: int = 12) -> list[MediaAsset]:
    return [
        *[_asset(f"video-{index}", "video", 60.0) for index in range(count)],
        *[_asset(f"image-{index}", "image") for index in range(count)],
    ]


def _cues(duration: float = 30.0) -> list[TranscriptCue]:
    return [TranscriptCue(1, 0.0, duration, "A documentary about the story and its key moments.")]


def _plan(preferences: CBuilderPreferences, assets=None):
    assets = assets or _visual_assets()
    return _weighted_visual_plan(
        _cues(),
        assets,
        video_percent=preferences.video_percent,
        image_percent=preferences.image_percent,
        keyword_rules=None,
        total_duration=30.0,
        preferences=preferences,
    )


def test_planner_is_deterministic_for_a_fixed_seed():
    preferences = CBuilderPreferences(random_seed=91)
    first = _plan(preferences)
    second = _plan(preferences)
    assert [
        (item.asset_id, item.media_type, item.start, item.duration)
        for item in first
    ] == [
        (item.asset_id, item.media_type, item.start, item.duration)
        for item in second
    ]


def test_planner_respects_duration_ranges_and_sequence_limits():
    preferences = CBuilderPreferences(
        max_consecutive_video=3,
        max_consecutive_image=2,
        random_seed=12,
    )
    plan = _plan(preferences)
    assert abs(sum(item.duration for item in plan) - 30.0) <= 0.001
    previous = None
    run_length = 0
    for item in plan:
        low, high = (
            (preferences.video_min_seconds, preferences.video_max_seconds)
            if item.media_type == "video"
            else (preferences.image_min_seconds, preferences.image_max_seconds)
        )
        assert low <= item.duration <= high
        run_length = run_length + 1 if item.media_type == previous else 1
        previous = item.media_type
        limit = (
            preferences.max_consecutive_video
            if item.media_type == "video"
            else preferences.max_consecutive_image
        )
        assert run_length <= limit


def test_repeat_limit_is_a_hard_per_asset_cap():
    assets = [_asset("video-a", "video", 60), _asset("video-b", "video", 60),
              _asset("image-a", "image"), _asset("image-b", "image")]
    preferences = CBuilderPreferences(repeat_limit=0, random_seed=5)
    plan = _plan(preferences, assets)
    used = {}
    for item in plan:
        if item.asset_id:
            used[item.asset_id] = used.get(item.asset_id, 0) + 1
    assert used
    assert max(used.values()) == 1
    assert any(item.asset_id is None for item in plan)


def test_readiness_reports_missing_background_music(tmp_path):
    preferences = CBuilderPreferences(music_enabled=True, music_asset_id="missing")
    project = {"timeline": TimelineDocument().to_dict()}
    readiness = validate_production_readiness(
        tmp_path, project, _visual_assets(), _cues(), preferences
    )
    assert readiness["ready"] is False
    assert any("background music" in error.lower() for error in readiness["errors"])


def test_preview_build_is_non_persistent_and_ducks_music_during_supporting_clip(tmp_path):
    main_assets = _visual_assets()
    supporting = _asset("supporting-cutaway", "video", 2.0)
    music = _asset("background-track", "audio", 60.0)
    assets = [*main_assets, supporting, music]
    original = {
        "title": "Planner Test",
        "timeline": TimelineDocument().to_dict(),
        "metadata": {"c_builder": {"selected_asset_ids": [asset.asset_id for asset in main_assets]}},
        "assets": [],
    }
    working = deepcopy(original)
    preferences = CBuilderPreferences(
        music_enabled=True,
        music_asset_id=music.asset_id,
        music_volume=0.2,
        music_supporting_volume=0.04,
        repeat_limit=3,
        random_seed=7,
    )
    plan, timeline = build_timeline(
        tmp_path,
        working,
        assets,
        _cues(),
        preferences,
        supporting_placements=[{
            "asset_id": supporting.asset_id,
            "anchor_seconds": 10.0,
            "source_start": 0.0,
            "source_end": 2.0,
            "order": 0,
        }],
        persist=False,
    )
    assert original["timeline"]["clips"] == []
    assert not (Path(tmp_path) / "hyperfame.project.json").exists()
    music_clips = [
        clip for clip in timeline.clips
        if clip.properties.get("role") == "music"
    ]
    assert len(music_clips) == 3
    assert [clip.volume for clip in music_clips] == [0.2, 0.04, 0.2]
    assert sum(1 for item in plan if item.get("asset_id")) > 0
