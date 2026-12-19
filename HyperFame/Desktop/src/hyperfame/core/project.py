"""Versioned, portable HyperFame project files and project-folder helpers."""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .cache import project_cache_dir


PROJECT_FILENAME = "hyperfame.project.json"
PROJECT_SCHEMA_VERSION = 1


class ProjectError(ValueError):
    """Raised when a HyperFame project is invalid or cannot be opened."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_title(value: str) -> str:
    title = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", value).strip(" .")
    return title or "Untitled Project"


def create_project(
    folder: str | Path,
    title: str,
    *,
    width: int = 1920,
    height: int = 1080,
    fps: float = 30.0,
) -> dict[str, Any]:
    """Create a project folder and its initial portable metadata document."""
    root = Path(folder).expanduser().resolve()
    if width < 1 or height < 1 or fps <= 0:
        raise ProjectError("Project dimensions and frame rate must be positive.")
    root.mkdir(parents=True, exist_ok=True)
    project_path = root / PROJECT_FILENAME
    if project_path.exists():
        raise ProjectError(f"A HyperFame project already exists in {root}")
    now = _utc_now()
    document: dict[str, Any] = {
        "schema_version": PROJECT_SCHEMA_VERSION,
        "project_id": str(uuid.uuid4()),
        "title": _safe_title(title),
        "created_at": now,
        "modified_at": now,
        "settings": {
            "width": int(width),
            "height": int(height),
            "fps": float(fps),
            "aspect_ratio": f"{width}:{height}",
        },
        "assets": [],
        "timeline": {
            "duration": 0.0,
            "tracks": [],
            "clips": [],
        },
        "metadata": {},
    }
    project_cache_dir(root, "previews")
    save_project(root, document)
    for name in ("media", "audio", "exports", "thumbnails"):
        (root / name).mkdir(exist_ok=True)
    return document


def load_project(folder_or_file: str | Path) -> tuple[Path, dict[str, Any]]:
    """Load and validate a project file from a folder or explicit JSON path."""
    path = Path(folder_or_file).expanduser().resolve()
    project_file = path if path.is_file() else path / PROJECT_FILENAME
    if not project_file.is_file():
        raise ProjectError(f"Project file not found: {project_file}")
    try:
        document = json.loads(project_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectError(f"Unable to read project file: {exc}") from exc
    if not isinstance(document, dict):
        raise ProjectError("Project document must be a JSON object.")
    if document.get("schema_version") != PROJECT_SCHEMA_VERSION:
        raise ProjectError(
            f"Unsupported project schema version: {document.get('schema_version')!r}"
        )
    if not isinstance(document.get("project_id"), str) or not document["project_id"]:
        raise ProjectError("Project is missing its project_id.")
    if not isinstance(document.get("settings"), dict):
        raise ProjectError("Project settings must be an object.")
    if not isinstance(document.get("assets"), list):
        raise ProjectError("Project assets must be a list.")
    if not isinstance(document.get("timeline"), dict):
        raise ProjectError("Project timeline must be an object.")
    return project_file.parent, document


def save_project(folder: str | Path, document: dict[str, Any]) -> Path:
    """Atomically persist project metadata without changing source media."""
    root = Path(folder).expanduser().resolve()
    if document.get("schema_version") != PROJECT_SCHEMA_VERSION:
        raise ProjectError("Cannot save an unsupported project schema.")
    if not isinstance(document.get("project_id"), str):
        raise ProjectError("Project document has no valid project_id.")
    root.mkdir(parents=True, exist_ok=True)
    document["modified_at"] = _utc_now()
    target = root / PROJECT_FILENAME
    temporary = target.with_suffix(target.suffix + ".tmp")
    payload = json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    try:
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, target)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise ProjectError(f"Unable to save project: {exc}") from exc
    return target


def resolve_project_asset(project_root: str | Path, relative_path: str) -> Path:
    """Resolve an asset path and reject paths escaping the project directory."""
    root = Path(project_root).expanduser().resolve()
    candidate = (root / relative_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ProjectError("Project asset path escapes the project directory.") from exc
    return candidate
