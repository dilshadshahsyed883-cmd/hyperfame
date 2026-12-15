"""C Builder planning engine built on HyperFame's native project/timeline models."""

from __future__ import annotations

from math import isfinite
from pathlib import Path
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



def _weighted_visual_plan(cues, assets, *, video_percent, image_percent, keyword_rules, section_context=None):
    """Narration planner with explicit per-keyword enable/weight controls."""
    slot_count = len(cues)
    mix = allocate_media_mix(
        slot_count, video_percent=video_percent, image_percent=image_percent
    )
    preferred_types = []
    remaining = dict(mix)
    while len(preferred_types) < slot_count:
        for kind in ("video", "image"):
            if remaining[kind] > 0:
                preferred_types.append(kind)
                remaining[kind] -= 1

    available = list(assets)
    plan = []
    for cue_index, cue in enumerate(cues):
        context_text = cue.text
        if not context_text and section_context:
            context_text = " ".join(
                str(section.get("text", "")).strip()
                for section in section_context
                if section.get("text")
                and cue.start < section["offset_seconds"] + section["duration_seconds"]
                and cue.end > section["offset_seconds"]
            )
        keywords = extract_keywords(context_text)
        preferred = preferred_types[cue_index]
        ranked = []
        for asset in available:
            if asset.media_type != preferred:
                continue
            group = keyword_for_asset(asset)
            rule = keyword_rules.get(f"{asset.media_type}:{group}", {"enabled": True, "weight": 50})
            if not rule.get("enabled", True):
                continue
            weight = int(rule.get("weight", 50))
            if weight <= 0:
                continue
            raw_score = score_asset(keywords, asset)
            ranked.append(((raw_score + 0.001) * weight / 100.0, raw_score, asset))
        if not ranked:
            fallback = "image" if preferred == "video" else "video"
            for asset in available:
                if asset.media_type != fallback:
                    continue
                group = keyword_for_asset(asset)
                rule = keyword_rules.get(f"{asset.media_type}:{group}", {"enabled": True, "weight": 50})
                if not rule.get("enabled", True):
                    continue
                weight = int(rule.get("weight", 50))
                if weight <= 0:
                    continue
                raw_score = score_asset(keywords, asset)
                ranked.append(((raw_score + 0.001) * weight / 100.0, raw_score, asset))
        ranked.sort(key=lambda row: (-row[0], -row[1], row[2].relative_path.casefold()))
        if ranked:
            _weighted_score, _raw_score, chosen = ranked[0]
            available.remove(chosen)
            plan.append(VisualPlanItem(
                cue_index=cue.index,
                start=cue.start,
                duration=cue.duration,
                narration=context_text,
                keywords=keywords,
                asset_id=chosen.asset_id,
                asset_path=chosen.path,
                media_type=chosen.media_type,
                match_score=_raw_score,
            ))
        else:
            plan.append(VisualPlanItem(
                cue_index=cue.index,
                start=cue.start,
                duration=cue.duration,
                narration=context_text,
                keywords=keywords,
                asset_id=None,
                asset_path=None,
                media_type=None,
                match_score=0.0,
            ))
    return plan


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

    intro_asset = by_id.get(preferences.intro_asset_id) if preferences.intro_asset_id else None
    intro_narration = by_id.get(preferences.intro_narration_asset_id) if preferences.intro_narration_asset_id else None
    intro_music = by_id.get(preferences.intro_music_asset_id) if preferences.intro_music_asset_id else None
    if intro_narration and intro_narration.media_type != "audio":
        raise ValueError("Intro narration must be an audio file.")
    if intro_music and intro_music.media_type != "audio":
        raise ValueError("Intro music must be an audio file.")
    if intro_narration and (intro_narration.duration is None or intro_narration.duration <= 0):
        raise ValueError("Intro narration duration is unavailable; install FFprobe or choose another file.")
    if intro_music and (intro_music.duration is None or intro_music.duration <= 0):
        raise ValueError("Intro music duration is unavailable; install FFprobe or choose another file.")
    requested_intro_video_duration = preferences.intro_duration
    if intro_asset and requested_intro_video_duration <= 0:
        requested_intro_video_duration = intro_asset.duration or 0.0
    intro_duration = max(
        requested_intro_video_duration if intro_asset else 0.0,
        intro_narration.duration if intro_narration else 0.0,
    )
    if intro_duration <= 0 and intro_music:
        intro_duration = intro_music.duration or 0.0
    if intro_asset and intro_asset.media_type == "video" and intro_duration > 0:
        intro_video_duration = min(
            intro_duration,
            intro_asset.duration if intro_asset.duration and intro_asset.duration > 0 else intro_duration,
        )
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
        if asset.asset_id != preferences.intro_asset_id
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
    plan = _weighted_visual_plan(
        cues, candidates,
        video_percent=video_percent,
        image_percent=image_percent,
        keyword_rules=keyword_rules or {},
        section_context=section_rows,
    )
    for item in plan:
        asset = by_id.get(item.asset_id or "")
        if asset is None:
            continue
        duration = item.duration
        if asset.media_type == "video" and asset.duration and asset.duration > 0:
            duration = min(duration, asset.duration)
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

    narration_asset = by_id.get(preferences.narration_asset_id) if preferences.narration_asset_id else None
    narration_duration = max((cue.end for cue in cues), default=0.0)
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
        narration_duration = narration_asset.duration or narration_duration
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
        "color": preferences.caption_color,
        "outline": preferences.caption_outline,
        "position": preferences.caption_position,
    }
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
        music_duration = max((clip.end for clip in timeline.clips), default=0.0) - intro_duration
        if music_duration > 0:
            add_clip(timeline, TimelineClip(
                asset_id=music_asset.asset_id, track_id=music_track.track_id,
                start=intro_duration, duration=music_duration, kind="audio",
                volume=preferences.music_volume,
                label=f"Music — {music_asset.filename}",
                properties={"c_builder_generated": True, "role": "music"},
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
    }
    save_project(project_root, project)
    return plan_to_dict(plan), timeline
