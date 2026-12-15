"""Narration-clock assembly for C Builder supporting-media inserts."""

from __future__ import annotations

from copy import deepcopy
from math import isfinite
from uuid import uuid4

from hyperfame.core.media_library import MediaAsset
from hyperfame.core.timeline import TimelineClip, TimelineDocument


def apply_supporting_insertions(
    timeline: TimelineDocument,
    assets: list[MediaAsset],
    placements: list[dict],
    *,
    intro_duration: float,
    visual_track_id: str,
    narration_duration: float,
) -> tuple[float, int]:
    """Insert supporting shots at narration-clock anchors and pause body tracks.

    Main visuals, narration and captions are split at each anchor. Their source
    timing is preserved while later segments move forward. Background music is
    added by the caller after this assembly so it can continue across inserts.
    """
    if not placements:
        return 0.0, 0
    if not isfinite(intro_duration) or intro_duration < 0:
        raise ValueError("Intro duration must be a finite non-negative number.")
    if not isfinite(narration_duration) or narration_duration <= 0:
        raise ValueError("Narration duration must be a finite positive number.")

    if len(placements) > 500:
        raise ValueError("At most 500 supporting clips can be inserted in one timeline generation.")
    by_id = {asset.asset_id: asset for asset in assets}
    normalized = []
    for order, row in enumerate(placements):
        if not isinstance(row, dict):
            raise ValueError(f"Supporting placement {order + 1} is invalid.")
        asset_id = str(row.get("asset_id", ""))
        asset = by_id.get(asset_id)
        if asset is None:
            raise ValueError(f"Supporting media is no longer in the scanned library: {asset_id}")
        if asset.media_type not in {"video", "image"}:
            raise ValueError(f"Supporting media must be a video or image: {asset.filename}")
        anchor = float(row.get("anchor_seconds", 0.0))
        source_start = float(row.get("source_start", 0.0))
        source_end = float(row.get("source_end", 0.0))
        if not all(isfinite(value) for value in (anchor, source_start, source_end)):
            raise ValueError(f"Supporting timing is invalid: {asset.filename}")
        if anchor < 0 or anchor > narration_duration + 0.001:
            raise ValueError(f"Supporting anchor is outside narration: {asset.filename}")
        if source_start < 0 or source_end <= source_start or source_end > 86_400:
            raise ValueError(f"Supporting source range is invalid or exceeds 24 hours: {asset.filename}")
        if asset.media_type == "image":
            if source_start != 0:
                raise ValueError(f"Still image source in-point must be zero: {asset.filename}")
        else:
            if asset.duration is None or asset.duration <= 0:
                raise ValueError(f"Video duration is unavailable; install FFprobe or choose another file: {asset.filename}")
            if source_end > asset.duration + 0.001:
                raise ValueError(f"Supporting source range exceeds video duration: {asset.filename}")
        placement_order = row.get("order", order)
        if isinstance(placement_order, bool) or not isinstance(placement_order, int):
            placement_order = order
        normalized.append({
            "asset": asset,
            "anchor": min(anchor, narration_duration),
            "source_start": source_start,
            "source_end": source_end,
            "duration": source_end - source_start,
            "order": placement_order,
        })

    normalized.sort(key=lambda item: (item["anchor"], item["order"]))
    grouped: dict[float, list[dict]] = {}
    for item in normalized:
        grouped.setdefault(item["anchor"], []).append(item)
    anchors = sorted(grouped)
    total_insert_duration = sum(item["duration"] for item in normalized)

    transformed: list[TimelineClip] = []
    for original in timeline.clips:
        if not original.properties.get("c_builder_generated"):
            transformed.append(original)
            continue
        role = original.properties.get("role")
        if role in {"intro", "intro_narration", "intro_music", "music", "supporting"}:
            transformed.append(original)
            continue
        if original.start + 0.001 < intro_duration:
            transformed.append(original)
            continue

        body_start = max(0.0, original.start - intro_duration)
        body_end = body_start + original.duration
        boundaries = [anchor for anchor in anchors if body_start < anchor < body_end]
        edges = [body_start, *boundaries, body_end]
        for segment_index, (segment_start, segment_end) in enumerate(zip(edges, edges[1:])):
            if segment_end <= segment_start:
                continue
            shift = sum(
                item["duration"]
                for anchor, rows in grouped.items()
                if anchor <= segment_start
                for item in rows
            )
            segment = deepcopy(original)
            if segment_index:
                segment.clip_id = str(uuid4())
            segment.start = intro_duration + segment_start + shift
            segment.duration = segment_end - segment_start
            if segment.kind in {"video", "audio"}:
                segment.source_in = original.source_in + (
                    segment_start - body_start
                ) * original.playback_rate
            transformed.append(segment)

    timeline.clips = transformed
    elapsed_before = 0.0
    for anchor in anchors:
        rows = grouped[anchor]
        cursor = intro_duration + anchor + elapsed_before
        for row in rows:
            asset = row["asset"]
            clip = TimelineClip(
                asset_id=asset.asset_id,
                track_id=visual_track_id,
                start=cursor,
                duration=row["duration"],
                kind=asset.media_type,
                source_in=row["source_start"],
                volume=0.0,
                label=f"Supporting — {asset.filename}",
                properties={
                    "c_builder_generated": True,
                    "role": "supporting",
                    "anchor_seconds": anchor,
                    "source_filename": asset.filename,
                },
            )
            timeline.clips.append(clip)
            cursor += row["duration"]
        elapsed_before += sum(row["duration"] for row in rows)

    timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
    timeline.validate()
    return total_insert_duration, len(normalized)
