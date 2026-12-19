"""Import an AI-authored HyperFrames composition without an MCP server.

The same composer and CLI renderer used by existing MCP tools are reused. JSON
is an interchange format, not a shell script or a separate rendering engine.
Only import HTML/CSS/JavaScript from a trusted source.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys

from hyperfame.integrations.hyperframes.project_sync import WORKSPACE_DIRECTORY
from hyperfame.integrations.hyperframes.segments import discover_segments

MAX_BYTES = 2 * 1024 * 1024
REQUIRED = {"compositionId", "html", "start", "duration"}
OPTIONAL = {"css", "javascript"}


def _read_json(path: Path):
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("HyperFrames JSON exceeds 2 MiB.")
    return json.loads(data.decode("utf-8-sig"))


def _validate_blueprint(request) -> dict:
    if not isinstance(request, dict) or not REQUIRED <= request.keys():
        raise ValueError("JSON requires compositionId, html, start and duration.")
    if request.keys() - REQUIRED - OPTIONAL:
        raise ValueError("Unsupported HyperFrames JSON fields.")
    identifier = request["compositionId"]
    if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", identifier):
        raise ValueError("Invalid compositionId.")
    for field in ("html", "css", "javascript"):
        if not isinstance(request.get(field, ""), str):
            raise ValueError(f"{field} must be text.")
    for field in ("start", "duration"):
        value = request[field]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{field} must be a finite number.")
    if request["start"] < 0 or request["duration"] <= 0 or request["start"] + request["duration"] > 86400:
        raise ValueError("Invalid segment timing; use seconds within a 24-hour timeline.")
    source = request["html"]
    template = re.search(r"<template\b[^>]*>(.*?)</template\s*>", source, re.I | re.S)
    pattern = r'<div[^>]+id=["\']root["\'][^>]*data-composition-id=["\']' + re.escape(identifier) + r'["\']'
    if not template or not re.search(pattern, template.group(1), re.I):
        raise ValueError("HTML must contain a template wrapping div#root with the matching data-composition-id.")
    return request


def read_blueprint(path: Path) -> dict:
    """Retain the original single-composition API."""
    return _validate_blueprint(_read_json(path))


def read_batch(paths):
    """Read multiple files, single objects, arrays or {"segments": [...]}.

    Return validated requests and per-file/per-segment errors, without writing
    to the project. The same parsed objects can then be confirmed and imported.
    """
    requests, failures = [], []
    for path in paths:
        path = Path(path)
        try:
            payload = _read_json(path)
            if isinstance(payload, dict) and set(payload) == {"segments"}:
                payload = payload["segments"]
                if not isinstance(payload, list):
                    raise ValueError("segments must be an array.")
            items = payload if isinstance(payload, list) else [payload]
            if not items:
                raise ValueError("No compositions in this JSON file.")
        except (OSError, ValueError, TypeError) as exc:
            failures.append({"source": path.name, "error": str(exc)})
            continue
        for index, item in enumerate(items, 1):
            source = f"{path.name} [{index}]"
            try:
                requests.append((source, _validate_blueprint(item)))
            except (ValueError, TypeError, OverflowError) as exc:
                failures.append({"source": source, "error": str(exc)})
    return requests, failures


def import_blueprint(root: Path, document: dict, path: Path, *, settings=None):
    """Validate and mount a new composition; explicitly refuse replacing any existing one."""
    return _import_request(root, document, read_blueprint(path), settings=settings)


def _import_request(root: Path, document: dict, request: dict, *, settings=None):
    root = Path(root).resolve(strict=True)
    workspace = root / WORKSPACE_DIRECTORY
    folder = workspace / "compositions"
    # Don't write into an existing symlinked workspace or sidecar.
    for target in (workspace, folder, workspace / "index.html", workspace / "hyperfame-sync.json"):
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise ValueError("HyperFrames workspace must remain inside the selected project.")
    identifier = request["compositionId"]
    for suffix in (".html", ".js"):
        target = folder / (identifier + suffix)
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"Composition already exists: {identifier}")
    # Import lazily. These are the existing local composition functions; no
    # registration, connection, or MCP server is started.
    from hyperfame.modules.headless_engines.hyperframes import compose

    class ActiveProject:
        def get(self, path):
            if Path(path).resolve() != root:
                raise ValueError("Project path changed.")
            return {"path": str(root), "project": document}

    result = compose(
        str(root), identifier, request["html"],
        css=request.get("css", ""), javascript=request.get("javascript", ""),
        start=request["start"], duration=request["duration"],
        replace_existing=False, services={"projects": ActiveProject(), "settings": settings},
    )
    segment = next((s for s in discover_segments(root, document)
                    if s.composition_id == identifier), None)
    if segment is None or abs(segment.start - request["start"]) > 1e-6 or abs(segment.duration - request["duration"]) > 1e-6:
        raise RuntimeError("Imported composition timing could not be verified.")
    return result


def import_batch(root: Path, document: dict, requests, *, settings=None, failures=()):
    """Import valid entries independently; duplicates never overwrite existing segments."""
    imported, skipped, errors = [], [], list(failures)
    for source, request in requests:
        label = {"source": source, "compositionId": request["compositionId"]}
        try:
            result = _import_request(root, document, request, settings=settings)
            imported.append({**label, "result": result})
        except FileExistsError as exc:
            skipped.append({**label, "error": str(exc)})
        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
            errors.append({**label, "error": str(exc)})
    return {"success": not errors, "imported": imported, "skipped": skipped, "failed": errors}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--json", type=Path, required=True, nargs="+", help="One or more JSON files.")
    parser.add_argument("--trust-composition", action="store_true", help="Confirm trusted HTML/CSS/JS.")
    args = parser.parse_args(argv)
    if not args.trust_composition:
        parser.error("Review the composition and pass --trust-composition to import trusted code.")
    try:
        from hyperfame.core.project import load_project
        root, document = load_project(args.project)
        requests, failures = read_batch(args.json)
        result = import_batch(root, document, requests, failures=failures)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["success"] else 1
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
        print(json.dumps({"success": False, "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
