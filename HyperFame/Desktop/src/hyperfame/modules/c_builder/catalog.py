"""Non-destructive media catalog and filename keyword grouping."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from hyperfame.core.media_library import MediaAsset, scan_media_folder


def keyword_for_asset(asset: MediaAsset) -> str:
    """Group numbered exports such as city_01.mp4 under the city keyword."""
    stem = Path(asset.filename).stem
    trimmed = re.sub(r"[\s_-]*\d+$", "", stem).strip(" _-")
    return trimmed or stem or "Uncategorised"


def scan_library(folder: str | Path) -> list[MediaAsset]:
    """Scan a library without moving, renaming or modifying source files."""
    assets = scan_media_folder(folder, probe_metadata=True)
    return sorted(assets, key=lambda item: (item.media_type, item.filename.casefold()))


def group_assets(assets: Iterable[MediaAsset]) -> dict[str, list[MediaAsset]]:
    groups: dict[str, list[MediaAsset]] = defaultdict(list)
    for asset in assets:
        groups[keyword_for_asset(asset)].append(asset)
    return dict(sorted(groups.items(), key=lambda pair: pair[0].casefold()))


def merge_catalogs(*catalogs: Iterable[MediaAsset]) -> list[MediaAsset]:
    """Merge overlapping folder scans by canonical file path, preserving first occurrence."""
    found: dict[str, MediaAsset] = {}
    for catalog in catalogs:
        for asset in catalog:
            identity = str(Path(asset.path).expanduser().resolve()).casefold()
            found.setdefault(identity, asset)
    return sorted(found.values(), key=lambda item: (item.media_type, item.filename.casefold()))
