"""Adapters to Agent 1's shared project, workspace and revision services."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from hyperfame.core.project import load_project, save_project


def service_value(services: Any, name: str) -> Any:
    if isinstance(services, dict):
        return services.get(name)
    return getattr(services, name, None)


def project_context(path: str | Path, services: Any = None) -> tuple[Path, dict[str, Any], str]:
    """Resolve an already-open project through Agent 1, with a local test fallback."""
    projects = service_value(services, "projects")
    if projects is not None and callable(getattr(projects, "get", None)):
        snapshot = projects.get(str(path))
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("project"), dict):
            raise RuntimeError("Agent 1 ProjectService.get returned an invalid project snapshot.")
        root = Path(snapshot["path"]).expanduser().resolve()
        revision = snapshot.get("revision") or revision_for(root, snapshot["project"], services)
        return root, snapshot["project"], str(revision)
    root, project = load_project(path)
    root = Path(root).resolve()
    return root, project, revision_for(root, project, services)


def revision_for(root: str | Path, project: dict[str, Any], services: Any = None) -> str:
    revisions = service_value(services, "revisions")
    if revisions is not None and callable(getattr(revisions, "read", None)):
        return str(revisions.read(str(root), project))
    encoded = json.dumps(project, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def resolve_path(path: str | Path, services: Any = None, *,
                 allow_missing: bool = False, parent: bool = False) -> Path:
    workspace = service_value(services, "workspace")
    if workspace is not None and callable(getattr(workspace, "resolve", None)):
        return Path(workspace.resolve(str(path), allow_missing=allow_missing, parent=parent))
    candidate = Path(path).expanduser()
    if allow_missing:
        if parent:
            return candidate.parent.resolve(strict=True) / candidate.name
        return candidate.resolve(strict=False)
    return candidate.resolve(strict=True)


def save_project_context(path: str | Path, root: str | Path,
                         project: dict[str, Any], services: Any = None) -> None:
    projects = service_value(services, "projects")
    if projects is not None and callable(getattr(projects, "save", None)):
        projects.save(str(path))
        return
    save_project(root, project)
