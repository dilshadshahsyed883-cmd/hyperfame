"""Native local libraries for Scene Builder-compatible Headless production tools.

The libraries keep editing data in HyperFame's project model. They do not
create a second timeline or require the Scene Builder desktop application.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import struct
import tempfile
import time
import tomllib
import uuid
import wave
from copy import deepcopy
from pathlib import Path
from threading import RLock
from typing import Any

from hyperfame.core.settings import application_data_dir

from .engine import (
    HeadlessProductionError,
    _compound_clip_ids,
    _safe_number,
    _store_timeline,
    _timeline,
    project_revision,
)

_DATA = Path(__file__).with_name("data")
_FAMILIES = (
    "animation", "canvas", "transition", "effect", "particle", "caption",
    "adjustment", "typography", "font", "text-position", "text-motion",
    "text-highlight", "text-hierarchy", "text-decoration", "text-backdrop",
    "sfx", "overlay", "overlay-asset", "editing-template", "project-style",
)
_CAPTION_FILES = (
    "cuda-bold-highlight.toml",
    "cuda-cinematic-title.toml",
    "cuda-classic-subtitle.toml",
    "cuda-karaoke-highlight.toml",
    "cuda-minimal-clean.toml",
    "cuda-modern-accent.toml",
    "cuda-news-alert.toml",
    "cuda-preset-1-purple-word.toml",
    "cuda-preset-2-yellow-bar.toml",
)
_SYNTH_SFX = (
    {"id": "sfx.whoosh", "name": "Soft Whoosh", "category": "Transitions", "durationMs": 520, "voice": "whoosh", "gain": 0.26},
    {"id": "sfx.impact", "name": "Deep Impact", "category": "Impact", "durationMs": 780, "voice": "impact", "gain": 0.20},
    {"id": "sfx.click", "name": "Subtle Click", "category": "UI", "durationMs": 95, "voice": "click", "gain": 0.22},
    {"id": "sfx.pop", "name": "Soft Pop", "category": "Accent", "durationMs": 220, "voice": "pop", "gain": 0.25},
    {"id": "sfx.chime", "name": "Bright Chime", "category": "Accent", "durationMs": 920, "voice": "chime", "gain": 0.18},
    {"id": "sfx.riser", "name": "Short Riser", "category": "Transitions", "durationMs": 1500, "voice": "riser", "gain": 0.19},
)
_LOCK = RLock()


class ProductionLibraries:
    """Implements local preset, caption, overlay, and SFX libraries."""

    IMPLEMENTED = {
        "preset_catalogue", "smart_template_library", "caption_preset_library",
        "overlay_preset_library", "overlay_asset_prepare", "sfx_library",
        "caption_configure", "effects_list", "template_list", "template_instantiate",
    }

    def __init__(self, engine: Any):
        self.engine = engine
        self.root = application_data_dir() / "Libraries" / "SceneBuilder"
        self.root.mkdir(parents=True, exist_ok=True)

    def provider(self, name: str):
        if name not in self.IMPLEMENTED:
            return None
        return getattr(self, name)

    @staticmethod
    def _read_json(path: Path, default: Any):
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
                return deepcopy(default)
            value = json.loads(path.read_text(encoding="utf-8"))
            return value
        except (OSError, ValueError, json.JSONDecodeError):
            return deepcopy(default)

    @staticmethod
    def _write_json(path: Path, value: Any):
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if len(payload.encode("utf-8")) > 8 * 1024 * 1024:
            raise HeadlessProductionError("Library data exceeds the 8 MiB safety limit.")
        if path.exists() and (path.is_symlink() or not path.is_file()):
            raise HeadlessProductionError("Refusing to replace a linked or non-file library path.")
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    def _project_read(self, args: dict[str, Any], read):
        root, _ = self.engine._load(args.get("path", ""))
        with self.engine._lock(root):
            root, current = self.engine._load(root)
            self.engine._check_revision(root, current, str(args.get("expectedRevision", "")))
            return read(root, current, _timeline(current))

    def _project_change(self, args: dict[str, Any], change):
        root, before = self.engine._load(args.get("path", ""))
        with self.engine._lock(root):
            root, current = self.engine._load(root)
            self.engine._check_revision(root, current, str(args.get("expectedRevision", "")))
            after = deepcopy(current)
            timeline = _timeline(after)
            result = change(root, after, timeline)
            timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
            _store_timeline(after, timeline)
            timeline.validate()
            revision = self.engine._commit(root, current, after)
            return {"success": True, "revision": revision, "result": result}

    def _caption_builtins(self):
        rows = []
        for filename in _CAPTION_FILES:
            path = _DATA / "captions" / filename
            try:
                raw = tomllib.loads(path.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError) as exc:
                raise HeadlessProductionError(f"Caption preset data is unavailable: {filename}") from exc
            style = raw.get("style", {})
            rows.append({
                "id": raw["id"], "name": raw["name"], "family": "caption",
                "tool": "caption_configure", "custom": False, "style": style,
            })
        return rows

    def _sfx_rows(self):
        rows = [{**row, "availability": "generated"} for row in _SYNTH_SFX]
        manifest_path = _DATA / "sfx_manifest.json"
        manifest = self._read_json(manifest_path, [])
        if isinstance(manifest, list):
            for row in manifest:
                if isinstance(row, dict) and isinstance(row.get("id"), str):
                    rows.append({
                        "id": row["id"], "name": row.get("name", row["id"]),
                        "category": row.get("app_category", row.get("category", "Other")),
                        "durationMs": round(float(row.get("duration", 0)) * 1000),
                        "license": row.get("license", "See upstream license record"),
                        "wav": row.get("wav"),
                        "wavSha256": row.get("wav_sha256"),
                        "availability": "bundled" if row.get("wav") and (_DATA / "sfx-wav" / row["wav"]).is_file() else "catalogued-source-audio-not-bundled",
                    })
        return rows

    @staticmethod
    def _template_document(bundle: Path):
        manifest = bundle / "template.json"
        if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 64 * 1024 * 1024:
            raise HeadlessProductionError("Template bundle has no safe template.json manifest.")
        try:
            document = json.loads(manifest.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HeadlessProductionError(f"Unable to read template manifest: {exc}") from exc
        if not isinstance(document, dict) or document.get("concat") != "0.1.0" or document.get("version") != 1:
            raise HeadlessProductionError("Only native Concat template.json version 1 bundles are supported.")
        media = document.get("media", [])
        if not isinstance(media, list) or len(media) > 10000:
            raise HeadlessProductionError("Template media inventory is invalid or too large.")
        timelines = document.get("timelines")
        active_id = document.get("activeTimelineId")
        active = next((row for row in timelines if isinstance(row, dict) and row.get("id") == active_id), None) if isinstance(timelines, list) else None
        if active is None and isinstance(timelines, list):
            active = next((row for row in timelines if isinstance(row, dict)), None)
        active = active or {"video": document.get("video", {}), "clips": document.get("clips", [])}
        clips = active.get("clips", []) if isinstance(active, dict) else []
        if not isinstance(clips, list):
            raise HeadlessProductionError("Template timeline clips must be an array.")
        slots = []
        for item in media:
            if not isinstance(item, dict) or item.get("placeholder") is not True:
                continue
            media_id = item.get("id")
            if not isinstance(media_id, str) or not media_id:
                raise HeadlessProductionError("Every template placeholder must have a stable media ID.")
            uses = [row for row in clips if isinstance(row, dict) and row.get("mediaId") == media_id]
            slots.append({
                "mediaId": media_id,
                "name": str(item.get("name") or media_id),
                "kind": str(item.get("kind") or "video"),
                "seconds": round(sum(float(row.get("duration") or 0) for row in uses), 6),
                "_first": min((float(row.get("start") or 0) for row in uses), default=float("inf")),
            })
        slots.sort(key=lambda row: (row.pop("_first"), row["mediaId"]))
        video = active.get("video") or document.get("video") or {}
        if not isinstance(video, dict):
            video = {}
        width = int(video.get("width") or 1920)
        height = int(video.get("height") or 1080)
        rate_num = int(video.get("rateNum") or 30)
        rate_den = int(video.get("rateDen") or 1)
        if min(width, height, rate_num, rate_den) <= 0 or max(width, height) > 16384:
            raise HeadlessProductionError("Template output dimensions or frame rate are invalid.")
        return document, active, slots, {
            "width": width, "height": height, "rateNum": rate_num, "rateDen": rate_den,
        }

    def template_list(self, args: dict[str, Any]):
        root = self.root.parent.parent / "Templates"
        root.mkdir(parents=True, exist_ok=True)
        rows = []
        for bundle in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
            if bundle.is_symlink() or not bundle.is_dir():
                continue
            try:
                document, active, slots, video = self._template_document(bundle)
            except HeadlessProductionError:
                continue
            rows.append({
                "path": str(bundle.resolve()),
                "name": str(document.get("name") or bundle.name),
                "width": video["width"], "height": video["height"],
                "rateNum": video["rateNum"], "rateDen": video["rateDen"],
                "slots": slots, "hasPoster": (bundle / "poster.jpg").is_file(),
            })
        return {"templates": rows, "total": len(rows), "libraryPath": str(root.resolve()),
                "format": "native-concat-template-v1", "catalogueComplete": True}

    def template_instantiate(self, args: dict[str, Any]):
        from hyperfame.core.project import create_project, save_project
        from hyperfame.modules.c_builder.concat_bridge import import_concat_document

        library = (self.root.parent.parent / "Templates").resolve()
        library.mkdir(parents=True, exist_ok=True)
        raw_template = str(args.get("template", "")).strip()
        if not raw_template:
            raise HeadlessProductionError("template is required.")
        candidate = Path(raw_template).expanduser()
        if not candidate.is_absolute():
            candidate = library / candidate
        if candidate.is_symlink():
            raise HeadlessProductionError("Template bundles cannot be symbolic links.")
        bundle = candidate.resolve()
        try:
            bundle.relative_to(library)
        except ValueError as exc:
            raise HeadlessProductionError("Template must be inside HyperFame's Templates library.") from exc
        if not bundle.is_dir():
            raise HeadlessProductionError("Template bundle was not found.")
        document, active, slots, video = self._template_document(bundle)
        fills = args.get("fills", [])
        if not isinstance(fills, list) or len(fills) > 1000:
            raise HeadlessProductionError("fills must be an array of slot file assignments.")
        slot_by_id = {slot["mediaId"]: slot for slot in slots}
        fill_by_id = {}
        for fill in fills:
            if not isinstance(fill, dict):
                raise HeadlessProductionError("Every template fill must be an object.")
            media_id = fill.get("mediaId")
            file_value = fill.get("file")
            if not isinstance(media_id, str) or media_id not in slot_by_id:
                raise HeadlessProductionError(f"Unknown template slot: {media_id}")
            if media_id in fill_by_id:
                raise HeadlessProductionError(f"Template slot is filled more than once: {media_id}")
            if not isinstance(file_value, str) or not file_value.strip():
                raise HeadlessProductionError(f"Template slot {media_id} requires a file path.")
            source = Path(file_value).expanduser()
            if source.is_symlink():
                raise HeadlessProductionError("Template fill files cannot be symbolic links.")
            source = source.resolve()
            if not source.is_file():
                raise HeadlessProductionError(f"Template fill file does not exist: {file_value}")
            fill_by_id[media_id] = source
        missing = sorted(set(slot_by_id) - set(fill_by_id))
        if missing:
            raise HeadlessProductionError(f"Template has {len(missing)} unfilled slot(s): {', '.join(missing[:10])}")
        unknown = sorted(set(fill_by_id) - set(slot_by_id))
        if unknown:
            raise HeadlessProductionError(f"Unknown template slot(s): {', '.join(unknown)}")

        location = Path(str(args.get("location", "")).strip()).expanduser()
        if not str(args.get("location", "")).strip():
            raise HeadlessProductionError("location is required.")
        location = location.resolve()
        name = str(args.get("name", "")).strip()
        if not name or len(name) > 120 or name in {".", ".."} or Path(name).name != name or any(ch in name for ch in '<>:"/\\|?*'):
            raise HeadlessProductionError("name must be a safe project-folder name of 1–120 characters.")
        location.mkdir(parents=True, exist_ok=True)
        target = location / name
        if target.exists() or target.is_symlink():
            raise HeadlessProductionError(f"Project destination already exists: {target}")
        created = False
        try:
            target.mkdir(parents=False, exist_ok=False)
            created = True
            assets_source = bundle / "assets"
            if assets_source.exists():
                if assets_source.is_symlink() or not assets_source.is_dir():
                    raise HeadlessProductionError("Template assets path is not a safe directory.")
                for child in assets_source.rglob("*"):
                    if child.is_symlink():
                        raise HeadlessProductionError("Template assets cannot contain symbolic links.")
                shutil.copytree(assets_source, target / "assets")
            for section in ("media", "fonts"):
                rows = document.get(section, [])
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    raw_path = row.get("path")
                    if not isinstance(raw_path, str) or not raw_path:
                        if row.get("placeholder") is True:
                            continue
                        raise HeadlessProductionError(f"Template {section} item has no portable path.")
                    source_path = Path(raw_path)
                    raw_candidate = source_path if source_path.is_absolute() else bundle / source_path
                    if raw_candidate.is_symlink():
                        raise HeadlessProductionError("Template media and font files cannot be symbolic links.")
                    resolved_source = raw_candidate.resolve()
                    try:
                        relative = resolved_source.relative_to(bundle)
                    except ValueError as exc:
                        raise HeadlessProductionError("Template references media outside its bundle.") from exc
                    if not resolved_source.is_file() or resolved_source.is_symlink():
                        raise HeadlessProductionError(f"Template asset is missing or unsafe: {raw_path}")
                    destination = target / relative
                    if not destination.exists():
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(resolved_source, destination)
                    row["path"] = str(destination)
            poster = bundle / "poster.jpg"
            if poster.is_file() and not poster.is_symlink():
                cache = target / "cache"
                cache.mkdir(exist_ok=True)
                shutil.copy2(poster, cache / "preview.jpg")
            media_rows = document.get("media", [])
            for row in media_rows:
                if not isinstance(row, dict) or row.get("placeholder") is not True:
                    continue
                media_id = row["id"]
                source = fill_by_id[media_id]
                destination = target / "media" / f"{uuid.uuid4().hex[:12]}-{source.name}"
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                row["path"] = str(destination)
                row["name"] = source.name
                row["placeholder"] = False
            original_template_name = str(document.get("name") or bundle.name)
            document["name"] = name
            manifest_copy = target / "concat.json"
            manifest_copy.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
            fps = video["rateNum"] / video["rateDen"]
            project = create_project(target, name, width=video["width"], height=video["height"], fps=fps)
            project, assets = import_concat_document(manifest_copy, target, project)
            project["title"] = name
            project.setdefault("metadata", {})["template_instance"] = {
                "template": str(bundle), "templateName": original_template_name,
                "slotCount": len(slots), "sourceFormat": "native-concat-template-v1",
            }
            save_project(target, project)
            return {
                "success": True, "path": str(target), "name": name,
                "projectId": project["project_id"], "assetCount": len(assets),
                "slotCount": len(slots), "clipCount": len(project["timeline"]["clips"]),
                "timeline": project["timeline"], "renderStarted": False,
            }
        except Exception:
            if created:
                shutil.rmtree(target, ignore_errors=True)
            raise

    def effects_list(self, args: dict[str, Any]):
        """Read the imported native effect package metadata; never claims GPU verification."""
        requested_kind = args.get("kind")
        valid_kinds = {"effect", "filter", "audio", "transition", "generator"}
        if requested_kind is not None and requested_kind not in valid_kinds:
            raise HeadlessProductionError(f"Unknown effect kind: {requested_kind}")
        query = str(args.get("query", "")).strip().casefold()
        category = str(args.get("category", "")).strip().casefold()
        rows = []
        manifest_count = 0
        for manifest_path in sorted((_DATA / "effects").glob("*.toml")):
            if manifest_path.is_symlink() or not manifest_path.is_file():
                continue
            try:
                manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
                meta = manifest["effect"]
            except (OSError, KeyError, tomllib.TOMLDecodeError) as exc:
                raise HeadlessProductionError(f"Invalid imported effect manifest: {manifest_path.name}") from exc
            params = []
            for item in manifest.get("param", []):
                param = {
                    "key": item["key"],
                    "label": item.get("label", item["key"]),
                    "min": item.get("min", 0),
                    "max": item.get("max", 1),
                    "default": item.get("default", 0),
                }
                for key in ("unit", "step", "type", "group", "animate", "values", "labels"):
                    if key in item:
                        param[key] = item[key]
                params.append(param)
            rows.append({
                "id": meta["id"], "name": meta["name"], "kind": meta["kind"],
                "category": meta.get("category", ""), "shelves": meta.get("shelves", []),
                "order": meta.get("order", 0), "description": meta.get("description", ""),
                "aliases": meta.get("aliases", []), "intensity": meta.get("intensity"),
                "params": params, "source": "upstream-effect.toml",
            })
            manifest_count += 1
        catalogue_count = 0
        existing_ids = {row["id"] for row in rows}
        catalogue_dir = _DATA / "effect_catalogue"
        for batch_path in sorted(catalogue_dir.glob("batch-*.json")):
            if batch_path.is_symlink() or not batch_path.is_file():
                continue
            batch_rows = self._read_json(batch_path, None)
            if not isinstance(batch_rows, list):
                raise HeadlessProductionError(
                    f"Invalid normalized effect catalogue batch: {batch_path.name}"
                )
            for raw in batch_rows:
                if not isinstance(raw, dict):
                    raise HeadlessProductionError(
                        f"Invalid effect record in catalogue batch: {batch_path.name}"
                    )
                effect_id = str(raw.get("id", "")).strip()
                kind = raw.get("kind")
                if not effect_id or kind not in valid_kinds:
                    raise HeadlessProductionError(
                        f"Invalid effect identity in catalogue batch: {batch_path.name}"
                    )
                if effect_id in existing_ids:
                    continue
                params = []
                for item in raw.get("params", []):
                    if not isinstance(item, dict) or not item.get("key"):
                        continue
                    param = {
                        "key": str(item["key"]),
                        "label": str(item.get("label") or item["key"]),
                        "min": item.get("min", 0),
                        "max": item.get("max", 1),
                        "default": item.get("default", 0),
                    }
                    for key in ("unit", "step", "type", "group", "animate", "values", "labels"):
                        if key in item:
                            param[key] = item[key]
                    params.append(param)
                shelves = raw.get("shelves", [])
                aliases = raw.get("aliases", [])
                rows.append({
                    "id": effect_id,
                    "name": str(raw.get("name") or effect_id),
                    "kind": kind,
                    "category": str(raw.get("category") or ""),
                    "shelves": shelves if isinstance(shelves, list) else [],
                    "order": int(raw.get("order", 0)),
                    "description": str(raw.get("description") or ""),
                    "aliases": aliases if isinstance(aliases, list) else [],
                    "intensity": raw.get("intensity"),
                    "params": params,
                    "source": "upstream-effect-catalogue",
                })
                existing_ids.add(effect_id)
                catalogue_count += 1

        imported_effect_count = manifest_count + catalogue_count
        lut_path = _DATA / "cinematic_luts.json"
        lut_rows = self._read_json(lut_path, [])
        if isinstance(lut_rows, list):
            for row in lut_rows:
                if isinstance(row, dict) and row.get("id") and row.get("kind") in valid_kinds:
                    rows.append({**row, "source": "upstream-cinematic-lut"})
        rows.sort(key=lambda row: (int(row.get("order", 0)), str(row.get("name", "")).casefold()))
        if requested_kind:
            rows = [row for row in rows if row["kind"] == requested_kind]
        if category:
            rows = [row for row in rows if category == str(row.get("category", "")).casefold()
                    or category in [str(v).casefold() for v in row.get("shelves", [])]]
        if query:
            rows = [row for row in rows if query in row["id"].casefold()
                    or query in row["name"].casefold()
                    or query in str(row.get("description", "")).casefold()]
        offset = max(0, int(args.get("offset", 0)))
        limit = min(100, max(1, int(args.get("limit", 50))))
        page = rows[offset:offset + limit]
        return {
            "items": page, "total": len(rows), "offset": offset,
            "nextOffset": offset + len(page) if offset + len(page) < len(rows) else None,
            "catalogueComplete": imported_effect_count >= 201,
            "importedEffectManifests": imported_effect_count,
            "upstreamEffectManifestCount": 201,
            "cinematicLutCount": len(lut_rows) if isinstance(lut_rows, list) else 0,
            "gpuVerified": False,
        }

    def preset_catalogue(self, args: dict[str, Any]):
        self.engine._load(args.get("path", ""))
        family = str(args.get("family", ""))
        if family not in _FAMILIES:
            raise HeadlessProductionError(f"Unknown preset family: {family}")
        include = args.get("includeSettings", False) is True
        if family == "caption":
            rows = self._caption_builtins()
            custom = self._read_json(self.root / "caption-presets.json", [])
            if isinstance(custom, list):
                for item in custom:
                    if isinstance(item, dict):
                        row = {"id": item.get("id"), "name": item.get("name"),
                               "family": "caption", "tool": "caption_preset_library",
                               "custom": True}
                        if include:
                            row["settings"] = item
                        rows.append(row)
            if not include:
                rows = [{k: v for k, v in row.items() if k != "style"} for row in rows]
        elif family == "overlay-asset":
            rows = self._read_json(_DATA / "overlay_assets.json", [])
            if not isinstance(rows, list):
                rows = []
            rows = [{**row,
                     "availability": "bundled" if (_DATA / "overlay-png" / f"{row.get('id')}.png").is_file() else "missing",
                     "availabilityReason": "Included CC0 PNG" if (_DATA / "overlay-png" / f"{row.get('id')}.png").is_file() else "Catalogue metadata imported; PNG not bundled yet"}
                    for row in rows]
            if args.get("availability"):
                rows = [row for row in rows if row.get("availability") == args["availability"]]
            if args.get("collection"):
                collection = str(args["collection"]).removeprefix("collection:")
                collections = self._read_json(self.root / "overlay-library.json", {}).get("collections", {})
                ids = collections.get(collection, []) if isinstance(collections, dict) else []
                rows = [r for r in rows if f"png:{r.get('id')}" in ids]
        elif family == "sfx":
            rows = self._sfx_rows()
            favourites = set(self._read_json(self.root / "sfx-favourites.json", []))
            for row in rows:
                row["favorite"] = row["id"] in favourites
        elif family == "editing-template":
            rows = self._read_json(_DATA / "editing_recipes.json", [])
            if isinstance(rows, list):
                rows = [{"id": r.get("name"), "name": r.get("name"), "family": family,
                         "custom": False, "operationCount": len(r.get("operations", [])),
                         **({"recipe": r} if include else {})}
                        for r in rows if isinstance(r, dict)]
            else:
                rows = []
            custom = self._read_json(self.root / "smart-templates-v1.json", {}).get("templates", {})
            if isinstance(custom, dict):
                for key, recipe in custom.items():
                    rows.append({"id": key, "name": key, "family": family, "custom": True,
                                 "operationCount": len(recipe.get("operations", [])),
                                 **({"recipe": recipe} if include else {})})
        elif family == "overlay":
            library = self._read_json(self.root / "overlay-library.json", {})
            templates = library.get("templates", {}) if isinstance(library, dict) else {}
            rows = [{"id": key, "name": value.get("name", key), "family": family,
                     "custom": True, "favorite": bool(value.get("favorite")),
                     "tags": value.get("tags", [])}
                    for key, value in templates.items()] if isinstance(templates, dict) else []
        elif family == "project-style":
            library = self._read_json(self.root / "smart-templates-v1.json", {})
            styles = library.get("styles", {}) if isinstance(library, dict) else {}
            rows = [{"id": key, "name": key, "family": family, "custom": True}
                    for key in styles] if isinstance(styles, dict) else []
        else:
            rows = []
        query = str(args.get("query", "")).strip().casefold()
        if query:
            rows = [r for r in rows if query in str(r.get("name", "")).casefold()
                    or query in str(r.get("id", "")).casefold()
                    or query in " ".join(str(x) for x in r.get("tags", [])).casefold()]
        offset = max(0, int(args.get("offset", 0)))
        limit = min(100, max(1, int(args.get("limit", 50))))
        page = rows[offset:offset + limit]
        return {"family": family, "items": page, "total": len(rows),
                "offset": offset, "nextOffset": offset + len(page) if offset + len(page) < len(rows) else None,
                "settingsIncluded": include,
                "catalogueComplete": family in {"caption", "overlay-asset", "sfx", "editing-template", "overlay", "project-style"},
                "gpuVerified": False}

    def smart_template_library(self, args: dict[str, Any]):
        mode = str(args.get("mode", ""))
        if args.get("confirm") is not True:
            raise HeadlessProductionError("confirm:true is required for editing-template library changes.")
        self._project_read(args, lambda root, project, timeline: True)
        path = self.root / "smart-templates-v1.json"
        with _LOCK:
            library = self._read_json(path, {"templates": {}, "styles": {}, "favourites": []})
            templates = library.setdefault("templates", {})
            styles = library.setdefault("styles", {})
            favourites = library.setdefault("favourites", [])
            target = styles if mode.startswith("style_") else templates
            action = mode.removeprefix("style_")
            item_id = str(args.get("id", ""))
            name = str(args.get("name", "")).strip()
            if action in {"save", "update"}:
                if action == "save":
                    if not name or len(name) > 128 or name in target:
                        raise HeadlessProductionError("A unique template name of 1–128 characters is required.")
                    item_id = name
                elif item_id not in target:
                    raise HeadlessProductionError("Only an existing custom template can be updated.")
                if mode.startswith("style_"):
                    def snapshot(root, project, timeline):
                        current = deepcopy(project.get("metadata", {}).get("project_style", {}))
                        current.setdefault("project", {
                            "width": project.get("settings", {}).get("width"),
                            "height": project.get("settings", {}).get("height"),
                            "fps": project.get("settings", {}).get("fps"),
                        })
                        return current
                    recipe = self._project_read(args, snapshot)
                else:
                    recipe = deepcopy(args.get("recipe", {}))
                    if not isinstance(recipe, dict) or not isinstance(recipe.get("operations"), list) or not recipe["operations"]:
                        raise HeadlessProductionError("A template recipe requires a non-empty operations array.")
                    if len(recipe["operations"]) > 1024:
                        raise HeadlessProductionError("Template recipe exceeds the operation limit.")
                    root, project = self.engine._load(args.get("path", ""))
                    revision = self.engine._revision(root, project)
                    if revision != str(args.get("expectedRevision", "")):
                        raise HeadlessProductionError(f"Revision conflict. Current revision is {revision}.", "conflict")
                    self.engine._batch({"path": str(root), "expectedRevision": revision,
                                        "dryRun": True, "operations": recipe["operations"]})
                    recipe["version"] = 1
                    recipe["name"] = item_id
                target[item_id] = recipe
            elif action == "rename":
                if item_id not in target or not name or len(name) > 128 or name in target:
                    raise HeadlessProductionError("Invalid custom template rename.")
                target[name] = target.pop(item_id)
                target[name]["name"] = name
                favourites[:] = [name if value == item_id else value for value in favourites]
                item_id = name
            elif action == "delete":
                if item_id not in target:
                    raise HeadlessProductionError("Unknown custom template.")
                del target[item_id]
                favourites[:] = [value for value in favourites if value != item_id]
            elif action == "favorite":
                if item_id not in target and not any(r.get("name") == item_id for r in self._read_json(_DATA / "editing_recipes.json", [])):
                    raise HeadlessProductionError("Unknown editing template.")
                starred = args.get("favorite", item_id not in favourites)
                if type(starred) is not bool:
                    raise HeadlessProductionError("favorite must be boolean.")
                favourites[:] = [value for value in favourites if value != item_id]
                if starred:
                    favourites.append(item_id)
            elif action == "apply":
                item_id = item_id or name
                if item_id not in target:
                    raise HeadlessProductionError("Unknown custom template.")
                recipe = deepcopy(target[item_id])
                if mode.startswith("style_"):
                    def apply_style(root, project, timeline):
                        project.setdefault("metadata", {})["project_style"] = recipe
                        return {"id": item_id, "style": recipe}
                    return self._project_change(args, apply_style)
                root, project = self.engine._load(args.get("path", ""))
                batch = self.engine._batch({"path": str(root), "expectedRevision": self.engine._revision(root, project),
                                            "dryRun": True, "operations": recipe["operations"]})
                return {"id": item_id, "recipe": recipe, "batch": batch,
                        "projectChanged": False, "gpuVerified": False}
            else:
                raise HeadlessProductionError(f"Unsupported editing-template mode: {mode}")
            self._write_json(path, library)
        return {"id": item_id, "mode": mode, "saved": True, "projectChanged": False}

    def caption_preset_library(self, args: dict[str, Any]):
        mode = str(args.get("mode", ""))
        if args.get("confirm") is not True:
            raise HeadlessProductionError("confirm:true is required for caption preset library changes.")
        path = self.root / "caption-presets.json"
        with _LOCK:
            presets = self._read_json(path, [])
            if not isinstance(presets, list):
                presets = []
        if mode in {"save", "update"}:
            def capture(root, project, timeline):
                source_id = str(args.get("sourceClipId", ""))
                source = next((clip for clip in timeline.clips if clip.clip_id == source_id), None)
                if source is None or source.kind != "text":
                    raise HeadlessProductionError("sourceClipId must identify an editable text/caption clip.")
                style = deepcopy(source.properties.get("style", {}))
                if not isinstance(style, dict):
                    raise HeadlessProductionError("Source clip style is malformed.")
                style.pop("content", None)
                record = {
                    "id": str(args.get("id") or f"caption.custom-{uuid.uuid4().hex[:16]}"),
                    "name": str(args.get("name", "")).strip(),
                    "style": style,
                    "transform": deepcopy(source.properties.get("transform", {})),
                    "keyframes": deepcopy(source.properties.get("keyframes", {})),
                    "wordGroup": deepcopy(args.get("wordGroup")),
                }
                if not record["name"] or len(record["name"]) > 80:
                    raise HeadlessProductionError("Caption preset name must contain 1–80 characters.")
                if mode == "update":
                    old = next((p for p in presets if p.get("id") == record["id"]), None)
                    if old is None:
                        raise HeadlessProductionError("Unknown custom caption preset.")
                if any(p.get("id") != record["id"] and p.get("name", "").casefold() == record["name"].casefold() for p in presets):
                    raise HeadlessProductionError("Caption preset name already exists.")
                return record
            record = self._project_read(args, capture)
            with _LOCK:
                presets = self._read_json(path, [])
                if mode == "update":
                    presets = [record if p.get("id") == record["id"] else p for p in presets]
                else:
                    if any(p.get("id") == record["id"] for p in presets):
                        raise HeadlessProductionError("Caption preset ID collision.")
                    presets.append(record)
                self._write_json(path, presets)
            return {"preset": record, "mode": mode, "saved": True, "projectChanged": False}
        if mode in {"rename", "delete"}:
            with _LOCK:
                presets = self._read_json(path, [])
                record = next((p for p in presets if p.get("id") == args.get("id")), None)
                if record is None:
                    raise HeadlessProductionError("Unknown custom caption preset.")
                if mode == "rename":
                    new_name = str(args.get("name", "")).strip()
                    if not new_name or len(new_name) > 80:
                        raise HeadlessProductionError("Caption preset name must contain 1–80 characters.")
                    if any(p.get("id") != record["id"] and p.get("name", "").casefold() == new_name.casefold() for p in presets):
                        raise HeadlessProductionError("Caption preset name already exists.")
                    record["name"] = new_name
                else:
                    presets.remove(record)
                self._write_json(path, presets)
                return {"id": record["id"], "mode": mode, "saved": True, "projectChanged": False}
        if mode == "apply":
            preset_id = str(args.get("id", ""))
            builtins = self._caption_builtins()
            record = next((p for p in presets if p.get("id") == preset_id), None)
            builtin = next((p for p in builtins if p.get("id") == preset_id), None)
            if record is None and builtin is None:
                raise HeadlessProductionError("Unknown caption preset.")
            style = deepcopy(record.get("style", {}) if record else builtin.get("style", {}))
            transform = deepcopy(record.get("transform", {}) if record else {})
            keyframes = deepcopy(record.get("keyframes", {}) if record else {})
            ids = args.get("clipIds", [])
            if not isinstance(ids, list) or not ids:
                raise HeadlessProductionError("apply requires clipIds.")
            def apply(root, project, timeline):
                changed = []
                for clip_id in ids:
                    clip = next((c for c in timeline.clips if c.clip_id == clip_id), None)
                    if clip is None or clip.kind != "text":
                        raise HeadlessProductionError(f"Caption target is not an editable text clip: {clip_id}")
                    current_style = deepcopy(clip.properties.get("style", {}))
                    content = current_style.get("content", clip.properties.get("text", clip.label))
                    current_style.update(style)
                    current_style["content"] = content
                    clip.properties["style"] = current_style
                    if transform:
                        clip.properties["transform"] = deepcopy(transform)
                    if keyframes:
                        clip.properties["keyframes"] = deepcopy(keyframes)
                    native = clip.properties.setdefault("concat_native_clip", {})
                    native_text = native.setdefault("text", {})
                    native_text.update({k: v for k, v in style.items() if k != "content"})
                    native_text["content"] = content
                    changed.append(clip_id)
                return {"presetId": preset_id, "clipIds": changed, "applied": len(changed)}
            return self._project_change(args, apply)
        raise HeadlessProductionError(f"Unsupported caption preset mode: {mode}")

    def caption_configure(self, args: dict[str, Any]):
        preset_id = str(args.get("presetId", ""))
        builtins = self._caption_builtins()
        preset = next((row for row in builtins if row["id"] == preset_id), None)
        custom = self._read_json(self.root / "caption-presets.json", [])
        if preset is None and isinstance(custom, list):
            preset = next((row for row in custom if row.get("id") == preset_id), None)
        if preset is None:
            raise HeadlessProductionError(f"Unknown caption preset: {preset_id}")
        style = deepcopy(preset.get("style", {}))
        for key in ("fontSizePx", "lineSpacing", "maxLines", "wordSpacingPx"):
            if key in args:
                style[key] = args[key]
        word_group = args.get("wordGroup")
        if word_group is not None:
            if not isinstance(word_group, dict) or set(word_group) != {"min", "max"}:
                raise HeadlessProductionError("wordGroup requires min and max.")
            low, high = word_group["min"], word_group["max"]
            if type(low) is not int or type(high) is not int or not 1 <= low <= high <= 20:
                raise HeadlessProductionError("wordGroup must satisfy 1 <= min <= max <= 20.")
        def apply(root, project, timeline):
            changed = []
            for clip in timeline.clips:
                if clip.kind != "text" or not clip.properties.get("caption"):
                    continue
                current = deepcopy(clip.properties.get("style", {}))
                content = current.get("content", clip.properties.get("text", clip.label))
                current.update(style)
                current["content"] = content
                clip.properties["style"] = current
                native = clip.properties.setdefault("concat_native_clip", {})
                native_text = native.setdefault("text", {})
                native_text.update({k: v for k, v in style.items() if k != "content"})
                native_text["content"] = content
                changed.append(clip.clip_id)
            project.setdefault("metadata", {})["caption_preset"] = {
                "presetId": preset_id, "style": style, "wordGroup": word_group,
            }
            return {"presetId": preset_id, "updatedCaptionClips": changed,
                    "wordGroup": word_group, "applied": len(changed)}
        return self._project_change(args, apply)

    def overlay_preset_library(self, args: dict[str, Any]):
        mode = str(args.get("mode", ""))
        if args.get("confirm") is not True:
            raise HeadlessProductionError("confirm:true is required for overlay library changes.")
        self._project_read(args, lambda root, project, timeline: True)
        path = self.root / "overlay-library.json"
        with _LOCK:
            library = self._read_json(path, {"templates": {}, "collections": {}})
        templates = library.setdefault("templates", {})
        collections = library.setdefault("collections", {})
        if mode.startswith("collection_"):
            collection_mode = mode.removeprefix("collection_")
            name = str(args.get("name", "")).strip()
            item_id = str(args.get("id", "")).strip()
            if collection_mode == "create":
                if not name or name in collections:
                    raise HeadlessProductionError("A unique collection name is required.")
                collections[name] = []
            elif collection_mode == "add":
                if item_id not in collections:
                    raise HeadlessProductionError("Unknown overlay collection.")
                asset_id = str(args.get("assetId", ""))
                if not asset_id or len(asset_id) > 128:
                    raise HeadlessProductionError("A valid assetId is required.")
                if asset_id not in collections[item_id]:
                    collections[item_id].append(asset_id)
            elif collection_mode == "remove":
                if item_id not in collections:
                    raise HeadlessProductionError("Unknown overlay collection.")
                asset_id = str(args.get("assetId", ""))
                collections[item_id] = [value for value in collections[item_id] if value != asset_id]
            elif collection_mode == "rename":
                new_name = name
                if item_id not in collections or not new_name or new_name in collections:
                    raise HeadlessProductionError("Invalid overlay collection rename.")
                collections[new_name] = collections.pop(item_id)
            elif collection_mode == "delete":
                if item_id not in collections:
                    raise HeadlessProductionError("Unknown overlay collection.")
                del collections[item_id]
            else:
                raise HeadlessProductionError(f"Unsupported collection mode: {mode}")
            with _LOCK:
                self._write_json(path, library)
            return {"mode": mode, "saved": True, "collections": collections}
        item_id = str(args.get("id", ""))
        if mode in {"save", "update"}:
            def capture(root, project, timeline):
                group_id = str(args.get("groupId", ""))
                if not group_id:
                    raise HeadlessProductionError("groupId is required to capture an overlay preset.")
                if args.get("typography") is True:
                    clips = [next((c for c in timeline.clips if c.clip_id == group_id), None)]
                    if clips[0] is None or clips[0].kind != "text":
                        raise HeadlessProductionError("Typography capture requires an exact standalone text clip ID.")
                else:
                    clip_ids = _compound_clip_ids(project, group_id)
                    clips = [next((c for c in timeline.clips if c.clip_id == clip_id), None) for clip_id in clip_ids]
                    if any(clip is None for clip in clips):
                        raise HeadlessProductionError("Overlay group contains a missing clip.")
                name = str(args.get("name", "")).strip() or item_id or f"Overlay {len(templates)+1}"
                if len(name) > 80:
                    raise HeadlessProductionError("Overlay preset name is too long.")
                return {"id": item_id or f"overlay.custom-{uuid.uuid4().hex[:16]}",
                        "name": name, "typography": bool(args.get("typography")),
                        "clips": [deepcopy(clip.__dict__) for clip in clips],
                        "tags": [], "favorite": False}
            record = self._project_read(args, capture)
            with _LOCK:
                library = self._read_json(path, {"templates": {}, "collections": {}})
                templates = library.setdefault("templates", {})
                if mode == "update":
                    if record["id"] not in templates:
                        raise HeadlessProductionError("Unknown custom overlay preset.")
                    record["favorite"] = templates[record["id"]].get("favorite", False)
                    record["tags"] = templates[record["id"]].get("tags", [])
                elif record["id"] in templates:
                    raise HeadlessProductionError("Overlay preset ID collision.")
                templates[record["id"]] = record
                self._write_json(path, library)
            return {"preset": record, "mode": mode, "saved": True, "projectChanged": False}
        if mode in {"rename", "delete", "favorite", "tags"}:
            with _LOCK:
                library = self._read_json(path, {"templates": {}, "collections": {}})
                templates = library.setdefault("templates", {})
                record = templates.get(item_id)
                if record is None:
                    raise HeadlessProductionError("Unknown custom overlay preset.")
                if mode == "rename":
                    name = str(args.get("name", "")).strip()
                    if not name or len(name) > 80 or any(v.get("name") == name for k, v in templates.items() if k != item_id):
                        raise HeadlessProductionError("Invalid or duplicate overlay preset name.")
                    record["name"] = name
                elif mode == "delete":
                    del templates[item_id]
                elif mode == "favorite":
                    value = args.get("favorite", not record.get("favorite", False))
                    if type(value) is not bool:
                        raise HeadlessProductionError("favorite must be boolean.")
                    record["favorite"] = value
                else:
                    tags = args.get("tags", [])
                    if not isinstance(tags, list) or len(tags) > 32 or any(not isinstance(v, str) or not v or len(v) > 32 for v in tags):
                        raise HeadlessProductionError("tags must contain up to 32 short strings.")
                    record["tags"] = list(dict.fromkeys(tags))
                self._write_json(path, library)
                return {"id": item_id, "mode": mode, "saved": True, "preset": deepcopy(record)}
        raise HeadlessProductionError(f"Unsupported overlay preset mode: {mode}")

    @staticmethod
    def _png_chunk(kind: bytes, data: bytes):
        crc = __import__("zlib").crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    def _gradient_png(self, width: int, height: int, start: str, end: str, angle: float):
        def rgb(value):
            value = value.lstrip("#")
            if not re.fullmatch(r"[0-9a-fA-F]{6}", value):
                raise HeadlessProductionError("Gradient colors must be #RRGGBB.")
            return tuple(int(value[i:i+2], 16) for i in (0, 2, 4))
        a, b = rgb(start), rgb(end)
        radians = math.radians(angle)
        dx, dy = math.cos(radians), math.sin(radians)
        corners = [x*dx+y*dy for x, y in ((0,0),(width,0),(0,height),(width,height))]
        low, high = min(corners), max(corners)
        rows = bytearray()
        for y in range(height):
            rows.append(0)
            for x in range(width):
                t = 0 if high == low else max(0.0, min(1.0, (x*dx+y*dy-low)/(high-low)))
                rows.extend(round(a[i]*(1-t)+b[i]*t) for i in range(3))
                rows.append(255)
        header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + self._png_chunk(b"IHDR", header)
                + self._png_chunk(b"IDAT", __import__("zlib").compress(bytes(rows), 9))
                + self._png_chunk(b"IEND", b""))

    def overlay_asset_prepare(self, args: dict[str, Any]):
        if args.get("confirm") is not True:
            raise HeadlessProductionError("confirm:true is required to create an overlay asset.")
        asset_id = str(args.get("id", "gradient-" + uuid.uuid4().hex[:12]))
        name = str(args.get("name", asset_id)).strip()
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", asset_id):
            raise HeadlessProductionError("Overlay asset ID contains unsupported characters.")
        catalogue = self._read_json(_DATA / "overlay_assets.json", [])
        metadata = next((row for row in catalogue if row.get("id") == asset_id), None) if isinstance(catalogue, list) else None
        bundled_source = _DATA / "overlay-png" / f"{asset_id}.png"
        if bundled_source.is_file():
            width = int(metadata.get("width", 512)) if metadata else 512
            height = int(metadata.get("height", 512)) if metadata else 512
            png = bundled_source.read_bytes()
            origin = "Scene Builder CC0 bundled overlay asset"
            license_name = "CC0-1.0"
        else:
            gradient = args.get("gradient")
            if not isinstance(gradient, dict):
                raise HeadlessProductionError("Provide a bundled overlay asset ID or a gradient definition.")
            width = int(_safe_number(args.get("width", 1920), "width", 16, 4096))
            height = int(_safe_number(args.get("height", 1080), "height", 16, 4096))
            angle = _safe_number(gradient.get("angle", 0), "gradient.angle", -360, 360)
            start, end = gradient.get("from"), gradient.get("to")
            if not isinstance(start, str) or not isinstance(end, str):
                raise HeadlessProductionError("gradient requires from and to colors.")
            png = self._gradient_png(width, height, start, end, angle)
            origin = "HyperFame native generated gradient"
            license_name = "user-generated"
        root, _ = self.engine._load(args.get("path", ""))
        media_dir = root / "media" / "overlays"
        media_dir.mkdir(parents=True, exist_ok=True)
        target = media_dir / f"{asset_id}.png"
        if target.exists():
            raise HeadlessProductionError("An overlay asset with this ID already exists.")
        temporary = target.with_suffix(".png.tmp")
        temporary.write_bytes(png)
        os.replace(temporary, target)
        relative = target.relative_to(root).as_posix()
        record = {"asset_id": asset_id, "filename": target.name, "path": str(target),
                  "relative_path": relative, "media_type": "image", "kind": "image",
                  "width": width, "height": height, "duration": None,
                  "origin": origin, "license": license_name,
                  "sha256": __import__("hashlib").sha256(png).hexdigest()}
        try:
            def add(root, after, timeline):
                if any(a.get("asset_id", a.get("id")) == asset_id for a in after.get("assets", [])):
                    raise HeadlessProductionError("Asset ID already exists in this project.")
                after.setdefault("assets", []).append(record)
                return {"asset": record, "portable": True}
            return self._project_change(args, add)
        except Exception:
            target.unlink(missing_ok=True)
            raise

    def _synth_wav(self, row: dict[str, Any]) -> bytes:
        rate = 48000
        samples = int(rate * int(row["durationMs"]) / 1000)
        voice = row["voice"]
        gain = float(row["gain"])
        rng = 0x6D2B79F5
        low = 0.0
        pcm = bytearray()
        tau = math.tau
        for i in range(samples):
            t = i / rate
            x = i / max(1, samples)
            rng ^= (rng << 13) & 0xFFFFFFFF
            rng ^= rng >> 17
            rng ^= (rng << 5) & 0xFFFFFFFF
            noise = (rng / 0xFFFFFFFF) * 2.0 - 1.0
            low = 0.94 * low + 0.06 * noise
            band = noise - low
            if voice == "whoosh":
                value = (0.58 * band + 0.42 * low) * math.sin(math.pi*x) ** 2
            elif voice == "impact":
                value = 0.78 * math.sin(tau*(48*t+7*(1-math.exp(-9*t))))*math.exp(-7*t) + 0.22*noise*math.exp(-40*t)
            elif voice == "click":
                value = (0.5*noise + 0.5*math.sin(tau*1800*t))*math.exp(-65*t)
            elif voice == "pop":
                value = math.sin(tau*(190*t+3*(1-math.exp(-30*t))))*math.exp(-20*t)
            elif voice == "chime":
                value = (math.sin(tau*660*t)+0.42*math.sin(tau*990*t)+0.18*math.sin(tau*1320*t))*0.55*math.exp(-4.2*t)
            else:
                value = (0.44*band+0.38*low+0.18*math.sin(tau*(180*t+340*t*t)))*x*x
            envelope = min(1.0, t/0.004) * min(1.0, (1.0-x)/0.08)
            sample = max(-32768, min(32767, round(value*envelope*gain*0.76*32767)))
            pcm.extend(struct.pack("<h", sample))
        with __import__("io").BytesIO() as stream:
            with wave.open(stream, "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(rate)
                output.writeframes(bytes(pcm))
            return stream.getvalue()

    def sfx_library(self, args: dict[str, Any]):
        mode = str(args.get("mode", ""))
        item_id = str(args.get("id", ""))
        if args.get("confirm") is not True:
            raise HeadlessProductionError("confirm:true is required for SFX library changes.")
        self.engine._load(args.get("path", ""))
        rows = self._sfx_rows()
        item = next((row for row in rows if row["id"] == item_id), None)
        if item is None:
            raise HeadlessProductionError(f"Unknown sound effect: {item_id}")
        if mode == "favorite":
            path = self.root / "sfx-favourites.json"
            with _LOCK:
                favourites = self._read_json(path, [])
                if not isinstance(favourites, list):
                    favourites = []
                favorite = args.get("favorite", item_id not in favourites)
                if type(favorite) is not bool:
                    raise HeadlessProductionError("favorite must be boolean.")
                favourites = [value for value in favourites if value != item_id]
                if favorite:
                    favourites.append(item_id)
                self._write_json(path, favourites)
            return {"id": item_id, "favorite": favorite, "saved": True}
        if mode != "prepare":
            raise HeadlessProductionError("SFX mode must be prepare or favorite.")
        if item.get("availability") == "catalogued-source-audio-not-bundled":
            raise HeadlessProductionError("This upstream SFX is catalogued but its licensed audio file has not yet been bundled in HyperFame.")
        output_dir = self.root / "sound-effects"
        output_dir.mkdir(parents=True, exist_ok=True)
        target = output_dir / f"{item_id.replace('.', '-')}.wav"
        if not target.exists():
            temporary = target.with_suffix(".wav.tmp")
            if item.get("wav"):
                source = _DATA / "sfx-wav" / item["wav"]
                payload = source.read_bytes()
                digest = __import__("hashlib").sha256(payload).hexdigest()
                if item.get("wavSha256") and digest.casefold() != str(item["wavSha256"]).casefold():
                    raise HeadlessProductionError("Bundled upstream SFX failed its SHA-256 integrity check.")
            else:
                payload = self._synth_wav(item)
            temporary.write_bytes(payload)
            os.replace(temporary, target)
        try:
            with wave.open(str(target), "rb") as audio:
                sample_rate = audio.getframerate()
                channels = audio.getnchannels()
                sample_bits = audio.getsampwidth() * 8
        except (OSError, wave.Error) as exc:
            raise HeadlessProductionError(f"Prepared SFX is not a readable WAV file: {exc}") from exc
        bundled = bool(item.get("wav"))
        return {"id": item_id, "name": item["name"], "path": str(target),
                "durationMs": item["durationMs"],
                "format": f"WAV PCM {sample_rate} Hz, {channels} channel(s), {sample_bits}-bit",
                "origin": "Scene Builder bundled CC0 audio" if bundled else "Synthesized by HyperFame",
                "license": item.get("license", "Original HyperFame-generated audio"),
                "sha256": __import__("hashlib").sha256(target.read_bytes()).hexdigest(),
                "projectChanged": False}
