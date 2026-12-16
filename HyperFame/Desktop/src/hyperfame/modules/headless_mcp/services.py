# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared, GUI-free services for HyperFame's native Headless MCP tools.

The services operate on HyperFame's existing hyperfame.project.json format.
They intentionally do not import PySide6 or the desktop application shell.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import stat
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Iterable

from hyperfame.core import project as project_store
from hyperfame.core.media_library import MediaAsset
from hyperfame.core.settings import application_data_dir


MAX_ENTRIES = 100_000
MAX_PAGE = 100
MAX_TEXT_BYTES = 32_768
MAX_READ_BYTES = 1024 * 1024
MAX_MEDIA_COPY_BYTES = 8 * 1024 * 1024 * 1024
MAX_KEYWORD_SCAN_BYTES = 2_000_000
SCAN_TIME_BUDGET_SECONDS = 8
TEXT_EXTENSIONS = {
    ".txt", ".json", ".jsonl", ".md", ".csv", ".tsv", ".xml", ".yaml",
    ".yml", ".toml", ".ini", ".srt", ".vtt", ".log", ".nfo", ".meta",
}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".wmv"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}


class HeadlessMCPError(RuntimeError):
    """Safe, categorized error returned to an MCP caller."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _is_reparse_or_symlink(path: Path, metadata: os.stat_result | None = None) -> bool:
    try:
        info = metadata or path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attributes & reparse_flag)


def _is_regular_single_link(path: Path) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError as exc:
        raise HeadlessMCPError("not_found", "File is missing or inaccessible.") from exc
    if _is_reparse_or_symlink(path, info) or not stat.S_ISREG(info.st_mode):
        raise HeadlessMCPError("refused", "Only ordinary, non-linked files are allowed.")
    if getattr(info, "st_nlink", 1) != 1:
        raise HeadlessMCPError("refused", "Files with multiple hard links are not allowed.")
    return info


@dataclass
class OpenProject:
    path: Path
    document: dict[str, Any]
    saved_revision: str
    opened_at: str


class RevisionService:
    """One deterministic document-revision implementation shared by modules."""

    def read(self, project_path: str | Path, document: dict[str, Any]) -> str:
        return hashlib.sha256(_canonical_json(document)).hexdigest()

    def validate(
        self, project_path: str | Path, document: dict[str, Any],
        expected_revision: str | None = None,
    ) -> None:
        if expected_revision is not None and not hmac.compare_digest(
            self.read(project_path, document), str(expected_revision)
        ):
            raise HeadlessMCPError("conflict", "Project revision is stale; read the project again.")

    def after_mutation(self, project_path: str | Path, document: dict[str, Any]) -> str:
        self.validate_document(document)
        return self.read(project_path, document)

    @staticmethod
    def validate_document(document: dict[str, Any]) -> None:
        if not isinstance(document, dict):
            raise HeadlessMCPError("invalid_arguments", "Project document must be an object.")
        if document.get("schema_version") != project_store.PROJECT_SCHEMA_VERSION:
            raise HeadlessMCPError("invalid_arguments", "Unsupported HyperFame project schema.")
        settings = document.get("settings")
        if not isinstance(settings, dict):
            raise HeadlessMCPError("invalid_arguments", "Project settings must be an object.")
        width, height, fps = settings.get("width"), settings.get("height"), settings.get("fps")
        if not isinstance(width, int) or width < 1 or not isinstance(height, int) or height < 1:
            raise HeadlessMCPError("invalid_arguments", "Project frame dimensions must be positive integers.")
        if not isinstance(fps, (int, float)) or isinstance(fps, bool) or not 0 < float(fps) <= 240:
            raise HeadlessMCPError("invalid_arguments", "Project frame rate must be between 0 and 240.")
        if settings.get("color_space", "sdr") not in {"sdr", "hlg", "pq"}:
            raise HeadlessMCPError("invalid_arguments", "Project color_space must be sdr, hlg or pq.")
        if not isinstance(document.get("assets"), list) or not isinstance(document.get("timeline"), dict):
            raise HeadlessMCPError("invalid_arguments", "Project assets or timeline data is malformed.")


class WorkspaceService:
    """Authorized filesystem operations with traversal and link protections."""

    def __init__(self, roots: Iterable[str | Path]):
        resolved: list[Path] = []
        for root in roots:
            candidate = Path(root).expanduser()
            try:
                if candidate.exists() and candidate.is_dir() and not _is_reparse_or_symlink(candidate):
                    canonical = candidate.resolve(strict=True)
                    if canonical not in resolved:
                        resolved.append(canonical)
            except OSError:
                continue
        self._roots = tuple(resolved)
        self._cursor_states: dict[str, dict[str, Any]] = {}
        self._cursor_lock = RLock()

    @classmethod
    def default_roots(cls) -> list[Path]:
        """Use narrow HyperFame workspace roots; optional roots require explicit configuration."""
        configured = os.environ.get("HYPERFAME_MCP_ROOTS", "").strip()
        if configured:
            return [Path(part.strip()).expanduser() for part in configured.split(os.pathsep) if part.strip()]
        data_root = application_data_dir() / "Projects"
        data_root.mkdir(parents=True, exist_ok=True)
        roots = [data_root]
        for candidate in (
            Path.home() / "Desktop" / "HyperFame",
            Path.home() / "Documents" / "HyperFame",
        ):
            if candidate.exists() and candidate.is_dir():
                roots.append(candidate)
        return roots

    @property
    def authorized_roots(self) -> tuple[Path, ...]:
        return self._roots

    def roots(self) -> dict[str, Any]:
        return {
            "roots": [
                {"alias": root.name.lower().replace(" ", "-"), "path": str(root)}
                for root in self._roots
            ],
            "limits": {
                "maxEntries": MAX_ENTRIES, "maxPage": MAX_PAGE,
                "maxTextBytes": MAX_TEXT_BYTES, "maxReadBytes": MAX_READ_BYTES,
                "symlinks": "refused", "hardLinks": "refused for file operations",
            },
        }

    def _root_for(self, path: Path) -> Path:
        for root in self._roots:
            try:
                path.relative_to(root)
                return root
            except ValueError:
                continue
        raise HeadlessMCPError("unauthorized_path", "Path is outside the authorized HyperFame workspace roots.")

    def resolve(
        self, raw_path: str | Path, *, allow_missing: bool = False,
        parent: bool = False,
    ) -> Path:
        raw = str(raw_path).strip()
        if not raw:
            raise HeadlessMCPError("invalid_arguments", "A non-empty path is required.")
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            # Relative paths are accepted only under the first explicitly authorized root.
            if not self._roots:
                raise HeadlessMCPError("unauthorized_path", "No authorized workspace roots are configured.")
            first = candidate.parts[0] if candidate.parts else ""
            alias_root = next(
                (root for root in self._roots
                 if first.lower() in {root.name.lower(), root.name.lower().replace(" ", "-")}),
                None,
            )
            if alias_root is not None:
                candidate = alias_root.joinpath(*candidate.parts[1:])
            else:
                candidate = self._roots[0] / candidate
        try:
            candidate = Path(os.path.abspath(candidate))
            root = self._root_for(candidate)
        except (OSError, HeadlessMCPError) as exc:
            if isinstance(exc, HeadlessMCPError):
                raise
            raise HeadlessMCPError("unauthorized_path", "Path could not be resolved.") from exc

        # Check every existing component without following a caller-supplied link.
        try:
            relative = candidate.relative_to(root)
            current = root
            if _is_reparse_or_symlink(root):
                raise HeadlessMCPError("unauthorized_path", "Authorized root is a link or reparse point.")
            parts = relative.parts
            check_parts = parts[:-1] if parent else parts
            for part in check_parts:
                current = current / part
                if current.exists() or current.is_symlink():
                    if _is_reparse_or_symlink(current):
                        raise HeadlessMCPError("unauthorized_path", "Linked or reparse-point paths are refused.")
            if parent:
                parent_path = candidate.parent.resolve(strict=True)
                parent_path.relative_to(root)
                if not parent_path.is_dir():
                    raise HeadlessMCPError("not_found", "Destination parent is not a directory.")
                resolved = parent_path / candidate.name
            else:
                if not allow_missing and not candidate.exists():
                    raise HeadlessMCPError("not_found", "Path does not exist.")
                if candidate.exists():
                    resolved = candidate.resolve(strict=True)
                    resolved.relative_to(root)
                else:
                    # Recent-project metadata may refer to a folder whose parent
                    # was also removed. Walk up to the nearest existing ancestor,
                    # authorize it, then rebuild the missing suffix lexically.
                    ancestor = candidate.parent
                    missing: list[str] = [candidate.name]
                    while not ancestor.exists() and ancestor != root:
                        missing.append(ancestor.name)
                        ancestor = ancestor.parent
                    ancestor_resolved = ancestor.resolve(strict=True)
                    ancestor_resolved.relative_to(root)
                    if _is_reparse_or_symlink(ancestor):
                        raise HeadlessMCPError("unauthorized_path", "Missing path has an unsafe ancestor.")
                    resolved = ancestor_resolved.joinpath(*reversed(missing))
                    resolved.relative_to(root)
        except HeadlessMCPError:
            raise
        except (OSError, ValueError) as exc:
            raise HeadlessMCPError("unauthorized_path", "Path is inaccessible or escapes its authorized root.") from exc
        return resolved

    def _file(self, raw_path: str) -> Path:
        path = self.resolve(raw_path)
        _is_regular_single_link(path)
        return path

    def metadata(self, raw_path: str) -> dict[str, Any]:
        path = self.resolve(raw_path)
        if path.is_file():
            _is_regular_single_link(path)
        info = path.stat()
        if not (path.is_dir() or path.is_file()):
            raise HeadlessMCPError("refused", "Only ordinary files and folders are supported.")
        return {
            "name": path.name, "path": str(path),
            "kind": "folder" if path.is_dir() else "file",
            "extension": path.suffix.lower() if path.is_file() else None,
            "sizeBytes": info.st_size if path.is_file() else None,
            "modifiedUnixSeconds": int(info.st_mtime),
        }

    def hash(self, raw_path: str) -> dict[str, Any]:
        path = self._file(raw_path)
        return {"path": str(path), "sizeBytes": path.stat().st_size, "algorithm": "sha256", "sha256": _sha256_file(path)}

    def read(self, raw_path: str, max_bytes: int = MAX_READ_BYTES) -> dict[str, Any]:
        if not 1 <= int(max_bytes) <= MAX_READ_BYTES:
            raise HeadlessMCPError("invalid_arguments", f"maxBytes must be between 1 and {MAX_READ_BYTES}.")
        path = self._file(raw_path)
        if path.suffix.lower() not in TEXT_EXTENSIONS:
            raise HeadlessMCPError("refused", "Only supported text, JSON and metadata files can be read.")
        with path.open("rb") as stream:
            data = stream.read(int(max_bytes) + 1)
        truncated = len(data) > int(max_bytes)
        data = data[:int(max_bytes)]
        try:
            if data.startswith((b"\xff\xfe", b"\xfe\xff")):
                text = data.decode("utf-16")
            elif data.startswith(b"\xef\xbb\xbf"):
                text = data.decode("utf-8-sig")
            else:
                text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HeadlessMCPError("invalid_arguments", "Only UTF-8 and BOM-marked UTF-16 text are supported.") from exc
        if "\x00" in text:
            raise HeadlessMCPError("refused", "Binary content is not supported.")
        return {"path": str(path), "content": text, "bytesRead": len(data), "truncated": truncated}

    def mkdir(self, raw_path: str, confirm: bool) -> dict[str, Any]:
        if confirm is not True:
            raise HeadlessMCPError("refused", "confirm:true is required.")
        target = self.resolve(raw_path, allow_missing=True, parent=True)
        if target.exists():
            raise HeadlessMCPError("conflict", "Destination already exists.")
        target.mkdir()
        return {"created": True, "path": str(target)}

    def copy(self, raw_path: str, raw_destination: str, confirm: bool) -> dict[str, Any]:
        if confirm is not True:
            raise HeadlessMCPError("refused", "confirm:true is required.")
        source = self._file(raw_path)
        destination = self.resolve(raw_destination, allow_missing=True, parent=True)
        if source.name.lower() == project_store.PROJECT_FILENAME.lower() or destination.name.lower() == project_store.PROJECT_FILENAME.lower():
            raise HeadlessMCPError("refused", "Project manifests cannot be copied as ordinary workspace files.")
        if destination.exists():
            raise HeadlessMCPError("conflict", "Destination already exists; overwrite is refused.")
        source_hash = _sha256_file(source)
        try:
            with source.open("rb") as src, destination.open("xb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            copied_hash = _sha256_file(destination)
            if not hmac.compare_digest(source_hash, copied_hash):
                destination.unlink(missing_ok=True)
                raise HeadlessMCPError("internal_error", "Copy verification failed; destination was removed.")
        except HeadlessMCPError:
            raise
        except OSError as exc:
            destination.unlink(missing_ok=True)
            raise HeadlessMCPError("internal_error", "Copy failed; destination was removed.") from exc
        return {"copied": True, "source": str(source), "destination": str(destination), "sha256": copied_hash}

    def write(self, raw_path: str, content: str, confirm: bool) -> dict[str, Any]:
        if confirm is not True:
            raise HeadlessMCPError("refused", "confirm:true is required.")
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_TEXT_BYTES:
            raise HeadlessMCPError("invalid_arguments", f"content must be UTF-8 text no larger than {MAX_TEXT_BYTES} bytes.")
        destination = self.resolve(raw_path, allow_missing=True, parent=True)
        if destination.name.lower() == project_store.PROJECT_FILENAME.lower():
            raise HeadlessMCPError("refused", "Project manifests cannot be created through filesystem_write.")
        if destination.exists():
            raise HeadlessMCPError("conflict", "Destination already exists; overwrite is refused.")
        payload = content.encode("utf-8")
        try:
            with destination.open("xb") as stream:
                stream.write(payload)
        except OSError as exc:
            raise HeadlessMCPError("internal_error", "Unable to create the new file.") from exc
        return {"written": True, "path": str(destination), "sizeBytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}

    def move(self, raw_path: str, raw_destination: str, confirm: bool, *, rename: bool = False) -> dict[str, Any]:
        if confirm is not True:
            raise HeadlessMCPError("refused", "confirm:true is required.")
        source = self._file(raw_path)
        if source.name.lower() == project_store.PROJECT_FILENAME.lower():
            raise HeadlessMCPError("refused", "Project manifests cannot be moved or renamed independently.")
        destination = self.resolve(raw_destination, allow_missing=True, parent=True)
        if destination.name.lower() == project_store.PROJECT_FILENAME.lower():
            raise HeadlessMCPError("refused", "Project manifests cannot be moved or renamed as ordinary workspace files.")
        if destination.exists():
            raise HeadlessMCPError("conflict", "Destination already exists; overwrite is refused.")
        try:
            if os.name == "nt":
                # Windows os.rename refuses an existing destination.
                os.rename(source, destination)
            else:
                # Link-then-unlink provides create-only destination semantics on POSIX.
                os.link(source, destination, follow_symlinks=False)
                source.unlink()
        except OSError as exc:
            try:
                if destination.exists() and source.exists():
                    destination.unlink()
            except OSError:
                pass
            raise HeadlessMCPError("internal_error", "Move/rename failed; no overwrite was performed.") from exc
        return {"moved" if not rename else "renamed": True, "source": str(source), "destination": str(destination)}

    def delete(self, raw_path: str, confirm: bool) -> dict[str, Any]:
        if confirm is not True:
            raise HeadlessMCPError("refused", "confirm:true is required.")
        source = self._file(raw_path)
        if source.name.lower() == project_store.PROJECT_FILENAME.lower():
            raise HeadlessMCPError("refused", "Project manifests cannot be moved to Trash independently.")
        root = self._root_for(source)
        trash = root / ".hyperfame-trash"
        if not trash.exists():
            trash.mkdir()
        if _is_reparse_or_symlink(trash):
            raise HeadlessMCPError("refused", "Workspace Trash is not an ordinary directory.")
        destination = trash / f"{uuid.uuid4().hex}_{source.name}"
        try:
            os.rename(source, destination)
        except OSError as exc:
            raise HeadlessMCPError("internal_error", "Unable to move file into recoverable workspace Trash.") from exc
        return {"trashed": True, "originalPath": str(source), "trashPath": str(destination), "recoverable": True}

    def _cursor(self, action: str, path: Path, options: dict[str, Any], offset: int) -> str:
        token = secrets.token_urlsafe(24)
        now = time.monotonic()
        with self._cursor_lock:
            self._cursor_states = {
                key: state for key, state in self._cursor_states.items()
                if now - state["created"] <= 120
            }
            if len(self._cursor_states) >= 64:
                oldest = min(self._cursor_states, key=lambda key: self._cursor_states[key]["created"])
                self._cursor_states.pop(oldest, None)
            self._cursor_states[token] = {
                "action": action, "path": str(path), "options": dict(options),
                "offset": offset, "created": now,
            }
        return token

    def _read_cursor(self, token: str, action: str, path: Path, options: dict[str, Any]) -> int:
        with self._cursor_lock:
            state = self._cursor_states.pop(token, None)
        if state is None or time.monotonic() - state["created"] > 120:
            raise HeadlessMCPError("invalid_arguments", "Invalid, expired or already-used scan cursor; restart the scan.")
        if state["action"] != action or state["path"] != str(path) or state["options"] != options:
            raise HeadlessMCPError("invalid_arguments", "Scan cursor does not match the original path and arguments.")
        offset = int(state["offset"])
        if offset < 0 or offset > MAX_ENTRIES:
            raise HeadlessMCPError("invalid_arguments", "Invalid scan cursor offset.")
        return offset

    @staticmethod
    def _walk(root: Path, max_depth: int | None = None):
        root_depth = len(root.parts)
        for current, directories, filenames in os.walk(root, followlinks=False):
            current_path = Path(current)
            depth = len(current_path.parts) - root_depth
            directories[:] = sorted(
                name for name in directories
                if not name.startswith(".") and not _is_reparse_or_symlink(current_path / name)
                and (max_depth is None or depth < max_depth)
            )
            yield current_path, directories, sorted(filenames)
            if max_depth is not None and depth >= max_depth:
                directories[:] = []

    def list(self, raw_path: str, *, offset: int = 0, limit: int = 50, max_entries: int = MAX_ENTRIES,
             resume: bool = False, scan_cursor: str | None = None) -> dict[str, Any]:
        root = self.resolve(raw_path)
        if not root.is_dir():
            raise HeadlessMCPError("invalid_arguments", "filesystem_list requires a directory.")
        if not 0 <= offset <= MAX_ENTRIES or not 1 <= limit <= MAX_PAGE or not 1 <= max_entries <= MAX_ENTRIES:
            raise HeadlessMCPError("invalid_arguments", "offset, limit or maxEntries exceeds the supported bounds.")
        if resume and offset:
            raise HeadlessMCPError("invalid_arguments", "Use either offset pagination or continuation scanning, not both.")
        options = {"maxEntries": max_entries, "limit": limit}
        scan_offset = 0
        if scan_cursor:
            if not resume:
                raise HeadlessMCPError("invalid_arguments", "scanCursor requires resume:true.")
            scan_offset = self._read_cursor(scan_cursor, "list", root, options)
        elif not resume:
            scan_offset = offset
        rows: list[dict[str, Any]] = []
        visited = 0
        more = False
        started = time.monotonic()
        target = scan_offset + max_entries
        try:
            children = sorted(root.iterdir(), key=lambda p: p.name.lower())
            for child in children:
                if _is_reparse_or_symlink(child):
                    continue
                if visited >= target or time.monotonic() - started >= SCAN_TIME_BUDGET_SECONDS:
                    more = True
                    break
                visited += 1
                if visited > scan_offset and len(rows) < limit:
                    try:
                        rows.append(self.metadata(str(child)))
                    except HeadlessMCPError:
                        continue
                if len(rows) >= limit:
                    # A page is complete; a continuation resumes after the last returned entry.
                    more = visited < len(children)
                    break
        except OSError as exc:
            raise HeadlessMCPError("not_found", "Directory could not be enumerated.") from exc
        cursor = self._cursor("list", root, options, visited) if more and resume else None
        return {
            "path": str(root), "entries": rows, "total": visited,
            "offset": offset if not resume else scan_offset,
            "nextOffset": None if resume else (offset + len(rows) if more else None),
            "partial": more, "nextScanCursor": cursor,
        }

    def inspect(self, raw_path: str, *, max_depth: int | None = None, max_entries: int = MAX_ENTRIES,
                offset: int = 0, limit: int = 50, resume: bool = False,
                scan_cursor: str | None = None, counts_only: bool = False) -> dict[str, Any]:
        root = self.resolve(raw_path)
        if not root.is_dir():
            raise HeadlessMCPError("invalid_arguments", "filesystem_inspect requires a directory.")
        if max_entries < 1 or max_entries > MAX_ENTRIES or (max_depth is not None and max_depth < 1) or not 0 <= offset <= MAX_ENTRIES or not 1 <= limit <= MAX_PAGE:
            raise HeadlessMCPError("invalid_arguments", "Invalid inspection bounds.")
        if resume and offset:
            raise HeadlessMCPError("invalid_arguments", "Use either offset pagination or continuation scanning, not both.")
        options = {"maxDepth": max_depth, "maxEntries": max_entries, "countsOnly": counts_only, "limit": limit}
        scan_offset = 0
        if scan_cursor:
            if not resume:
                raise HeadlessMCPError("invalid_arguments", "scanCursor requires resume:true.")
            scan_offset = self._read_cursor(scan_cursor, "inspect", root, options)
        folders = files = skipped = processed = 0
        total_bytes = 0
        started = time.monotonic()
        entries: list[dict[str, Any]] = []
        page_start = scan_offset if resume else offset
        target = scan_offset + max_entries
        more = False
        for current, directories, filenames in self._walk(root, max_depth):
            for name in list(directories) + filenames:
                item = current / name
                if _is_reparse_or_symlink(item):
                    skipped += 1
                    continue
                if processed >= target or time.monotonic() - started >= SCAN_TIME_BUDGET_SECONDS:
                    more = True
                    break
                processed += 1
                try:
                    info = item.stat()
                    if item.is_dir():
                        folders += 1
                    elif item.is_file():
                        files += 1
                        total_bytes += info.st_size
                    else:
                        skipped += 1
                        continue
                    if not counts_only and processed > page_start and len(entries) < limit:
                        entries.append(self.metadata(str(item)))
                        if len(entries) >= limit:
                            more = True
                            break
                except (OSError, HeadlessMCPError):
                    skipped += 1
            if more:
                break
        complete = not more
        cursor = self._cursor("inspect", root, options, processed) if more and resume else None
        return {
            "path": str(root), "folders": folders, "files": files, "totalBytes": total_bytes,
            "entries": entries, "processedEntries": processed, "partial": not complete,
            "skipped": skipped, "countsOnly": counts_only,
            "nextOffset": None if resume or counts_only or not more else offset + len(entries),
            "nextScanCursor": cursor,
        }

    def search(self, raw_path: str, *, filename: str | None = None, extension: str | None = None,
               keyword: str | None = None, offset: int = 0, limit: int = 50,
               max_entries: int = MAX_ENTRIES, resume: bool = False, scan_cursor: str | None = None) -> dict[str, Any]:
        root = self.resolve(raw_path)
        if not root.is_dir():
            raise HeadlessMCPError("invalid_arguments", "filesystem_search requires a directory.")
        if not any((filename, extension, keyword)):
            raise HeadlessMCPError("invalid_arguments", "At least one search filter is required.")
        if keyword and len(keyword.encode("utf-8")) > MAX_TEXT_BYTES:
            raise HeadlessMCPError("invalid_arguments", "keyword exceeds the supported text limit.")
        if not 0 <= offset <= MAX_ENTRIES or not 1 <= limit <= MAX_PAGE or not 1 <= max_entries <= MAX_ENTRIES:
            raise HeadlessMCPError("invalid_arguments", "Search bounds are invalid.")
        if resume and offset:
            raise HeadlessMCPError("invalid_arguments", "Use either offset pagination or continuation scanning, not both.")
        options = {"filename": filename, "extension": extension, "keyword": keyword, "maxEntries": max_entries, "limit": limit}
        scan_offset = 0
        if scan_cursor:
            if not resume:
                raise HeadlessMCPError("invalid_arguments", "scanCursor requires resume:true.")
            scan_offset = self._read_cursor(scan_cursor, "search", root, options)
        matches: list[dict[str, Any]] = []
        visited = skipped = matched = 0
        keyword_bytes = 0
        more = False
        started = time.monotonic()
        target = scan_offset + max_entries
        needle = keyword.lower() if keyword else None
        for current, directories, filenames in self._walk(root):
            for name in filenames:
                item = current / name
                if _is_reparse_or_symlink(item):
                    skipped += 1
                    continue
                if visited >= target or time.monotonic() - started >= SCAN_TIME_BUDGET_SECONDS:
                    more = True
                    break
                visited += 1
                try:
                    info = _is_regular_single_link(item)
                    if filename and filename.lower() not in item.name.lower():
                        continue
                    if extension and item.suffix.lower() != extension.lower().lstrip(".") and item.suffix.lower() != "." + extension.lower().lstrip("."):
                        continue
                    if needle and needle not in item.name.lower():
                        if item.suffix.lower() not in TEXT_EXTENSIONS or info.st_size > MAX_TEXT_BYTES or keyword_bytes + info.st_size > MAX_KEYWORD_SCAN_BYTES:
                            skipped += 1
                            continue
                        keyword_bytes += info.st_size
                        try:
                            text = self.read(str(item), MAX_TEXT_BYTES)["content"]
                        except HeadlessMCPError:
                            skipped += 1
                            continue
                        if needle not in text.lower():
                            continue
                    matched += 1
                    if visited > scan_offset and matched > offset and len(matches) < limit:
                        matches.append(self.metadata(str(item)))
                        if len(matches) >= limit:
                            more = True
                            break
                except (OSError, HeadlessMCPError):
                    skipped += 1
            if more:
                break
        cursor = self._cursor("search", root, options, visited) if more and resume else None
        return {"path": str(root), "matches": matches, "totalMatches": matched, "offset": offset,
                "nextOffset": None if resume or not more else offset + len(matches),
                "visitedEntries": visited, "skipped": skipped, "partial": more, "nextScanCursor": cursor}

    def trash_project(self, path: Path, expected_name: str) -> dict[str, Any]:
        source = self.resolve(str(path))
        if source != path.resolve() or not source.is_dir():
            raise HeadlessMCPError("not_found", "Project folder is unavailable.")
        manifest = self._file(str(source / project_store.PROJECT_FILENAME))
        _, document = project_store.load_project(source)
        if document.get("title") != expected_name:
            raise HeadlessMCPError("conflict", "Project title changed; review the project before confirming again.")
        if not manifest.is_file():
            raise HeadlessMCPError("not_found", "Project manifest is unavailable.")
        trash = source.parent / ".hyperfame-trash"
        trash.mkdir(exist_ok=True)
        if _is_reparse_or_symlink(trash):
            raise HeadlessMCPError("refused", "Project Trash is not an ordinary directory.")
        destination = trash / f"{uuid.uuid4().hex}_{source.name}"
        try:
            os.rename(source, destination)
        except OSError as exc:
            raise HeadlessMCPError("internal_error", "Unable to move the project into recoverable Trash.") from exc
        return {"deleted": True, "recoverable": True, "originalPath": str(source), "trashPath": str(destination)}


class ProjectService:
    """Headless project sessions and recent history using HyperFame's native model."""

    def __init__(self, workspace: WorkspaceService, revisions: RevisionService, state_dir: Path | None = None):
        self.workspace = workspace
        self.revisions = revisions
        self.state_dir = state_dir or (application_data_dir() / "headless-mcp")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.recents_file = self.state_dir / "recents.json"
        self._sessions: dict[str, OpenProject] = {}
        self._lock = RLock()

    @staticmethod
    def _key(path: Path) -> str:
        return os.path.normcase(str(path.resolve()))

    def _read_recents(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.recents_file.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _write_recents(self, rows: list[dict[str, Any]]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.recents_file.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(rows[:100], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, self.recents_file)

    def _remember(self, path: Path, document: dict[str, Any]) -> None:
        rows = self._read_recents()
        key = self._key(path)
        rows = [row for row in rows if not isinstance(row, dict) or self._key(Path(row.get("path", path))) != key]
        rows.insert(0, {"path": str(path), "name": document.get("title", path.name), "openedAt": _now()})
        self._write_recents(rows)

    def _session(self, raw_path: str) -> OpenProject:
        path = self.workspace.resolve(raw_path)
        key = self._key(path)
        with self._lock:
            session = self._sessions.get(key)
        if session is None:
            raise HeadlessMCPError("not_found", "Project is not open in this Headless session.")
        return session

    def list_recent_history(self) -> dict[str, Any]:
        rows = []
        for row in self._read_recents():
            if not isinstance(row, dict):
                continue
            raw = row.get("path")
            if not isinstance(raw, str):
                continue
            try:
                path = self.workspace.resolve(raw, allow_missing=True)
            except HeadlessMCPError:
                continue
            manifest_path = path / project_store.PROJECT_FILENAME
            present = path.is_dir() and manifest_path.is_file()
            item = {"path": str(path), "name": row.get("name", path.name), "present": present, "openedAt": row.get("openedAt")}
            if present:
                try:
                    self.workspace._file(str(manifest_path))
                    _, doc = project_store.load_project(path)
                    settings = doc.get("settings", {})
                    item.update({"width": settings.get("width"), "height": settings.get("height"), "fps": settings.get("fps")})
                    item["editedAt"] = int((path / project_store.PROJECT_FILENAME).stat().st_mtime)
                except Exception:
                    item["present"] = False
            rows.append(item)
        return {"total": len(rows), "projects": rows}

    def list_recent(self) -> list[dict[str, Any]]:
        return [row for row in self.list_recent_history()["projects"] if row["present"]]

    def create(self, location: str, name: str, video: dict[str, Any] | None = None) -> dict[str, Any]:
        parent = self.workspace.resolve(location)
        if not parent.is_dir():
            raise HeadlessMCPError("invalid_arguments", "Project location must be an existing authorized directory.")
        title = str(name).strip()
        if not title or len(title) > 128:
            raise HeadlessMCPError("invalid_arguments", "Project name must contain 1 to 128 characters.")
        video = video or {}
        width, height = int(video.get("width", 1920)), int(video.get("height", 1080))
        rate_num, rate_den = int(video.get("rateNum", 30)), int(video.get("rateDen", 1))
        if width < 1 or height < 1 or rate_num < 1 or rate_den < 1:
            raise HeadlessMCPError("invalid_arguments", "Video dimensions and rational frame rate must be positive.")
        if rate_num / rate_den > 240:
            raise HeadlessMCPError("invalid_arguments", "Frame rate cannot exceed 240 fps.")
        color_space = str(video.get("colorSpace", "sdr")).lower()
        if color_space not in {"sdr", "hlg", "pq"}:
            raise HeadlessMCPError("invalid_arguments", "colorSpace must be sdr, hlg or pq.")
        folder_name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", title).strip(" .") or "Untitled Project"
        project_path = parent / folder_name
        try:
            # Reserve the project directory exclusively before writing its manifest.
            project_path.mkdir()
        except FileExistsError as exc:
            raise HeadlessMCPError("conflict", "A folder already exists at the requested project location.") from exc
        except OSError as exc:
            raise HeadlessMCPError("internal_error", "Unable to reserve the new project directory.") from exc
        try:
            document = project_store.create_project(project_path, title, width=width, height=height, fps=rate_num / rate_den)
            document["settings"]["rate_num"] = rate_num
            document["settings"]["rate_den"] = rate_den
            document["settings"]["color_space"] = color_space
            project_store.save_project(project_path, document)
        except Exception as exc:
            raise HeadlessMCPError("internal_error", "Unable to create the HyperFame project.") from exc
        self.open(str(project_path))
        return self.summary(str(project_path))

    def open(self, raw_path: str) -> dict[str, Any]:
        path = self.workspace.resolve(raw_path)
        if not path.is_dir():
            raise HeadlessMCPError("invalid_arguments", "project_open requires a project folder.")
        try:
            self.workspace._file(str(path / project_store.PROJECT_FILENAME))
            project_path, document = project_store.load_project(path)
        except Exception as exc:
            raise HeadlessMCPError("invalid_arguments", "Folder does not contain a valid HyperFame project.") from exc
        self.revisions.validate_document(document)
        key = self._key(project_path)
        with self._lock:
            existing = self._sessions.get(key)
            if existing is None:
                self._sessions[key] = OpenProject(project_path, document, self.revisions.read(project_path, document), _now())
                existing = self._sessions[key]
        self._remember(project_path, existing.document)
        return self.summary(str(project_path))

    def save(self, raw_path: str, name: str | None = None) -> dict[str, Any]:
        session = self._session(raw_path)
        with self._lock:
            try:
                self.workspace._file(str(session.path / project_store.PROJECT_FILENAME))
                _, disk_document = project_store.load_project(session.path)
            except Exception as exc:
                raise HeadlessMCPError("not_found", "Project file is missing or invalid.") from exc
            disk_revision = self.revisions.read(session.path, disk_document)
            if not hmac.compare_digest(disk_revision, session.saved_revision):
                raise HeadlessMCPError("conflict", "Project changed on disk since it was opened; reload before saving.")
            if name is not None:
                if not name.strip() or len(name.strip()) > 128:
                    raise HeadlessMCPError("invalid_arguments", "Project name must contain 1 to 128 characters.")
                session.document["title"] = name.strip()
            self.revisions.validate_document(session.document)
            try:
                project_store.save_project(session.path, session.document)
                _, saved = project_store.load_project(session.path)
            except Exception as exc:
                raise HeadlessMCPError("internal_error", "Unable to save the HyperFame project.") from exc
            session.document = saved
            session.saved_revision = self.revisions.read(session.path, saved)
            self._remember(session.path, saved)
            return self.summary(str(session.path))

    def close(self, raw_path: str, save: bool = False) -> dict[str, Any]:
        session = self._session(raw_path)
        if save:
            self.save(str(session.path))
        with self._lock:
            self._sessions.pop(self._key(session.path), None)
        return {"closed": True, "path": str(session.path), "saved": bool(save)}

    def get(self, raw_path: str) -> dict[str, Any]:
        session = self._session(raw_path)
        with self._lock:
            document = json.loads(json.dumps(session.document))
            revision = self.revisions.read(session.path, session.document)
        return {"path": str(session.path), "project": document, "revision": revision}

    def revision(self, raw_path: str) -> str:
        session = self._session(raw_path)
        with self._lock:
            return self.revisions.read(session.path, session.document)

    def validate(self, raw_path: str, expected_revision: str | None = None) -> dict[str, Any]:
        session = self._session(raw_path)
        with self._lock:
            self.revisions.validate(session.path, session.document, expected_revision)
            self.revisions.validate_document(session.document)
            return {"valid": True, "path": str(session.path), "revision": self.revisions.read(session.path, session.document)}

    def summary(self, raw_path: str, group_offset: int = 0, group_limit: int = 50) -> dict[str, Any]:
        session = self._session(raw_path)
        if not 0 <= group_offset <= MAX_ENTRIES or not 1 <= group_limit <= MAX_PAGE:
            raise HeadlessMCPError("invalid_arguments", "groupOffset or groupLimit is outside the supported bounds.")
        document = session.document
        settings = document.get("settings", {})
        assets = document.get("assets", [])
        timeline = document.get("timeline", {})
        tracks = timeline.get("tracks", []) if isinstance(timeline, dict) else []
        clips = timeline.get("clips", []) if isinstance(timeline, dict) else []
        grouped: dict[str, list[dict[str, Any]]] = {}
        for clip in clips if isinstance(clips, list) else []:
            if isinstance(clip, dict):
                grouped.setdefault(str(clip.get("track_id") or clip.get("trackId") or "unassigned"), []).append(clip)
        track_rows = [
            {"trackId": key, "clipCount": len(items),
             "clipIds": [item.get("clip_id") or item.get("clipId") or item.get("id") for item in items]}
            for key, items in grouped.items()
        ]
        page = track_rows[group_offset:group_offset + group_limit]
        revision = self.revisions.read(session.path, document)
        return {
            "project": {"id": document.get("project_id"), "name": document.get("title"), "path": str(session.path),
                        "width": settings.get("width"), "height": settings.get("height"), "fps": settings.get("fps")},
            "colorSpace": settings.get("color_space", "sdr"),
            "revision": revision, "assetCount": len(assets) if isinstance(assets, list) else 0,
            "trackCount": len(tracks) if isinstance(tracks, list) else 0,
            "clipCount": len(clips) if isinstance(clips, list) else 0,
            "duration": float(timeline.get("duration", 0) or 0) if isinstance(timeline, dict) else 0,
            "trackGroups": page, "groupOffset": group_offset,
            "nextGroupOffset": group_offset + len(page) if group_offset + len(page) < len(track_rows) else None,
            "clipGroups": [], "clipGroupsSupported": False,
            "overlayGroups": [], "overlayGroupsSupported": False,
        }

    def set_video(self, raw_path: str, video: dict[str, Any]) -> dict[str, Any]:
        session = self._session(raw_path)
        if not isinstance(video, dict):
            raise HeadlessMCPError("invalid_arguments", "video must be an object.")
        width, height = video.get("width"), video.get("height")
        rate_num, rate_den = video.get("rateNum"), video.get("rateDen", 1)
        if any(not isinstance(value, int) or isinstance(value, bool) for value in (width, height, rate_num, rate_den)):
            raise HeadlessMCPError("invalid_arguments", "width, height, rateNum and rateDen must be integers.")
        if width < 1 or height < 1 or rate_num < 1 or rate_den < 1 or rate_num / rate_den > 240:
            raise HeadlessMCPError("invalid_arguments", "Video dimensions and frame rate are outside supported limits.")
        color_space = str(video.get("colorSpace", "sdr")).lower()
        if color_space not in {"sdr", "hlg", "pq"}:
            raise HeadlessMCPError("invalid_arguments", "colorSpace must be sdr, hlg or pq.")
        with self._lock:
            settings = session.document["settings"]
            settings.update({"width": width, "height": height, "fps": rate_num / rate_den,
                             "aspect_ratio": f"{width}:{height}", "rate_num": rate_num, "rate_den": rate_den,
                             "color_space": color_space})
            revision = self.revisions.after_mutation(session.path, session.document)
        result = self.summary(str(session.path))
        result["revision"] = revision
        return result

    def delete(self, raw_path: str, expected_name: str, confirm: bool) -> dict[str, Any]:
        if confirm is not True:
            raise HeadlessMCPError("refused", "confirm:true is required after explicit approval.")
        path = self.workspace.resolve(raw_path)
        key = self._key(path)
        recent = next((row for row in self._read_recents()
                       if isinstance(row, dict) and isinstance(row.get("path"), str)
                       and self._key(Path(row["path"])) == key), None)
        if recent is None:
            raise HeadlessMCPError("not_found", "Project is no longer in Recent Projects.")
        if recent.get("name") != expected_name:
            raise HeadlessMCPError("conflict", "Project name changed in Recent Projects; review it again.")
        with self._lock:
            if key in self._sessions:
                raise HeadlessMCPError("refused", "Close the project before moving it to recoverable Trash.")
        result = self.workspace.trash_project(path, expected_name)
        rows = [row for row in self._read_recents()
                if not isinstance(row, dict) or self._key(Path(row.get("path", ""))) != key]
        self._write_recents(rows)
        return result

    def remove_from_recent(self, raw_path: str, confirm: bool) -> dict[str, Any]:
        if confirm is not True:
            raise HeadlessMCPError("refused", "confirm:true is required after explicit approval.")
        path = self.workspace.resolve(raw_path, allow_missing=True)
        key = self._key(path)
        rows = self._read_recents()
        match = next((row for row in rows if isinstance(row, dict) and self._key(Path(row.get("path", ""))) == key), None)
        if match is None:
            raise HeadlessMCPError("not_found", "Project is no longer in Recent Projects.")
        if path.exists():
            raise HeadlessMCPError("refused", "Project is present again; refresh Recent Projects instead.")
        self._write_recents([row for row in rows if row is not match])
        return {"removedFromRecent": True, "path": str(path), "filesDeleted": False}


class MediaService:
    """Local-only media probe and project asset import."""

    def __init__(self, workspace: WorkspaceService, projects: ProjectService):
        self.workspace = workspace
        self.projects = projects

    @staticmethod
    def _kind(path: Path) -> str:
        ext = path.suffix.lower()
        if ext in VIDEO_EXTENSIONS:
            return "video"
        if ext in IMAGE_EXTENSIONS:
            return "image"
        if ext in AUDIO_EXTENSIONS:
            return "audio"
        raise HeadlessMCPError("invalid_arguments", "Unsupported media file extension.")

    def probe(self, raw_path: str) -> dict[str, Any]:
        path = self.workspace.resolve(raw_path)
        info = _is_regular_single_link(path)
        kind = self._kind(path)
        result: dict[str, Any] = {
            "path": str(path), "filename": path.name, "mediaType": kind,
            "sizeBytes": info.st_size, "mimeType": mimetypes.guess_type(path.name)[0],
            "duration": None, "streams": [], "width": None, "height": None,
            "frameRate": None, "codecs": [], "probeAvailable": False,
        }
        ffprobe = shutil.which("ffprobe")
        if not ffprobe:
            result["warning"] = "ffprobe is not installed; only basic file metadata is available."
            return result
        command = [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
        try:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
            if completed.returncode != 0:
                raise HeadlessMCPError("invalid_arguments", "ffprobe could not inspect this media file.")
            payload = json.loads(completed.stdout or "{}")
        except subprocess.TimeoutExpired as exc:
            raise HeadlessMCPError("dependency_unavailable", "Media probing exceeded the 30-second limit.") from exc
        except json.JSONDecodeError as exc:
            raise HeadlessMCPError("dependency_unavailable", "ffprobe returned invalid metadata.") from exc
        except OSError as exc:
            raise HeadlessMCPError("dependency_unavailable", "ffprobe could not be started.") from exc
        streams = payload.get("streams", []) if isinstance(payload, dict) else []
        result["probeAvailable"] = True
        result["streams"] = [
            {"index": s.get("index"), "codecType": s.get("codec_type"), "codec": s.get("codec_name"),
             "width": s.get("width"), "height": s.get("height"), "frameRate": s.get("avg_frame_rate")}
            for s in streams if isinstance(s, dict)
        ]
        video = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), {})
        fmt = payload.get("format", {}) if isinstance(payload, dict) else {}
        try:
            result["duration"] = float(fmt["duration"]) if fmt.get("duration") else None
        except (TypeError, ValueError):
            pass
        result["width"], result["height"] = video.get("width"), video.get("height")
        rate = video.get("avg_frame_rate")
        if isinstance(rate, str) and "/" in rate:
            numerator, denominator = rate.split("/", 1)
            try:
                result["frameRate"] = float(numerator) / float(denominator)
            except (ValueError, ZeroDivisionError):
                pass
        result["codecs"] = sorted({s.get("codec_name") for s in streams if isinstance(s, dict) and s.get("codec_name")})
        return result

    def import_media(self, project_path: str, file: str, copy_to_project: bool = False,
                     provenance: dict[str, Any] | None = None) -> dict[str, Any]:
        session = self.projects._session(project_path)
        source = self.workspace.resolve(file)
        source_info = _is_regular_single_link(source)
        kind = self._kind(source)
        digest = _sha256_file(source)
        existing_asset = None
        with self.projects._lock:
            existing_asset = next(
                (asset for asset in session.document.get("assets", [])
                 if isinstance(asset, dict) and asset.get("sha256") == digest),
                None,
            )
            existing_raw_path = existing_asset.get("path") if existing_asset else None
            already_portable = False
            if isinstance(existing_raw_path, str) and existing_raw_path and not Path(existing_raw_path).is_absolute():
                try:
                    existing_project_path = project_store.resolve_project_asset(session.path, existing_raw_path)
                    _is_regular_single_link(existing_project_path)
                    already_portable = True
                except (OSError, HeadlessMCPError, project_store.ProjectError):
                    already_portable = False
            if existing_asset and (not copy_to_project or already_portable):
                return {
                    "createdId": existing_asset.get("asset_id"), "asset": existing_asset,
                    "revision": self.projects.revisions.read(session.path, session.document),
                    "alreadyImported": True,
                }
        stored_path: Path = source
        if copy_to_project:
            if source_info.st_size < 1 or source_info.st_size > MAX_MEDIA_COPY_BYTES:
                raise HeadlessMCPError("invalid_arguments", "Project-local media copies must be nonempty and no larger than 8 GiB.")
            media_dir = session.path / "media"
            media_dir.mkdir(exist_ok=True)
            if _is_reparse_or_symlink(media_dir):
                raise HeadlessMCPError("refused", "Project media folder is not an ordinary directory.")
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", source.stem).strip("-.")[:64] or "media"
            stored_path = media_dir / f"{safe_name}_{digest[:12]}{source.suffix.lower()}"
            if stored_path.exists():
                _is_regular_single_link(stored_path)
                if not hmac.compare_digest(_sha256_file(stored_path), digest):
                    raise HeadlessMCPError("conflict", "A project media file already occupies the expected content-addressed path.")
            else:
                temporary = media_dir / f".{uuid.uuid4().hex}.tmp"
                try:
                    with source.open("rb") as src, temporary.open("xb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
                    if not hmac.compare_digest(_sha256_file(temporary), digest):
                        raise HeadlessMCPError("internal_error", "Imported media copy failed SHA-256 verification.")
                    if os.name == "nt":
                        os.rename(temporary, stored_path)
                    else:
                        os.link(temporary, stored_path, follow_symlinks=False)
                        temporary.unlink()
                except Exception:
                    temporary.unlink(missing_ok=True)
                    raise
        probe = self.probe(str(source))
        try:
            relative_path = stored_path.relative_to(session.path).as_posix()
        except ValueError:
            relative_path = str(stored_path)
        asset_id = existing_asset.get("asset_id") if existing_asset else str(uuid.uuid4())
        media_asset = MediaAsset(
            asset_id=str(asset_id),
            path=relative_path,
            relative_path=relative_path if not Path(relative_path).is_absolute() else source.name,
            filename=source.name,
            media_type=kind,
            extension=source.suffix.lower(),
            size_bytes=source_info.st_size,
            duration=probe.get("duration"),
            width=probe.get("width"),
            height=probe.get("height"),
            frame_rate=probe.get("frameRate"),
            has_audio=any(s.get("codecType") == "audio" for s in probe.get("streams", [])),
            has_video=any(s.get("codecType") == "video" for s in probe.get("streams", [])),
        )
        asset = media_asset.to_dict()
        asset.update({
            "sha256": digest,
            "original_path": str(source),
            "provenance": {
                "recorded": {"sourcePath": str(source), "originalFilename": source.name,
                             "importedAt": _now(), "sha256": digest},
                "supplied": provenance if isinstance(provenance, dict) else None,
            },
        })
        with self.projects._lock:
            if existing_asset is not None:
                # Upgrade a previously linked asset to a portable project-local copy.
                existing_asset.update(asset)
                asset = existing_asset
            else:
                session.document.setdefault("assets", []).append(asset)
            revision = self.projects.revisions.after_mutation(session.path, session.document)
        return {"createdId": asset["asset_id"], "asset": asset, "revision": revision, "alreadyImported": existing_asset is not None}


@dataclass
class HeadlessServices:
    projects: ProjectService
    workspace: WorkspaceService
    media: MediaService
    revisions: RevisionService
    logger: Any
    capabilities: list[str] = field(default_factory=list)


def build_services(*, roots: Iterable[str | Path] | None = None, logger: Any = None) -> HeadlessServices:
    import logging
    revision_service = RevisionService()
    workspace = WorkspaceService(roots if roots is not None else WorkspaceService.default_roots())
    projects = ProjectService(workspace, revision_service)
    media = MediaService(workspace, projects)
    return HeadlessServices(
        projects=projects, workspace=workspace, media=media, revisions=revision_service,
        logger=logger or logging.getLogger("hyperfame.headless_mcp"),
    )
