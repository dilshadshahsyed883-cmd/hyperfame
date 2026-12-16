"""Canonical persistent project, render and GPU ZIP storage for HyperFame."""

from __future__ import annotations

import os
import re
from pathlib import Path

STORAGE_DIRECTORY_NAME = "Zip and Project Folder"


def safe_storage_name(value: str, fallback: str = "Untitled Project") -> str:
    """Return a Windows-safe single path component for a project or output file."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(value or "")).strip(" .")
    name = name[:120].rstrip(" .") or fallback
    if name.upper() in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        name = f"_{name}"
    return name


def storage_root() -> Path:
    """Create and return Desktop/HyperFame/Zip and Project Folder."""
    profile = Path(os.environ.get("USERPROFILE") or Path.home()).expanduser()
    root = profile / "Desktop" / "HyperFame" / STORAGE_DIRECTORY_NAME
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def unique_storage_path(name: str) -> Path:
    """Return an unused direct child path without overwriting existing user files."""
    candidate_name = Path(str(name)).name
    if not candidate_name or candidate_name in {".", ".."}:
        raise ValueError("A valid output filename or folder name is required.")
    root = storage_root()
    candidate = root / candidate_name
    if not candidate.exists():
        return candidate
    suffix = candidate.suffix
    stem = candidate.stem if suffix else candidate.name
    index = 2
    while True:
        candidate = root / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def new_project_directory(title: str) -> Path:
    """Return a unique project folder directly inside the shared storage root."""
    return unique_storage_path(safe_storage_name(title))
