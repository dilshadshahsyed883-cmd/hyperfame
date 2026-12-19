from __future__ import annotations

import json
import re
import shutil
import threading
from collections import defaultdict
from pathlib import Path
from typing import Callable

SUPPORTED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
DEFAULT_OUTPUT_NAME = "Scanned_Images"
EXCLUDED_DIR_NAMES = {
    DEFAULT_OUTPUT_NAME.casefold(), "ratio_output", "ratio_studio_images", "scene_matched_images",
    "media_clips", "media_cache", "cache", "thumbnails", "exports", "__pycache__", ".git", ".venv",
}


def _keyword(folder_name: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(folder_name or ""))
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return value[:80] or "Images"


def _candidate_images(project: Path, output: Path):
    files = []
    for current, dirs, names in __import__("os").walk(project):
        current_path = Path(current)
        dirs[:] = sorted(
            [d for d in dirs if d.casefold() not in EXCLUDED_DIR_NAMES
             and not d.startswith(".") and (current_path / d).resolve() != output],
            key=str.casefold,
        )
        for name in sorted(names, key=str.casefold):
            path = current_path / name
            if path.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
                continue
            if path.is_file():
                files.append(path)
    return sorted(files, key=lambda p: str(p.relative_to(project)).casefold())


def scan_project_images(project_folder, output_folder=None, progress=None, cancel_event=None):
    """Copy project images to Scanned_Images, renamed by their parent-folder keyword.

    Original files and folders are never modified. Numbering is sequential per keyword
    and continues past existing output names. The output is flat by design, matching
    names such as ``NFL 1.jpg`` and ``Players 1.jpg``.
    """
    project = Path(project_folder).expanduser().resolve()
    if not project.is_dir():
        raise NotADirectoryError(f"Project folder not found: {project}")
    output = Path(output_folder).expanduser().resolve() if output_folder else project / DEFAULT_OUTPUT_NAME
    if output == project:
        raise ValueError("Scanner output must be a separate folder, not the project root.")
    output.mkdir(parents=True, exist_ok=True)

    candidates = _candidate_images(project, output)
    counters = defaultdict(int)
    # Continue numbering from prior runs; do not overwrite existing output files.
    for existing in output.iterdir():
        if not existing.is_file():
            continue
        match = re.match(r"^(.*?) (\d+)\.[^.]+$", existing.name)
        if match:
            counters[match.group(1).casefold()] = max(counters[match.group(1).casefold()], int(match.group(2)))

    report = {
        "project_folder": str(project), "output_folder": str(output),
        "discovered": len(candidates), "copied": 0, "skipped": 0,
        "failed": [], "images": [],
    }
    total = len(candidates)
    for index, source in enumerate(candidates, 1):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Project Scanner cancelled.")
        relative = source.relative_to(project)
        keyword = _keyword(source.parent.name if source.parent != project else project.name)
        key = keyword.casefold()
        counters[key] += 1
        target = output / f"{keyword} {counters[key]}{source.suffix.lower()}"
        # Protect against unusual pre-existing names and races.
        while target.exists():
            counters[key] += 1
            target = output / f"{keyword} {counters[key]}{source.suffix.lower()}"
        try:
            shutil.copy2(source, target)
            report["copied"] += 1
            report["images"].append({"source": str(source), "relative_source": str(relative),
                                     "keyword": keyword, "output": str(target), "status": "copied"})
        except Exception as exc:
            report["failed"].append({"source": str(source), "error": str(exc)})
        if progress:
            progress({"stage": "Project Scanner", "done": index, "total": total,
                      "source": str(source), "output": str(target)})

    manifest = output / "scanner_manifest.json"
    manifest.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    report["manifest"] = str(manifest)
    if progress:
        progress({"stage": "Project Scanner complete", "done": total, "total": total,
                  "output": str(output), "copied": report["copied"], "failed": len(report["failed"])})
    return report
