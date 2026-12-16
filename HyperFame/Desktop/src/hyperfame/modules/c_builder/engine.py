"""C Builder planning engine built on HyperFame's native project/timeline models."""

from __future__ import annotations

from math import ceil, floor, isfinite
from pathlib import Path
from random import Random
from typing import Iterable

from hyperfame.core.editorial_planner import VisualPlanItem, allocate_media_mix, extract_keywords, plan_to_dict, score_asset
from hyperfame.core.media_library import MediaAsset
from hyperfame.core.project import save_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.core.timeline_ops import add_clip, add_track
from hyperfame.core.transcript import TranscriptCue

from .catalog import keyword_for_asset
from .models import CBuilderPreferences
from .supporting import apply_supporting_insertions


def _track(timeline: TimelineDocument, name: str, kind: str) -> TimelineTrack:
    existing = next((item for item in timeline.tracks if item.name == name), None)
    return existing or add_track(timeline, name, kind=kind)



def _sequence_can_finish(video_left: int, image_left: int, max_video: int, max_image: int) -> bool:
    return (
        (not max_video or video_left <= max_video * (image_left + 1))
        and (not max_image or image_left <= max_image * (video_left + 1))
    )


def _plan_media_types(slot_count, preferences, video_percent, rng):
    mix = allocate_media_mix(
        slot_count, video_percent=video_percent, image_percent=100.0 - video_percent
    )
    video_left, image_left = mix["video"], mix["image"]
    if not _sequence_can_finish(
        video_left, image_left,
        preferences.max_consecutive_video, preferences.max_consecutive_image,
    ):
        raise ValueError("The selected image/video mix cannot satisfy the consecutive-run limits.")
    scores = [
        preferences.opening_video_percent
        + (preferences.ending_video_percent - preferences.opening_video_percent)
        * (index / max(1, slot_count - 1))
        + rng.random() * 1e-8
        for index in range(slot_count)
    ]
    threshold = sorted(scores, reverse=True)[video_left - 1] if video_left else float("inf")
    result, previous, run_length = [], "", 0
    for score in scores:
        preferred = "video" if score >= threshold else "image"
        chosen = None
        for kind in (preferred, "image" if preferred == "video" else "video"):
            remaining = video_left if kind == "video" else image_left
            limit = (
                preferences.max_consecutive_video if kind == "video"
                else preferences.max_consecutive_image
            )
            if remaining <= 0 or (limit and previous == kind and run_length >= limit):
                continue
            next_video = video_left - (kind == "video")
            next_image = image_left - (kind == "image")
            if not _sequence_can_finish(
                next_video, next_image,
                preferences.max_consecutive_video, preferences.max_consecutive_image,
            ):
                continue
            chosen = kind
            break
        if chosen is None:
            raise ValueError("The sequence limits cannot produce a complete image/video order.")
        if chosen == "video":
            video_left -= 1
        else:
            image_left -= 1
        run_length = run_length + 1 if chosen == previous else 1
        previous = chosen
        result.append(chosen)
    return result


def _find_slot_types(total_duration, preferences, video_percent, rng):
    image_mean = (preferences.image_min_seconds + preferences.image_max_seconds) / 2.0
    video_mean = (preferences.video_min_seconds + preferences.video_max_seconds) / 2.0
    video_share = video_percent / 100.0
    average = image_mean * (1.0 - video_share) + video_mean * video_share
    target = max(1, round(total_duration / max(0.1, average)))
    minimum = min(preferences.image_min_seconds, preferences.video_min_seconds)
    max_count = min(10000, max(1, floor(total_duration / minimum) + 1))
    candidates = sorted(range(1, max_count + 1), key=lambda n: (abs(n - target), n))
    for count in candidates:
        mix = allocate_media_mix(
            count, video_percent=video_percent, image_percent=100.0 - video_percent
        )
        low = mix["image"] * preferences.image_min_seconds + mix["video"] * preferences.video_min_seconds
        high = mix["image"] * preferences.image_max_seconds + mix["video"] * preferences.video_max_seconds
        if low - 0.001 <= total_duration <= high + 0.001:
            try:
                return _plan_media_types(count, preferences, video_percent, rng)
            except ValueError:
                pass
    raise ValueError(
        "Narration duration cannot fit the configured image/video duration ranges and run limits. "
        "Adjust the minimum/maximum durations or sequence limits."
    )


def _allocate_slot_durations(media_types, total_duration, preferences, rng):
    bounds = {
        "image": (preferences.image_min_seconds, preferences.image_max_seconds),
        "video": (preferences.video_min_seconds, preferences.video_max_seconds),
    }
    total_ms = round(total_duration * 1000)
    minimums = [ceil(bounds[k][0] * 1000 - 1e-9) for k in media_types]
    maximums = [floor(bounds[k][1] * 1000 + 1e-9) for k in media_types]
    if total_ms < sum(minimums) or total_ms > sum(maximums):
        raise ValueError("Configured media durations cannot cover the complete narration.")
    durations = [rng.randint(low, high) for low, high in zip(minimums, maximums)]
    delta = total_ms - sum(durations)
    order = list(range(len(durations)))
    rng.shuffle(order)
    for index in order:
        if delta > 0:
            change = min(delta, maximums[index] - durations[index])
            durations[index] += change
            delta -= change
        elif delta < 0:
            change = min(-delta, durations[index] - minimums[index])
            durations[index] -= change
            delta += change
        if delta == 0:
            break
    if delta:
        raise ValueError("Unable to distribute the exact narration duration within the configured ranges.")
    return [value / 1000.0 for value in durations]


def _weighted_visual_plan(
    cues, assets, *, video_percent, image_percent, keyword_rules,
    section_context=None, total_duration=None, preferences=None,
):
    """Build a deterministic narration-synchronised plan with hard sequence limits."""
    preferences = (preferences or CBuilderPreferences()).validate()
    cue_list = list(cues)
    duration = float(total_duration or max((cue.end for cue in cue_list), default=0.0))
    if not isfinite(duration) or duration <= 0:
        raise ValueError("Narration duration must be a finite positive number.")
    rng = Random(preferences.random_seed)
    kinds = {asset.media_type for asset in assets}
    if "video" not in kinds:
        video_percent, image_percent = 0.0, 100.0
    elif "image" not in kinds:
        video_percent, image_percent = 100.0, 0.0
    if abs(video_percent + image_percent - 100.0) > 0.001:
        raise ValueError("Image and video percentages must total 100.")
    media_types = _find_slot_types(duration, preferences, video_percent, rng)
    durations = _allocate_slot_durations(media_types, duration, preferences, rng)
    uses, plan, cursor = {}, [], 0.0
    max_uses = preferences.repeat_limit + 1
    for slot_index, (media_type, slot_duration) in enumerate(zip(media_types, durations)):
        slot_end = cursor + slot_duration
        overlapping = [cue for cue in cue_list if cue.start < slot_end and cue.end > cursor]
        context_text = " ".join(cue.text.strip() for cue in overlapping if cue.text.strip())
        if not context_text and section_context:
            context_text = " ".join(
                str(section.get("text", "")).strip()
                for section in section_context
                if section.get("text")
                and cursor < float(section.get("offset_seconds", 0.0))
                    + float(section.get("duration_seconds", 0.0))
                and slot_end > float(section.get("offset_seconds", 0.0))
            )
        keywords = extract_keywords(context_text)
        ranked = []
        for asset in assets:
            if asset.media_type != media_type or uses.get(asset.asset_id, 0) >= max_uses:
                continue
            if media_type == "video" and asset.duration is not None and asset.duration + 0.001 < slot_duration:
                continue
            group = keyword_for_asset(asset)
            rule = (keyword_rules or {}).get(
                f"{asset.media_type}:{group}", {"enabled": True, "weight": 50}
            )
            if not isinstance(rule, dict) or not rule.get("enabled", True):
                continue
            try:
                weight = int(rule.get("weight", 50))
            except (TypeError, ValueError):
                weight = 0
            if weight <= 0:
                continue
            raw_score = score_asset(keywords, asset)
            ranked.append((
                uses.get(asset.asset_id, 0),
                -(raw_score + 0.001) * min(weight, 100) / 100.0,
                -raw_score, rng.random(), asset.relative_path.casefold(), asset,
            ))
        ranked.sort(key=lambda row: row[:-1])
        chosen = ranked[0][-1] if ranked else None
        if chosen:
            uses[chosen.asset_id] = uses.get(chosen.asset_id, 0) + 1
        plan.append(VisualPlanItem(
            cue_index=overlapping[0].index if overlapping else slot_index + 1,
            start=cursor, duration=slot_duration, narration=context_text, keywords=keywords,
            asset_id=chosen.asset_id if chosen else None,
            asset_path=chosen.path if chosen else None,
            media_type=chosen.media_type if chosen else media_type,
            match_score=score_asset(keywords, chosen) if chosen else 0.0,
        ))
        cursor = slot_end
    return plan


def validate_production_readiness(
    project_root, project, assets, cues, preferences, *, keyword_rules=None, plan=None
):
    """Report actionable production preflight errors and warnings without mutation."""
    errors, warnings = [], []
    try:
        preferences.validate()
    except ValueError as exc:
        errors.append(str(exc))
    root = Path(project_root).expanduser()
    if not root.is_dir():
        errors.append("The selected project folder does not exist.")
    if not isinstance(project, dict) or not isinstance(project.get("timeline"), dict):
        errors.append("The HyperFame project or native timeline is invalid.")
    asset_list, cue_list = list(assets), list(cues)
    if not cue_list:
        errors.append("Narration transcript or timed cues are missing.")
    elif any(
        not isfinite(cue.start) or not isfinite(cue.end)
        or cue.start < 0 or cue.end <= cue.start for cue in cue_list
    ):
        errors.append("Narration contains invalid cue timing.")
    if not any(asset.media_type in {"image", "video"} for asset in asset_list):
        errors.append("Scan and select at least one image or video asset.")
    if preferences.narration_asset_id:
        narration = next((a for a in asset_list if a.asset_id == preferences.narration_asset_id), None)
        if narration is None or narration.media_type != "audio":
            errors.append("The selected narration audio is missing from the scanned library.")
    else:
        warnings.append("No narration audio is selected; the plan will use transcript timing only.")
    if preferences.intro_mode == "automatic" and preferences.intro_asset_id:
        intro = next((a for a in asset_list if a.asset_id == preferences.intro_asset_id), None)
        if intro is None or intro.media_type != "video":
            errors.append("The selected intro must be an available video asset.")
    if preferences.music_enabled:
        music_asset = by_id.get(preferences.music_asset_id)
        if music_asset is None or music_asset.media_type != "audio":
            raise ValueError("Choose a valid audio file for background music, or disable music.")
        music_track = _track(timeline, "C Builder — Music", "audio")
        music_duration = max((clip.end for clip in timeline.clips), default=0.0) - intro_duration
        if music_duration > 0:
            supporting_ranges = [
                (max(intro_duration, clip.start), min(timeline.duration or clip.end, clip.end))
                for clip in timeline.clips
                if clip.properties.get("role") == "supporting" and clip.end > intro_duration
            ]
            boundaries = {intro_duration, intro_duration + music_duration}
            for start, end in supporting_ranges:
                if end > start:
                    boundaries.add(start)
                    boundaries.add(end)
            ordered = sorted(boundaries)
            for segment_start, segment_end in zip(ordered, ordered[1:]):
                if segment_end <= segment_start:
                    continue
                ducked = any(
                    start < segment_end and end > segment_start
                    for start, end in supporting_ranges
                )
                add_clip(timeline, TimelineClip(
                    asset_id=music_asset.asset_id,
                    track_id=music_track.track_id,
                    start=segment_start,
                    duration=segment_end - segment_start,
                    source_in=max(0.0, segment_start - intro_duration),
                    kind="audio",
                    volume=(
                        preferences.music_supporting_volume
                        if ducked else preferences.music_volume
                    ),
                    label=f"Music — {music_asset.filename}",
                    properties={
                        "c_builder_generated": True,
                        "role": "music",
                        "ducked_for_supporting": ducked,
                    },
                ))

    timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
    timeline.validate()
    project["timeline"] = timeline.to_dict()

    project_assets = project.setdefault("assets", [])
    existing_ids = {
        row.get("asset_id") for row in project_assets if isinstance(row, dict)
    }
    for asset in asset_list:
        if asset.asset_id not in existing_ids:
            project_assets.append(asset.to_dict())
            existing_ids.add(asset.asset_id)

    metadata = project.setdefault("metadata", {})
    builder_state = metadata.setdefault("c_builder", {})
    builder_state["preferences"] = preferences.to_dict()
    builder_state["output_folder"] = preferences.output_folder.strip() or "exports"
    builder_state["selected_asset_ids"] = [asset.asset_id for asset in selected]
    builder_state["keyword_rules"] = keyword_rules or {}
    builder_state["supporting_placements"] = supporting_placements or []
    builder_state["narration_sections"] = section_rows
    builder_state["last_plan"] = plan_to_dict(plan)
    builder_state["plan_summary"] = {
        "visuals": sum(1 for item in plan if item.asset_id),
        "unfilled_slots": sum(1 for item in plan if not item.asset_id),
        "intro_duration": intro_duration,
        "supporting_clips": supporting_count,
        "supporting_duration": supporting_duration,
        "narration_sections": len(section_rows),
        "timeline_duration": timeline.duration,
        "renderer": "renderer-neutral",
        "random_seed": preferences.random_seed,
        "opening_video_percent": preferences.opening_video_percent,
        "ending_video_percent": preferences.ending_video_percent,
        "image_duration_range": [preferences.image_min_seconds, preferences.image_max_seconds],
        "video_duration_range": [preferences.video_min_seconds, preferences.video_max_seconds],
        "max_consecutive_video": preferences.max_consecutive_video,
        "max_consecutive_image": preferences.max_consecutive_image,
        "repeat_limit": preferences.repeat_limit,
        "music_supporting_volume": preferences.music_supporting_volume,
    }
    if persist:
        save_project(project_root, project)
    return plan_to_dict(plan), timeline
