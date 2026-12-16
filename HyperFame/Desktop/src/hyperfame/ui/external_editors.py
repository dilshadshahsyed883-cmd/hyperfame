"""Create portable drafts and launch external video editors."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from hyperfame.core.timeline import TimelineDocument
from hyperfame.modules.c_builder.concat_bridge import export_concat_document


def _resolve_asset(root: Path, asset: dict[str, Any]) -> Path:
    raw_path = str(asset.get("path") or asset.get("relative_path") or "").strip()
    if not raw_path:
        raise FileNotFoundError(f"Media asset has no file path: {asset.get('filename') or asset.get('asset_id')}")
    source = Path(raw_path).expanduser()
    if not source.is_absolute():
        source = root / source
    source = source.resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Media file is missing: {source}")
    return source


def find_capcut_executable() -> Path | None:
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    program_files = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    candidates = [
        local / "CapCut" / "Apps" / "CapCut.exe",
        local / "Programs" / "CapCut" / "CapCut.exe",
        program_files / "CapCut" / "Apps" / "CapCut.exe",
        program_files / "CapCut" / "CapCut.exe",
    ]
    apps = local / "CapCut" / "Apps"
    if apps.is_dir():
        candidates.extend(sorted(apps.glob("*/CapCut.exe"), reverse=True))
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def find_scene_builder_executable() -> Path | None:
    home = Path.home()
    candidates = [
        home / "Documents" / "extensions" / "SceneBuilder-Windows-x64-dev" / "SceneBuilder.exe",
        home / "Documents" / "extensions" / "SceneBuilder" / "SceneBuilder.exe",
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "SceneBuilder" / "SceneBuilder.exe",
    ]
    for parent in (home / "Documents" / "extensions", home / "Desktop"):
        if parent.is_dir():
            candidates.extend(sorted(parent.glob("*/SceneBuilder.exe")))
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def create_capcut_draft(project_root: str | Path, project: dict[str, Any]) -> Path:
    """Create a CapCut draft from the active native timeline without changing source media."""
    root = Path(project_root).expanduser().resolve()
    timeline = TimelineDocument.from_dict(project.get("timeline") or {})
    if not timeline.clips:
        raise ValueError("The active project has no timeline clips to send to CapCut.")

    assets = {
        str(row.get("asset_id")): row
        for row in project.get("assets", [])
        if isinstance(row, dict) and row.get("asset_id")
    }
    draft = root / "CapCut_Draft"
    assets_dir = draft / "Assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    material_groups: dict[str, list[dict[str, Any]]] = {
        "videos": [],
        "photos": [],
        "audios": [],
    }
    material_ids: dict[str, str] = {}
    material_types: dict[str, str] = {}

    supported = {"video": "videos", "image": "photos", "photo": "photos", "audio": "audios"}
    for clip in sorted(timeline.clips, key=lambda item: (item.start, item.track_id)):
        asset = assets.get(clip.asset_id)
        if asset is None:
            continue
        media_type = str(asset.get("media_type") or clip.kind).casefold()
        group = supported.get(media_type)
        if group is None:
            continue
        if clip.asset_id in material_ids:
            continue

        source = _resolve_asset(root, asset)
        material_id = f"material_{len(material_ids) + 1}"
        destination = assets_dir / f"{len(material_ids) + 1:04d}_{source.name}"
        shutil.copy2(source, destination)
        duration = asset.get("duration")
        if duration is None:
            used = [
                item.source_in + item.duration * item.playback_rate
                for item in timeline.clips
                if item.asset_id == clip.asset_id
            ]
            duration = max(used, default=clip.duration)
        material_groups[group].append({
            "id": material_id,
            "type": "video" if group == "videos" else "photo" if group == "photos" else "audio",
            "path": str(destination.resolve()),
            "duration": float(duration),
        })
        material_ids[clip.asset_id] = material_id
        material_types[clip.asset_id] = "audio" if group == "audios" else "video"

    if not material_ids:
        raise ValueError("No supported video, image or audio clips were found on the active timeline.")

    tracks_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    track_order: list[tuple[str, str]] = []
    track_names = {track.track_id: track.name for track in timeline.tracks}
    for clip in sorted(timeline.clips, key=lambda item: (item.start, item.track_id)):
        material_id = material_ids.get(clip.asset_id)
        if not material_id:
            continue
        media_kind = material_types[clip.asset_id]
        key = (clip.track_id, media_kind)
        if key not in tracks_by_key:
            tracks_by_key[key] = []
            track_order.append(key)
        tracks_by_key[key].append({
            "id": f"segment_{clip.clip_id}",
            "material_id": material_id,
            "target_timerange": {
                "start": round(clip.start * 1_000_000),
                "duration": round(clip.duration * 1_000_000),
            },
            "source_timerange": {
                "start": round(clip.source_in * 1_000_000),
                "duration": round(clip.duration * clip.playback_rate * 1_000_000),
            },
            "speed": float(clip.playback_rate),
            "volume": float(clip.volume),
        })

    tracks = [
        {"type": kind, "name": track_names.get(track_id, track_id), "segments": tracks_by_key[(track_id, kind)]}
        for track_id, kind in track_order
    ]
    settings = project.get("settings") if isinstance(project.get("settings"), dict) else {}
    content = {
        "draft_version": "1.0",
        "draft_name": str(project.get("title") or root.name),
        "canvas_config": {
            "width": int(settings.get("width") or 1920),
            "height": int(settings.get("height") or 1080),
            "ratio": "original",
        },
        "materials": material_groups,
        "tracks": tracks,
    }
    (draft / "draft_content.json").write_text(
        json.dumps(content, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (draft / "draft_meta_info.json").write_text(
        json.dumps({
            "draft_name": content["draft_name"],
            "draft_fold_path": str(draft.resolve()),
            "draft_materials": len(material_ids),
        }, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return draft


def create_scene_builder_export(project_root: str | Path, project: dict[str, Any]) -> tuple[Path, Path]:
    """Export the active project to Scene Builder's native Concat JSON format."""
    root = Path(project_root).expanduser().resolve()
    export_dir = root / "Scene_Builder_Export"
    export_dir.mkdir(parents=True, exist_ok=True)
    concat_file = export_dir / "concat.json"
    export_concat_document(project, concat_file)
    return export_dir, concat_file


def launch_external_editor(executable: Path, target: Path) -> None:
    """Launch an editor with its target path as a positional argument."""
    subprocess.Popen(
        [str(executable), str(target)],
        cwd=str(executable.parent),
        close_fds=True,
    )


def launch_scene_builder(executable: Path, project_dir: Path) -> None:
    """Open a Concat project directory using the CLI's explicit --project option."""
    if not executable.is_file():
        raise FileNotFoundError(f"Scene Builder executable was not found: {executable}")
    if not project_dir.is_dir():
        raise FileNotFoundError(f"Scene Builder project directory was not found: {project_dir}")
    subprocess.Popen(
        [str(executable), "--project", str(project_dir)],
        cwd=str(executable.parent),
        close_fds=True,
    )

