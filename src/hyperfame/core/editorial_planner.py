"""Deterministic narration-to-media planning primitives for C Builder migration.

This module provides a transparent local baseline. It is not an AI model and
does not claim to replace an AI editorial provider.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import re
from typing import Iterable, Sequence

from hyperfame.core.media_library import MediaAsset
from hyperfame.core.transcript import TranscriptCue


TOKEN = re.compile(r"[a-zA-Z][a-zA-Z0-9'-]{1,}")
STOP_WORDS = {
    "about", "after", "again", "against", "also", "among", "because", "been",
    "before", "being", "between", "both", "could", "does", "doing", "during",
    "each", "from", "have", "having", "here", "into", "just", "more", "most",
    "much", "over", "same", "some", "such", "than", "that", "them", "then",
    "there", "these", "they", "this", "those", "through", "under", "very",
    "what", "when", "where", "which", "while", "with", "would", "your",
}


class EditorialPlanError(ValueError):
    """Raised when editorial planning parameters are invalid."""


@dataclass(frozen=True)
class VisualPlanItem:
    cue_index: int
    start: float
    duration: float
    narration: str
    keywords: list[str]
    asset_id: str | None
    asset_path: str | None
    media_type: str | None
    match_score: float


def extract_keywords(text: str, *, limit: int = 8) -> list[str]:
    """Return frequent non-stopword tokens, preserving first-seen tie order."""
    if limit < 1:
        return []
    tokens = [token.lower() for token in TOKEN.findall(text)]
    counts = Counter(token for token in tokens if token not in STOP_WORDS)
    first_seen = {token: tokens.index(token) for token in counts}
    ranked = sorted(counts, key=lambda token: (-counts[token], first_seen[token], token))
    return ranked[:limit]


def _asset_terms(asset: MediaAsset) -> set[str]:
    source = f"{asset.filename} {asset.relative_path}".replace("_", " ").replace("-", " ")
    return {token.lower() for token in TOKEN.findall(source) if token.lower() not in STOP_WORDS}


def score_asset(keywords: Sequence[str], asset: MediaAsset) -> float:
    """Score a candidate using transparent filename/path token overlap."""
    query = set(keywords)
    if not query:
        return 0.0
    terms = _asset_terms(asset)
    if not terms:
        return 0.0
    overlap = query & terms
    return len(overlap) / len(query)


def allocate_media_mix(
    total_slots: int, *, video_percent: float = 70.0, image_percent: float = 30.0
) -> dict[str, int]:
    """Allocate integer media slots using largest-remainder rounding."""
    if total_slots < 0:
        raise EditorialPlanError("Total media slots cannot be negative.")
    if video_percent < 0 or image_percent < 0:
        raise EditorialPlanError("Media percentages cannot be negative.")
    if abs((video_percent + image_percent) - 100.0) > 0.001:
        raise EditorialPlanError("Video and image percentages must total 100.")
    exact_video = total_slots * video_percent / 100.0
    exact_image = total_slots * image_percent / 100.0
    video_count = int(exact_video)
    image_count = int(exact_image)
    remaining = total_slots - video_count - image_count
    if remaining:
        if (exact_video - video_count) >= (exact_image - image_count):
            video_count += remaining
        else:
            image_count += remaining
    return {"video": video_count, "image": image_count}


def build_visual_plan(
    cues: Iterable[TranscriptCue],
    assets: Sequence[MediaAsset],
    *,
    video_percent: float = 70.0,
    image_percent: float = 30.0,
    max_assets_per_cue: int = 1,
    minimum_match_score: float = 0.0,
) -> list[VisualPlanItem]:
    """Create a reproducible visual shortlist from transcript cues and media.

    Candidate assets are not copied or moved. A given asset is assigned at most
    once in this plan. Empty slots are retained with null asset fields so that
    missing visual coverage is explicit rather than silently fabricated.
    """
    if max_assets_per_cue < 1:
        raise EditorialPlanError("Each cue must allow at least one visual slot.")
    if not 0.0 <= minimum_match_score <= 1.0:
        raise EditorialPlanError("Minimum match score must be between 0 and 1.")

    cue_list = list(cues)
    slot_count = len(cue_list) * max_assets_per_cue
    mix = allocate_media_mix(
        slot_count, video_percent=video_percent, image_percent=image_percent
    )
    preferred_types = (
        ["video"] * mix["video"] + ["image"] * mix["image"]
    )
    # Interleave the type budget so one media type is not clustered at the end.
    if slot_count:
        preferred_types.sort(
            key=lambda kind: (
                0 if kind == "video" else 1,
                preferred_types.index(kind),
            )
        )
        if mix["video"] and mix["image"]:
            interleaved: list[str] = []
            remaining = dict(mix)
            while len(interleaved) < slot_count:
                for kind in ("video", "image"):
                    if remaining[kind] > 0:
                        interleaved.append(kind)
                        remaining[kind] -= 1
            preferred_types = interleaved

    available = list(assets)
    plan: list[VisualPlanItem] = []
    slot_index = 0
    for cue in cue_list:
        keywords = extract_keywords(cue.text)
        for _ in range(max_assets_per_cue):
            preferred = preferred_types[slot_index] if slot_index < len(preferred_types) else "video"
            slot_index += 1
            ranked = sorted(
                (
                    (score_asset(keywords, asset), asset)
                    for asset in available
                    if asset.media_type == preferred
                ),
                key=lambda pair: (-pair[0], pair[1].relative_path.casefold()),
            )
            if not ranked:
                fallback = "image" if preferred == "video" else "video"
                ranked = sorted(
                    (
                        (score_asset(keywords, asset), asset)
                        for asset in available
                        if asset.media_type == fallback
                    ),
                    key=lambda pair: (-pair[0], pair[1].relative_path.casefold()),
                )
            chosen_score, chosen = ranked[0] if ranked else (0.0, None)
            if chosen is not None and chosen_score < minimum_match_score:
                chosen = None
                chosen_score = 0.0
            if chosen is not None:
                available.remove(chosen)
            plan.append(
                VisualPlanItem(
                    cue_index=cue.index,
                    start=cue.start,
                    duration=cue.duration,
                    narration=cue.text,
                    keywords=keywords,
                    asset_id=chosen.asset_id if chosen else None,
                    asset_path=chosen.path if chosen else None,
                    media_type=chosen.media_type if chosen else None,
                    match_score=chosen_score,
                )
            )
    return plan


def plan_to_dict(items: Sequence[VisualPlanItem]) -> list[dict]:
    return [asdict(item) for item in items]
