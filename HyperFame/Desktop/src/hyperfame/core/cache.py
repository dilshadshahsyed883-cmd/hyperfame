"""Project-scoped working storage and conservative preview-cache maintenance.

Never recategorize existing media or remove legacy, downloaded or authored files.
Only the generated PNGs in the private previews namespace are evictable.
"""
from __future__ import annotations

import os
import re
import stat
import tempfile
import time
from pathlib import Path

PREVIEW_MAX_AGE = 30 * 24 * 60 * 60
PREVIEW_MAX_BYTES = 256 * 1024 * 1024
_NAMESPACES = {"previews", "browser", "render-native", "render-legacy", "hyperframes",
               "gpu-bundle", "narration", "image-finish", "voice", "nfl"}
_PREVIEW_NAME = re.compile(r"[0-9a-f]{24}\.png")


def _ordinary(path: Path, *, directory: bool = False):
    """lstat rejects symlinks and Windows junctions/reparse points."""
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError(f"Unsafe cache path: {path}")
    if directory and not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"Cache directory expected: {path}")
    return info


def _child(parent: Path, name: str, *, create: bool) -> Path:
    path = parent / name
    try:
        _ordinary(path, directory=True)
    except FileNotFoundError:
        if create:
            path.mkdir(exist_ok=True)
            _ordinary(path, directory=True)
    return path


def project_cache_root(project: str | Path, *, create: bool = True) -> Path:
    root = Path(project).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(root)
    return _child(root, "cache", create=create)


def project_cache_dir(project: str | Path, namespace: str, *, create: bool = True) -> Path:
    if namespace not in _NAMESPACES:
        raise ValueError("Unknown cache namespace.")
    root = project_cache_root(project, create=create)
    managed = _child(root, ".hyperfame-managed", create=create)
    return _child(managed, namespace, create=create)


def app_cache_dir(namespace: str) -> Path:
    if namespace not in _NAMESPACES:
        raise ValueError("Unknown cache namespace.")
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    base = base.expanduser()
    base.mkdir(parents=True, exist_ok=True)
    app = _child(base.resolve(strict=True), "HyperFame", create=True)
    cache = _child(app, "cache", create=True)
    return _child(cache, namespace, create=True)


def temporary_project_dir(project: str | Path, namespace: str):
    """One isolated scratch directory; cleanup on success, failure and cancellation."""
    return tempfile.TemporaryDirectory(prefix="job-", dir=project_cache_dir(project, namespace))


def _preview_entries(project):
    folder = project_cache_dir(project, "previews", create=False)
    if not folder.is_dir():
        return []
    entries = []
    for path in folder.iterdir():
        if not _PREVIEW_NAME.fullmatch(path.name):
            continue
        try:
            info = _ordinary(path)
            if stat.S_ISREG(info.st_mode):
                entries.append((path, info.st_size, info.st_mtime_ns))
        except (OSError, ValueError):
            continue
    return entries


def cache_usage(project: str | Path) -> dict:
    """Measure project cache without following links; report clearable bytes separately."""
    root = project_cache_root(project, create=False)
    total = 0
    if root.is_dir():
        for current, dirs, files in os.walk(root, followlinks=False):
            current = Path(current)
            safe = []
            for name in dirs:
                try:
                    _ordinary(current / name, directory=True)
                    safe.append(name)
                except (OSError, ValueError):
                    continue
            dirs[:] = safe
            for name in files:
                try:
                    info = _ordinary(current / name)
                    if stat.S_ISREG(info.st_mode):
                        total += info.st_size
                except (OSError, ValueError):
                    continue
    previews = _preview_entries(project)
    return {"total_bytes": total, "preview_bytes": sum(size for _, size, _ in previews),
            "preview_count": len(previews)}


def prune_preview_cache(project: str | Path, *, clear: bool = False, now: float | None = None,
                        max_age: int = PREVIEW_MAX_AGE, max_bytes: int = PREVIEW_MAX_BYTES) -> dict:
    """Evict only generated previews; leave raw downloads and all active work alone."""
    now = time.time() if now is None else now
    entries = sorted(_preview_entries(project), key=lambda row: row[2])
    remaining = sum(size for _, size, _ in entries)
    removed = count = 0
    for path, size, modified in entries:
        age = now - modified / 1e9
        if not clear and not (age > max_age or (remaining > max_bytes and age > 60)):
            continue
        try:
            # Revalidate immediately before removing a cache entry changed by a worker.
            project_cache_dir(project, "previews", create=False)
            info = _ordinary(path)
            if not stat.S_ISREG(info.st_mode) or info.st_mtime_ns != modified or info.st_size != size:
                continue
            path.unlink()
        except (OSError, ValueError):
            continue
        remaining -= size
        removed += size
        count += 1
    return {"removed_bytes": removed, "removed_count": count, "remaining_bytes": remaining}
