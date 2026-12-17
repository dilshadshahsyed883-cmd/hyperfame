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
    project_root, project, assets, cues, preferences, *, keyword_rules=None, plan=None,
    has_narration_sections=False,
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
    elif not has_narration_sections:
        warnings.append("No narration audio is selected; the plan will use transcript timing only.")
    if preferences.intro_mode == "automatic":
        intro = next(
            (a for a in asset_list if a.asset_id == preferences.intro_asset_id),
            None,
        ) if preferences.intro_asset_id else None
        if preferences.intro_asset_id and (intro is None or intro.media_type != "video"):
            errors.append("The selected intro must be an available video asset.")
        intro_narration = next(
            (a for a in asset_list if a.asset_id == preferences.intro_narration_asset_id),
            None,
        ) if preferences.intro_narration_asset_id else None
        if preferences.intro_narration_asset_id and (
            intro_narration is None or intro_narration.media_type != "audio"
        ):
            errors.append("The selected intro narration must be an available audio asset.")
        elif intro_narration and (intro_narration.duration is None or intro_narration.duration <= 0):
            errors.append("Intro narration duration is unavailable; install FFprobe or choose another file.")
        intro_music = next(
            (a for a in asset_list if a.asset_id == preferences.intro_music_asset_id),
            None,
        ) if preferences.intro_music_asset_id else None
        if preferences.intro_music_asset_id and (
            intro_music is None or intro_music.media_type != "audio"
        ):
            errors.append("The selected intro music must be an available audio asset.")
        elif intro_music and (intro_music.duration is None or intro_music.duration <= 0):
            errors.append("Intro music duration is unavailable; install FFprobe or choose another file.")
    if preferences.music_enabled:
        music = next((a for a in asset_list if a.asset_id == preferences.music_asset_id), None)
        if music is None or music.media_type != "audio":
            errors.append("Background music is enabled, but no valid music audio is selected.")
    if keyword_rules is not None:
        active_rule = False
        for rule in keyword_rules.values():
            if not isinstance(rule, dict) or not rule.get("enabled", True):
                continue
            try:
                active_rule = int(rule.get("weight", 0)) > 0
            except (TypeError, ValueError):
                active_rule = False
            if active_rule:
                break
        if not active_rule:
            errors.append("Enable at least one keyword group with a weight above zero.")
    output = Path(preferences.output_folder.strip() or "exports").expanduser()
    if not output.is_absolute():
        output = root / output
    if output.exists() and not output.is_dir():
        errors.append("The configured output path exists but is not a folder.")
    elif not output.exists() and not output.parent.is_dir():
        warnings.append("The output folder will need to be created by the render/export service.")
    if plan is not None:
        unfilled = sum(1 for item in plan if not item.get("asset_id"))
        if unfilled:
            warnings.append(
                f"{unfilled} visual slot(s) have no eligible media. Add assets or increase the repeat limit."
            )
    return {"ready": not errors, "errors": errors, "warnings": warnings}


def build_timeline(
    project_root: str | Path,
    project: dict,
    assets: Iterable[MediaAsset],
    cues: list[TranscriptCue],
    preferences: CBuilderPreferences,
    *,
    keyword_rules: dict | None = None,
    supporting_placements: list[dict] | None = None,
    narration_sections: list[dict] | None = None,
    persist: bool = True,
) -> tuple[list[dict], TimelineDocument]:
    """Replace only C Builder-generated clips; preserve unrelated timeline work."""
    preferences.validate()
    asset_list = list(assets)
    section_rows = narration_sections or []
    by_id = {asset.asset_id: asset for asset in asset_list}
    selected = [
        asset for asset in asset_list
        if asset.media_type in {"video", "image"} and asset.asset_id in project.get("metadata", {}).get("c_builder", {}).get("selected_asset_ids", [asset.asset_id for asset in asset_list])
    ]
    if not cues:
        raise ValueError("Import a transcript or provide narration audio before generating a timeline.")

    timeline = TimelineDocument.from_dict(project.get("timeline", {}))
    timeline.clips = [
        clip for clip in timeline.clips
        if not clip.properties.get("c_builder_generated")
    ]
    timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)

    visual_track = _track(timeline, "C Builder — Visuals", "video")
    narration_track = _track(timeline, "C Builder — Narration", "audio")
    caption_track = _track(timeline, "C Builder — Captions", "text")

    intro_enabled = preferences.intro_mode == "automatic"
    intro_asset = by_id.get(preferences.intro_asset_id) if intro_enabled else None
    intro_narration = by_id.get(preferences.intro_narration_asset_id) if intro_enabled else None
    intro_music = by_id.get(preferences.intro_music_asset_id) if intro_enabled else None
    if intro_asset and intro_asset.media_type != "video":
        raise ValueError("Intro media must be a video file.")
    if intro_narration and intro_narration.media_type != "audio":
        raise ValueError("Intro narration must be an audio file.")
    if intro_music and intro_music.media_type != "audio":
        raise ValueError("Intro music must be an audio file.")
    if intro_narration and (intro_narration.duration is None or intro_narration.duration <= 0):
        raise ValueError("Intro narration duration is unavailable; install FFprobe or choose another file.")
    if intro_music and (intro_music.duration is None or intro_music.duration <= 0):
        raise ValueError("Intro music duration is unavailable; install FFprobe or choose another file.")

    intro_video_duration = 0.0
    if intro_asset:
        natural_duration = intro_asset.duration or preferences.intro_duration or preferences.intro_min_seconds
        requested_duration = preferences.intro_duration or natural_duration
        requested_duration = max(
            preferences.intro_min_seconds,
            min(preferences.intro_max_seconds, requested_duration),
        )
        intro_video_duration = min(
            requested_duration,
            intro_asset.duration if intro_asset.duration and intro_asset.duration > 0 else requested_duration,
        )
    if intro_narration and intro_video_duration and intro_narration.duration > intro_video_duration + 0.001:
        raise ValueError("Intro narration must fit within the selected intro video duration.")
    intro_duration = max(
        intro_video_duration,
        intro_narration.duration if intro_narration else 0.0,
        intro_music.duration if intro_music else 0.0,
    )
    if intro_asset and intro_video_duration > 0:
        add_clip(timeline, TimelineClip(
            asset_id=intro_asset.asset_id, track_id=visual_track.track_id,
            start=0.0, duration=intro_video_duration, kind="video",
            label=f"Intro — {intro_asset.filename}",
            properties={
                "c_builder_generated": True, "role": "intro",
                "fit_mode": preferences.fit_mode, "transition": "cut",
            },
        ))

    candidates = [
        asset for asset in (selected or [
            item for item in asset_list if item.media_type in {"video", "image"}
        ])
        if not (
            preferences.intro_mode == "automatic"
            and asset.asset_id == preferences.intro_asset_id
        )
    ]
    if not candidates:
        raise ValueError("Scan and select at least one image or video asset.")

    video_percent = preferences.video_percent
    image_percent = preferences.image_percent
    if not any(asset.media_type == "video" for asset in candidates):
        video_percent, image_percent = 0.0, 100.0
    elif not any(asset.media_type == "image" for asset in candidates):
        video_percent, image_percent = 100.0, 0.0

    active_groups = [
        rule for rule in (keyword_rules or {}).values()
        if isinstance(rule, dict) and rule.get("enabled", True) and int(rule.get("weight", 50)) > 0
    ]
    if keyword_rules is not None and not active_groups:
        raise ValueError("Enable at least one keyword group with a weight above zero.")
    narration_asset = by_id.get(preferences.narration_asset_id) if preferences.narration_asset_id else None
    narration_duration = max(
        max((cue.end for cue in cues), default=0.0),
        max((
            float(section.get("offset_seconds", 0.0))
            + float(section.get("duration_seconds", 0.0))
            for section in section_rows
        ), default=0.0),
        narration_asset.duration if narration_asset and narration_asset.duration else 0.0,
    )
    plan = _weighted_visual_plan(
        cues, candidates,
        video_percent=video_percent,
        image_percent=image_percent,
        keyword_rules=keyword_rules,
        section_context=section_rows,
        total_duration=narration_duration,
        preferences=preferences,
    )
    for item in plan:
        asset = by_id.get(item.asset_id or "")
        if asset is None:
            continue
        duration = item.duration
        if asset.media_type == "video" and asset.duration and asset.duration + 0.001 < duration:
            continue
        if duration <= 0:
            continue
        add_clip(timeline, TimelineClip(
            asset_id=asset.asset_id, track_id=visual_track.track_id,
            start=item.start + intro_duration, duration=duration,
            kind=asset.media_type, label=asset.filename,
            properties={
                "c_builder_generated": True, "role": "visual",
                "keywords": item.keywords, "match_score": item.match_score,
                "fit_mode": preferences.fit_mode,
                "background_color": preferences.background_color,
                "opacity": preferences.opacity,
                "transition": preferences.transition,
            },
        ))

    if intro_narration and intro_duration > 0:
        intro_track = _track(timeline, "C Builder — Intro Narration", "audio")
        add_clip(timeline, TimelineClip(
            asset_id=intro_narration.asset_id,
            track_id=intro_track.track_id,
            start=0.0,
            duration=min(intro_narration.duration or intro_duration, intro_duration),
            kind="audio",
            label=f"Intro narration — {intro_narration.filename}",
            properties={"c_builder_generated": True, "role": "intro_narration"},
        ))
    if intro_music and intro_duration > 0:
        intro_music_track = _track(timeline, "C Builder — Intro Music", "audio")
        add_clip(timeline, TimelineClip(
            asset_id=intro_music.asset_id,
            track_id=intro_music_track.track_id,
            start=0.0,
            duration=min(intro_music.duration or intro_duration, intro_duration),
            kind="audio",
            volume=preferences.intro_music_volume,
            label=f"Intro music — {intro_music.filename}",
            properties={"c_builder_generated": True, "role": "intro_music"},
        ))

    if section_rows:
        cursor = 0.0
        for index, section in enumerate(section_rows, 1):
            if not isinstance(section, dict):
                raise ValueError(f"Narration section {index} is invalid.")
            asset_id = str(section.get("asset_id", ""))
            asset = by_id.get(asset_id)
            if asset is None or asset.media_type != "audio":
                raise ValueError(f"Narration section {index} is missing from the scanned audio library.")
            try:
                offset = float(section.get("offset_seconds", 0.0))
                duration = float(section.get("duration_seconds", 0.0))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Narration section {index} has invalid timing.") from exc
            if (
                not isfinite(offset) or not isfinite(duration) or duration <= 0
                or abs(offset - cursor) > 0.001
                or (asset.duration is not None and duration > asset.duration + 0.001)
            ):
                raise ValueError(f"Narration section {index} has a gap, overlap or invalid source range.")
            add_clip(timeline, TimelineClip(
                asset_id=asset.asset_id,
                track_id=narration_track.track_id,
                start=intro_duration + offset,
                duration=duration,
                kind="audio",
                label=f"Narration — {section.get('filename', asset.filename)}",
                properties={
                    "c_builder_generated": True,
                    "role": "narration",
                    "section_id": section.get("section_id", ""),
                },
            ))
            cursor = offset + duration
        narration_duration = cursor
    elif narration_asset and narration_asset.media_type == "audio":
        narration_duration = max(
            narration_asset.duration or 0.0,
            max((cue.end for cue in cues), default=0.0),
        )
        if narration_duration > 0:
            add_clip(timeline, TimelineClip(
                asset_id=narration_asset.asset_id, track_id=narration_track.track_id,
                start=intro_duration, duration=narration_duration, kind="audio",
                label=f"Narration — {narration_asset.filename}",
                properties={"c_builder_generated": True, "role": "narration"},
            ))

    caption_style = {
        "font": preferences.caption_font,
        "size": preferences.caption_size,
        "fontWeight": preferences.caption_weight,
        "italic": preferences.caption_italic,
        "color": preferences.caption_color,
        "outline": preferences.caption_outline,
        "strokeWidth": preferences.caption_stroke_width,
        "shadow": preferences.caption_shadow,
        "background": preferences.caption_background,
        "backgroundOpacity": preferences.caption_background_opacity,
        "backgroundPaddingX": preferences.caption_background_padding_x,
        "backgroundPaddingY": preferences.caption_background_padding_y,
        "backgroundRadius": preferences.caption_background_radius,
        "tracking": preferences.caption_tracking,
        "lineHeight": preferences.caption_line_height,
        "opacity": preferences.caption_opacity,
        "align": preferences.caption_align,
        "maxWidth": preferences.caption_max_width,
        "position": preferences.caption_position,
    }

    def caption_animation_keys(animation: str) -> list[dict]:
        """Use the same renderer-neutral keyframe contract on Desktop and GPU."""
        ease = "ease-out"
        if animation == "fade-in":
            return [
                {"property": "opacity", "at": 0.0, "value": 0.0, "interpolation": ease},
                {"property": "opacity", "at": 0.2, "value": 1.0, "interpolation": ease},
            ]
        if animation == "fade-out":
            return [
                {"property": "opacity", "at": 0.8, "value": 1.0, "interpolation": ease},
                {"property": "opacity", "at": 1.0, "value": 0.0, "interpolation": ease},
            ]
        if animation == "fade-in-out":
            return [
                {"property": "opacity", "at": 0.0, "value": 0.0, "interpolation": ease},
                {"property": "opacity", "at": 0.2, "value": 1.0, "interpolation": ease},
                {"property": "opacity", "at": 0.8, "value": 1.0, "interpolation": ease},
                {"property": "opacity", "at": 1.0, "value": 0.0, "interpolation": ease},
            ]
        if animation == "pop-in":
            return [
                {"property": "scale", "at": 0.0, "value": 0.75, "interpolation": ease},
                {"property": "scale", "at": 0.25, "value": 1.0, "interpolation": ease},
            ]
        if animation == "slide-up":
            return [
                {"property": "positionY", "at": 0.0, "value": 0.45, "interpolation": ease},
                {"property": "positionY", "at": 0.25, "value": 0.35, "interpolation": ease},
            ]
        return []
    if preferences.captions_enabled:
        for cue in cues:
            if not cue.text.strip():
                continue
            add_clip(timeline, TimelineClip(
                asset_id=f"caption:{cue.index}", track_id=caption_track.track_id,
                start=cue.start + intro_duration, duration=cue.duration, kind="text",
                label=cue.text[:80],
                properties={
                    "c_builder_generated": True, "role": "caption",
                    "text": cue.text, "style": caption_style,
                    "keyframes": caption_animation_keys(preferences.caption_animation),
                },
            ))

    supporting_duration, supporting_count = apply_supporting_insertions(
        timeline,
        asset_list,
        supporting_placements or [],
        intro_duration=intro_duration,
        visual_track_id=visual_track.track_id,
        narration_duration=narration_duration,
    )

    if preferences.music_enabled:
        music_asset = by_id.get(preferences.music_asset_id)
        if music_asset is None or music_asset.media_type != "audio":
            raise ValueError("Choose a valid audio file for background music, or disable music.")
        music_track = _track(timeline, "C Builder — Music", "audio")
        music_end = max((clip.end for clip in timeline.clips), default=0.0)
        music_start = intro_duration
        if music_end > music_start:
            supporting_ranges = [
                (max(music_start, clip.start), clip.end)
                for clip in timeline.clips
                if clip.properties.get("role") == "supporting" and clip.end > music_start
            ]
            boundaries = {music_start, music_end}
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
                    source_in=max(0.0, segment_start - music_start),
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
