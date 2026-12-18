"""Headless production editing over HyperFame's native project/timeline model.

This module deliberately contains no Qt imports and does not create a second
timeline representation. Timeline edits are applied to TimelineDocument and
persisted through the existing HyperFame project file.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
from hashlib import sha256
from math import ceil
import json
import os
import re
from pathlib import Path
import tempfile
import time
import tomllib
from typing import Any, Callable
from uuid import uuid4

from hyperfame.core.project import PROJECT_FILENAME, load_project, save_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineError
from hyperfame.core.timeline_ops import (
    add_clip, add_track, find_clip, move_clip, remove_clip, snap_to_frame,
    split_clip, trim_clip,
)


try:
    from hyperfame.modules.headless_mcp.services import HeadlessMCPError
except ImportError:
    class HeadlessMCPError(RuntimeError):
        def __init__(self, code: str, message: str):
            super().__init__(message)
            self.code = code
            self.message = message


class HeadlessProductionError(HeadlessMCPError):
    """A production request cannot be safely completed."""

    def __init__(self, message: str, code: str = "invalid_arguments"):
        super().__init__(code, message)


TOOL_NAMES = (
    "timeline_read", "clips_select", "timeline_validate", "batch_edit",
    "edit_apply", "edit_undo", "edit_redo", "clip_add", "clips_add_sequence",
    "clip_trim", "clips_split", "clips_move", "clips_remove", "clip_update",
    "clip_mask", "compositing_inspect", "framing_plan", "mask_geometry",
    "clip_stabilize", "clip_frame", "timeline_background", "clip_transform",
    "clip_speed", "title_add", "captions_add", "keyframe_set", "keyframe_clear",
    "effect_layer_add", "effect_key_set", "track_add", "preset_catalogue",
    "smart_template_library", "caption_preset_library", "overlay_preset_library",
    "overlay_gradient_edit", "overlay_asset_prepare", "sfx_library",
    "caption_configure", "effects_list", "template_list", "template_instantiate",
    "c_builder_headless_inspect", "c_builder_headless_generate", "editing_quality",
    "text_placement_plan", "recipe_plan",
)

READ_ONLY = {
    "timeline_read", "clips_select", "timeline_validate", "compositing_inspect",
    "framing_plan", "mask_geometry", "preset_catalogue", "effects_list",
    "template_list", "editing_quality", "text_placement_plan",
}

TOOL_DESCRIPTIONS = {
    "timeline_read": "Read the active native timeline, tracks, clips and media inventory.",
    "clips_select": "Return paged clip IDs filtered by type, track, time or group.",
    "timeline_validate": "Validate native timeline structure and media references.",
    "batch_edit": "Dry-run or atomically commit revision-bound native timeline edits. Supports bulk_animation, bulk_transition, bulk_effects, bulk_adjustment, bulk_color_grade and bulk_canvas in one transaction, targeting explicit clipIds or a track/type/time filter.",
    "edit_apply": "Apply one native timeline edit command as a single undoable change.",
    "edit_undo": "Undo the latest committed headless edit.",
    "edit_redo": "Redo the latest undone headless edit.",
    "clip_add": "Place a media asset on a native timeline track.",
    "clips_add_sequence": "Place several media assets consecutively on a track.",
    "clip_trim": "Trim a clip edge and optionally ripple following clips.",
    "clips_split": "Split a clip at a timeline position.",
    "clips_move": "Move clips to a new time and optionally another track.",
    "clips_remove": "Remove clips, optionally closing the gap.",
    "clip_update": "Update supported native clip properties.",
    "clip_mask": "Set or replace native clip mask geometry.",
    "compositing_inspect": "Inspect the visual stack around a clip at a timeline time.",
    "framing_plan": "Calculate a fit/fill framing plan from source and project dimensions.",
    "mask_geometry": "Validate and normalize mask geometry values.",
    "clip_stabilize": "Store a renderer-neutral stabilization request on a clip.",
    "clip_frame": "Apply fit/fill framing metadata to a clip.",
    "timeline_background": "Set the active timeline background configuration.",
    "clip_transform": "Set or partially update a clip transform.",
    "clip_speed": "Set clip playback speed while retaining its timeline duration.",
    "title_add": "Add an editable native text/title clip.",
    "captions_add": "Add editable caption clips from timestamped cue data.",
    "keyframe_set": "Set a normalized or absolute-time keyframe on a clip property.",
    "keyframe_clear": "Clear keyframes for a clip property.",
    "effect_layer_add": "Add an editable effect layer to a track.",
    "effect_key_set": "Set an effect parameter keyframe.",
    "track_add": "Add a native timeline track.",
    "preset_catalogue": "Read the configured native production preset catalogue.",
    "smart_template_library": "Manage native editing templates and project styles.",
    "caption_preset_library": "Manage and apply editable caption presets.",
    "overlay_preset_library": "Manage native overlay presets and collections.",
    "overlay_gradient_edit": "Edit a gradient overlay through the configured asset provider.",
    "overlay_asset_prepare": "Prepare a portable overlay asset through the configured provider.",
    "sfx_library": "Manage or prepare local sound effects through the configured provider.",
    "caption_configure": "Configure native caption settings through the configured provider.",
    "effects_list": "List imported native effect packages and their parameter ranges; GPU availability is reported separately.",
    "template_list": "List portable native Concat template bundles in the HyperFame template library.",
    "template_instantiate": "Create a native HyperFame project from a template bundle after validating and filling every media slot.",
    "c_builder_headless_inspect": "Inspect a C Builder package and return a stable media inventory.",
    "c_builder_headless_generate": "Generate a native HyperFame project from a validated C Builder plan.",
    "editing_quality": "Report structural and recorded-editing quality observations.",
    "text_placement_plan": "Rank title positions against caller-supplied protected regions.",
    "recipe_plan": "Validate and compile an explicit recipe into a revision-bound batch.",
}


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def project_revision(project: dict[str, Any]) -> str:
    """Stable SHA-256 revision over project content, excluding save timestamps."""
    revision_document = dict(project)
    revision_document.pop("modified_at", None)
    return sha256(_canonical(revision_document)).hexdigest()


def _timeline(project: dict[str, Any]) -> TimelineDocument:
    return TimelineDocument.from_dict(project.get("timeline") or {})


def _store_timeline(project: dict[str, Any], timeline: TimelineDocument) -> None:
    project["timeline"] = timeline.to_dict()


def _asset(project: dict[str, Any], asset_id: str) -> dict[str, Any]:
    row = next((item for item in project.get("assets", [])
                if item.get("asset_id", item.get("id")) == asset_id), None)
    if row is None:
        raise HeadlessProductionError(f"Unknown media asset: {asset_id}")
    return row


def _clip_row(clip: TimelineClip) -> dict[str, Any]:
    row = asdict(clip)
    row["end"] = clip.end
    return row


def _compound_groups(project: dict[str, Any]) -> dict[str, Any]:
    metadata = project.setdefault("metadata", {})
    groups = metadata.setdefault("compound_groups", {})
    if not isinstance(groups, dict):
        raise HeadlessProductionError("Compound group metadata is invalid.")
    return groups


def _compound_clip_ids(project: dict[str, Any], group_id: str) -> list[str]:
    groups = _compound_groups(project)
    if group_id not in groups:
        raise HeadlessProductionError(f"Unknown compound group: {group_id}")
    found: set[str] = set()
    visiting: set[str] = set()

    def visit(current: str) -> None:
        if current in visiting:
            raise HeadlessProductionError("Compound group hierarchy contains a cycle.")
        visiting.add(current)
        group = groups.get(current)
        if not isinstance(group, dict):
            raise HeadlessProductionError(f"Invalid compound group record: {current}")
        found.update(str(item) for item in group.get("clip_ids", []))
        for child in group.get("child_group_ids", []):
            visit(str(child))
        visiting.remove(current)

    visit(group_id)
    return sorted(found)


def _validate_compound_groups(project: dict[str, Any], timeline: TimelineDocument) -> list[str]:
    groups = _compound_groups(project)
    clips = {clip.clip_id: clip for clip in timeline.clips}
    errors: list[str] = []
    claimed: dict[str, str] = {}
    for group_id, group in groups.items():
        if not isinstance(group_id, str) or not group_id or not isinstance(group, dict):
            errors.append("Compound group IDs and records must be valid objects.")
            continue
        parent = group.get("parent_group_id")
        if parent is not None:
            if not isinstance(parent, str) or parent not in groups:
                errors.append(f"Compound group {group_id} has a missing or invalid parent.")
            elif group_id not in groups[parent].get("child_group_ids", []):
                errors.append(f"Compound group {group_id} is not listed by its parent.")
        clip_ids = group.get("clip_ids", [])
        child_ids = group.get("child_group_ids", [])
        if (not isinstance(clip_ids, list) or not isinstance(child_ids, list)
                or any(not isinstance(item, str) or not item for item in clip_ids + child_ids)):
            errors.append(f"Compound group {group_id} has invalid member arrays.")
            continue
        if len(set(clip_ids)) != len(clip_ids) or len(set(child_ids)) != len(child_ids):
            errors.append(f"Compound group {group_id} contains duplicate members.")
        for clip_id in clip_ids:
            if clip_id not in clips:
                errors.append(f"Compound group {group_id} references missing clip {clip_id}.")
                continue
            if clip_id in claimed:
                errors.append(f"Clip {clip_id} belongs to more than one compound group.")
            claimed[clip_id] = group_id
            if clips[clip_id].properties.get("compound_group_id") != group_id:
                errors.append(f"Clip {clip_id} compound membership metadata is inconsistent.")
        for child_id in child_ids:
            child = groups.get(child_id)
            if not isinstance(child, dict) or child.get("parent_group_id") != group_id:
                errors.append(f"Compound group {group_id} has an invalid child group reference.")
    for group_id in groups:
        try:
            _compound_clip_ids(project, group_id)
        except HeadlessProductionError as exc:
            errors.append(str(exc))
    return errors


def _safe_number(value: Any, name: str, minimum: float | None = None,
                 maximum: float | None = None) -> float:
    if isinstance(value, bool):
        raise HeadlessProductionError(f"{name} must be numeric.")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise HeadlessProductionError(f"{name} must be numeric.") from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise HeadlessProductionError(f"{name} must be finite.")
    if minimum is not None and number < minimum:
        raise HeadlessProductionError(f"{name} must be at least {minimum}.")
    if maximum is not None and number > maximum:
        raise HeadlessProductionError(f"{name} must be at most {maximum}.")
    return number


class HeadlessProductionService:
    """Revision-bound headless editor backed by HyperFame project JSON."""

    def __init__(self, services: Any = None) -> None:
        self.services = services or {}
        self._libraries = None

    def _provider(self, name: str) -> Any:
        if isinstance(self.services, dict):
            providers = self.services.get("providers", self.services)
            provider = providers.get(name) if isinstance(providers, dict) else None
        else:
            providers = getattr(self.services, "providers", self.services)
            provider = getattr(providers, name, None)
        if callable(provider):
            return provider
        from .libraries import ProductionLibraries
        if name in ProductionLibraries.IMPLEMENTED:
            if self._libraries is None:
                self._libraries = ProductionLibraries(self)
            return self._libraries.provider(name)
        return None

    def _revision(self, root: str | Path, project: dict[str, Any]) -> str:
        revisions = self.services.get("revisions") if isinstance(self.services, dict) else getattr(self.services, "revisions", None)
        if revisions is not None and callable(getattr(revisions, "read", None)):
            return revisions.read(root, project)
        return project_revision(project)

    def _load(self, path: str | Path) -> tuple[Path, dict[str, Any]]:
        projects = self.services.get("projects") if isinstance(self.services, dict) else getattr(self.services, "projects", None)
        if projects is not None:
            try:
                loaded = projects.get(str(path))
            except HeadlessMCPError as exc:
                if getattr(exc, "code", None) != "not_found":
                    raise
                projects.open(str(path))
                loaded = projects.get(str(path))
            root = Path(loaded["path"])
            project = loaded["project"]
            return root, project
        root, project = load_project(path)
        roots = self.services.get("allowed_roots") if isinstance(self.services, dict) else getattr(self.services, "allowed_roots", None)
        if roots:
            resolved = root.resolve()
            if not any(resolved == Path(item).resolve() or Path(resolved).is_relative_to(Path(item).resolve()) for item in roots):
                raise HeadlessProductionError("Project is outside the authorized HyperFame roots.", "unauthorized_path")
        return root, project

    @contextmanager
    def _lock(self, root: Path):
        lock = root / ".hyperfame-headless.lock"
        descriptor = None
        deadline = time.monotonic() + 5.0
        while descriptor is None:
            try:
                descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.write(descriptor, str(os.getpid()).encode("ascii"))
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise HeadlessProductionError("Project is locked by another headless edit.")
                time.sleep(0.05)
        try:
            yield
        finally:
            os.close(descriptor)
            try:
                lock.unlink()
            except FileNotFoundError:
                pass

    def _history_path(self, root: Path) -> Path:
        folder = root / ".hyperfame"
        folder.mkdir(exist_ok=True)
        return folder / "headless-edit-history.json"

    def _read_history(self, root: Path) -> dict[str, Any]:
        path = self._history_path(root)
        if not path.exists():
            return {"undo": [], "redo": []}
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HeadlessProductionError(f"Headless edit history is unreadable: {exc}") from exc
        if not isinstance(value, dict) or not isinstance(value.get("undo"), list) or not isinstance(value.get("redo"), list):
            raise HeadlessProductionError("Headless edit history has an invalid format.")
        return value

    def _write_history(self, root: Path, history: dict[str, Any]) -> None:
        target = self._history_path(root)
        with tempfile.NamedTemporaryFile("w", prefix=".headless-history-", suffix=".tmp",
                                         dir=target.parent, encoding="utf-8", delete=False) as stream:
            json.dump(history, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
            temporary = Path(stream.name)
        os.replace(temporary, target)

    def _persist_with_history(self, root: Path, project: dict[str, Any],
                              history: dict[str, Any]) -> None:
        project_path = root / PROJECT_FILENAME
        history_path = self._history_path(root)
        previous_project = project_path.read_bytes()
        previous_history = history_path.read_bytes() if history_path.exists() else None
        projects = self.services.get("projects") if isinstance(self.services, dict) else getattr(self.services, "projects", None)
        session = projects._session(str(root)) if projects is not None else None
        previous_document = deepcopy(session.document) if session is not None else None
        previous_saved_revision = session.saved_revision if session is not None else None
        try:
            if projects is not None:
                revisions = self.services.get("revisions") if isinstance(self.services, dict) else getattr(self.services, "revisions", None)
                if revisions is None:
                    raise HeadlessProductionError("Shared revision service is unavailable.", "dependency_unavailable")
                revisions.after_mutation(root, project)
                session.document = project
                projects.save(str(root))
            else:
                save_project(root, project)
            self._write_history(root, history)
        except Exception:
            restore_project = False
            try:
                _, disk_after_failure = load_project(root)
                restore_project = project_revision(disk_after_failure) == project_revision(project)
            except Exception:
                restore_project = False
            if restore_project:
                with tempfile.NamedTemporaryFile("wb", prefix=".headless-project-rollback-",
                                                 dir=root, delete=False) as stream:
                    stream.write(previous_project)
                    stream.flush()
                    os.fsync(stream.fileno())
                    rollback_project = Path(stream.name)
                os.replace(rollback_project, project_path)
            if previous_history is None:
                history_path.unlink(missing_ok=True)
            else:
                with tempfile.NamedTemporaryFile("wb", prefix=".headless-history-rollback-",
                                                 dir=history_path.parent, delete=False) as stream:
                    stream.write(previous_history)
                    stream.flush()
                    os.fsync(stream.fileno())
                    rollback_history = Path(stream.name)
                os.replace(rollback_history, history_path)
            if session is not None:
                session.document = previous_document
                session.saved_revision = previous_saved_revision
            if not restore_project:
                raise HeadlessProductionError(
                    "Project changed during a failed edit transaction; external changes were preserved.",
                    "conflict",
                )
            raise

    def _commit(self, root: Path, before: dict[str, Any], after: dict[str, Any]) -> str:
        history = self._read_history(root)
        history["undo"].append(deepcopy(before))
        history["undo"] = history["undo"][-50:]
        history["redo"] = []
        self._persist_with_history(root, after, history)
        _, persisted = self._load(root)
        return self._revision(root, persisted)

    def _check_revision(self, root: Path, project: dict[str, Any], expected: str) -> None:
        revisions = self.services.get("revisions") if isinstance(self.services, dict) else getattr(self.services, "revisions", None)
        if revisions is not None and callable(getattr(revisions, "validate", None)):
            revisions.validate(root, project, expected)
            return
        actual = project_revision(project)
        if not expected or expected != actual:
            raise HeadlessProductionError(f"Revision conflict. Current revision is {actual}.", "conflict")

    def invoke(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(args, dict):
            raise HeadlessProductionError("Tool arguments must be an object.")
        if name in READ_ONLY:
            provider = self._provider(name)
            if callable(provider):
                return provider(args)
            return self._inspect(name, args)
        if name in {"edit_undo", "edit_redo"}:
            return self._history_action(name, args)
        if name == "batch_edit":
            return self._batch(args)
        if name == "recipe_plan":
            return self._recipe_plan(args)
        if name in {"c_builder_headless_inspect", "c_builder_headless_generate"}:
            provider = self._provider(name)
            if callable(provider):
                return provider(args)
            from .c_builder import CBuilderHeadless
            builder = CBuilderHeadless(self.services)
            if name == "c_builder_headless_inspect":
                return builder.inspect(args)
            return builder.generate(args)
        if name in TOOL_NAMES:
            provider = self._provider(name)
            if callable(provider):
                return provider(args)
            return self._mutate(name, args)
        raise HeadlessProductionError(f"Unknown Headless production tool: {name}")

    def _inspect(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        root, project = self._load(args.get("path", ""))
        timeline = _timeline(project)
        revision = self._revision(root, project)
        if name == "timeline_read":
            settings = project.get("settings", {})
            return {"revision": revision, "projectId": project.get("project_id"),
                    "title": project.get("title"), "width": settings.get("width"),
                    "height": settings.get("height"), "fps": timeline.fps,
                    "duration": timeline.duration,
                    "tracks": [asdict(t) for t in sorted(timeline.tracks, key=lambda x: x.order)],
                    "clips": [_clip_row(c) for c in sorted(timeline.clips, key=lambda x: (x.start, x.track_id))],
                    "media": project.get("assets", []),
                    "compoundGroups": deepcopy(project.get("metadata", {}).get("compound_groups", {}))}
        if name == "clips_select":
            rows = sorted(timeline.clips, key=lambda c: (c.start, c.clip_id))
            kind, track = args.get("kind", "any"), args.get("trackId")
            start, end = args.get("start"), args.get("end")
            rows = [c for c in rows if (kind in {"any", None} or c.kind == kind)
                    and (track is None or c.track_id == track)
                    and (start is None or c.end >= float(start))
                    and (end is None or c.start <= float(end))]
            offset = max(0, int(args.get("offset", 0)))
            limit = min(500, max(1, int(args.get("limit", 100))))
            page = rows[offset:offset + limit]
            next_offset = offset + len(page)
            return {"revision": revision, "clips": [_clip_row(c) for c in page],
                    "total": len(rows), "offset": offset,
                    "nextOffset": next_offset if next_offset < len(rows) else None}
        if name == "timeline_validate":
            timeline.validate()
            assets = {item.get("asset_id", item.get("id")) for item in project.get("assets", [])}
            missing = sorted({c.asset_id for c in timeline.clips if c.asset_id not in assets and not c.asset_id.startswith(("text:", "effect:"))})
            tracks = {t.track_id for t in timeline.tracks}
            invalid_tracks = sorted(c.clip_id for c in timeline.clips if c.track_id not in tracks)
            group_errors = _validate_compound_groups(project, timeline)
            return {"revision": revision, "valid": not missing and not invalid_tracks and not group_errors,
                    "missingAssets": missing, "invalidTrackClips": invalid_tracks,
                    "compoundGroupErrors": group_errors,
                    "duration": timeline.duration, "trackCount": len(timeline.tracks),
                    "clipCount": len(timeline.clips)}
        if name == "compositing_inspect":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            at = _safe_number(args.get("at", clip.start), "at", 0)
            stack = [c for c in timeline.clips if c.start <= at < c.end and c.kind in {"video", "image", "text", "overlay"}]
            stack.sort(key=lambda c: (next((t.order for t in timeline.tracks if t.track_id == c.track_id), 0), c.start))
            return {"revision": revision, "clipId": clip.clip_id, "at": at,
                    "layersBottomToTop": [_clip_row(c) for c in stack],
                    "renderedPixelsVerified": False}
        if name == "framing_plan":
            return self._framing_plan(project, timeline, args, revision)
        if name == "mask_geometry":
            return self._mask_geometry(args, revision)
        if name == "editing_quality":
            images = [c for c in timeline.clips if c.kind == "image"]
            return {"revision": revision, "imageCount": len(images),
                    "imagesWithoutRecordedMotion": sum(not c.properties.get("keyframes") for c in images),
                    "clipCount": len(timeline.clips), "semanticAnalysisAvailable": False,
                    "visualQualityVerified": False, "gpuVerified": False}
        if name == "text_placement_plan":
            return self._text_placement_plan(args, revision)
        raise HeadlessProductionError(f"Inspection is not implemented: {name}")

    def _framing_plan(self, project, timeline, args, revision):
        clip = find_clip(timeline, str(args.get("clipId", "")))
        asset = _asset(project, clip.asset_id)
        sw, sh = int(asset.get("width") or 0), int(asset.get("height") or 0)
        dw, dh = int(project.get("settings", {}).get("width") or 0), int(project.get("settings", {}).get("height") or 0)
        if min(sw, sh, dw, dh) <= 0:
            raise HeadlessProductionError("Framing requires non-zero source and project dimensions.")
        mode = args.get("mode", "cover")
        if mode not in {"fit", "fill", "contain", "cover"}:
            raise HeadlessProductionError("Unsupported framing mode.")
        scale = min(dw / sw, dh / sh) if mode in {"fit", "contain"} else max(dw / sw, dh / sh)
        return {"revision": revision, "clipId": clip.clip_id, "mode": mode,
                "scale": scale, "renderedPixelsVerified": False}

    def _mask_geometry(self, args, revision):
        values = {key: _safe_number(args.get(key, default), key, low, high)
                  for key, default, low, high in (
                      ("x", 0.0, -1.0, 1.0), ("y", 0.0, -1.0, 1.0),
                      ("width", 1.0, 0.0, 2.0), ("height", 1.0, 0.0, 2.0),
                      ("rotation", 0.0, -3600.0, 3600.0),
                      ("feather", 0.0, 0.0, 1.0), ("expansion", 0.0, -1.0, 1.0))}
        return {"revision": revision, "geometry": values, "coordinateSpace": "normalized effective picture"}

    def _text_placement_plan(self, args, revision):
        protected = args.get("protectedRects", [])
        if not isinstance(protected, list):
            raise HeadlessProductionError("protectedRects must be an array.")
        candidates = {
            "top_left": (0.05, 0.05, 0.35, 0.18), "top_right": (0.60, 0.05, 0.35, 0.18),
            "bottom_left": (0.05, 0.77, 0.35, 0.18), "bottom_right": (0.60, 0.77, 0.35, 0.18),
        }
        ranked = []
        for name, rect in candidates.items():
            overlap = 0.0
            for item in protected:
                if not isinstance(item, dict):
                    continue
                x, y, w, h = (float(item.get(k, 0)) for k in ("x", "y", "width", "height"))
                ix, iy = max(rect[0], x), max(rect[1], y)
                ax, ay = min(rect[0] + rect[2], x + w), min(rect[1] + rect[3], y + h)
                overlap += max(0, ax - ix) * max(0, ay - iy)
            ranked.append({"position": name, "overlap": overlap})
        ranked.sort(key=lambda row: (row["overlap"], row["position"]))
        return {"revision": revision, "positions": ranked,
                "recommended": ranked[0]["position"] if ranked and ranked[0]["overlap"] == 0 else None,
                "automaticFaceDetection": False}

    def _mutate(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        root, before = self._load(args.get("path", ""))
        with self._lock(root):
            root, current = self._load(root)
            self._check_revision(root, current, str(args.get("expectedRevision", "")))
            after = deepcopy(current)
            timeline = _timeline(after)
            result = self._apply_operation(name, after, timeline, args)
            timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
            _store_timeline(after, timeline)
            timeline.validate()
            group_errors = _validate_compound_groups(after, timeline)
            if group_errors:
                raise HeadlessProductionError("; ".join(group_errors))
            revision = self._commit(root, current, after)
            return {"success": True, "revision": revision, "result": result}

    def _apply_operation(self, name, project, timeline, args):
        if name == "studio_audio_adjustment":
            from .audio_adjustments import apply_audio
            return apply_audio(timeline, project, args.get("settings"), args["_deterministicSeed"])
        if name == "track_add":
            track = add_track(timeline, str(args.get("name", "")), kind=str(args.get("kind", "video")))
            if args.get("_stableId"):
                track.track_id = str(args["_stableId"])
                timeline.validate()
            return {"track": asdict(track)}
        if name == "clip_add":
            asset_id = str(args.get("assetId", ""))
            asset = _asset(project, asset_id)
            track_id = str(args.get("trackId", ""))
            duration = args.get("duration", asset.get("duration") or (5.0 if asset.get("media_type", asset.get("kind")) == "image" else None))
            if duration is None:
                raise HeadlessProductionError("Clip duration is required when media duration is unknown.")
            clip = TimelineClip(asset_id=asset_id, track_id=track_id,
                start=_safe_number(args.get("start", 0), "start", 0),
                duration=_safe_number(duration, "duration", 1 / timeline.fps),
                kind=str(asset.get("media_type", asset.get("kind", "video"))),
                clip_id=str(args.get("_stableId") or uuid4()),
                label=str(args.get("label", asset.get("filename", ""))))
            add_clip(timeline, clip)
            return {"createdId": clip.clip_id, "clip": _clip_row(clip)}
        if name == "clips_add_sequence":
            cursor = _safe_number(args.get("start", 0), "start", 0)
            if args.get("trackId"):
                track_id = str(args["trackId"])
            elif timeline.tracks:
                track_id = timeline.tracks[0].track_id
            else:
                track = add_track(timeline, "Video 1", kind="video")
                if args.get("_stableTrackId"):
                    track.track_id = str(args["_stableTrackId"])
                    timeline.validate()
                track_id = track.track_id
            created = []
            stable_ids = args.get("_stableIds", [])
            for sequence_index, asset_id in enumerate(args.get("assetIds", [])):
                asset = _asset(project, str(asset_id))
                duration = asset.get("duration") or (5.0 if asset.get("media_type", asset.get("kind")) == "image" else None)
                if duration is None:
                    raise HeadlessProductionError(f"Duration unavailable for asset {asset_id}.")
                clip = TimelineClip(asset_id=str(asset_id), track_id=track_id, start=cursor,
                    duration=float(duration), kind=str(asset.get("media_type", asset.get("kind", "video"))),
                    clip_id=str(stable_ids[sequence_index]) if sequence_index < len(stable_ids) else str(uuid4()),
                    label=str(asset.get("filename", "")))
                add_clip(timeline, clip)
                created.append(clip.clip_id)
                cursor += clip.duration
            return {"createdIds": created, "end": cursor}
        if name == "clip_trim":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            edge, delta = args.get("edge", "end"), _safe_number(args.get("delta", 0), "delta")
            delta = round(delta * timeline.fps) / timeline.fps
            ripple = bool(args.get("ripple", False))
            old_end = clip.end
            if edge == "end":
                if ripple and delta > 0:
                    for other in timeline.clips:
                        if other.track_id == clip.track_id and other.clip_id != clip.clip_id and other.start >= old_end:
                            other.start += delta
                trim_clip(timeline, clip.clip_id, duration=clip.duration + delta)
                if ripple and delta < 0:
                    for other in timeline.clips:
                        if other.track_id == clip.track_id and other.clip_id != clip.clip_id and other.start >= old_end:
                            other.start = max(0.0, other.start + delta)
            elif edge == "start":
                new_duration = clip.duration - delta
                new_start = clip.start + delta
                new_source_in = clip.source_in + delta * clip.playback_rate
                clip.start = new_start
                trim_clip(timeline, clip.clip_id, source_in=new_source_in, duration=new_duration)
            else:
                raise HeadlessProductionError("edge must be start or end.")
            return {"clip": _clip_row(clip)}
        if name in {"clips_split", "clip_split"}:
            first, second = split_clip(timeline, str(args.get("clipId", "")), float(args.get("at", args.get("atTime", 0))))
            if args.get("_stableId"):
                second.clip_id = str(args["_stableId"])
                timeline.validate()
            group_id = first.properties.get("compound_group_id")
            if group_id:
                groups = _compound_groups(project)
                group = groups.get(group_id)
                if isinstance(group, dict):
                    group.setdefault("clip_ids", []).append(second.clip_id)
            return {"createdId": second.clip_id, "clips": [_clip_row(first), _clip_row(second)]}
        if name == "clips_move":
            moved = []
            if not args.get("groupId") and not args.get("moves") and not args.get("clipId"):
                raise HeadlessProductionError("clips_move requires clipId, moves or groupId.")
            if args.get("groupId"):
                group_ids = _compound_clip_ids(project, str(args["groupId"]))
                members = [find_clip(timeline, clip_id) for clip_id in group_ids]
                origin = min((clip.start for clip in members), default=0.0)
                target = (_safe_number(args["start"], "start", 0) if "start" in args
                          else origin + _safe_number(args.get("delta", 0), "delta"))
                delta = target - origin
                moves = [{"clipId": clip.clip_id, "start": clip.start + delta,
                          "trackId": args.get("trackId")} for clip in members]
            else:
                moves = args.get("moves") or [{"clipId": args.get("clipId"), "start": args.get("start"), "trackId": args.get("trackId")}]
            if not isinstance(moves, list) or not moves:
                raise HeadlessProductionError("moves must be a non-empty array.")
            move_ids = [str(item.get("clipId", "")) for item in moves]
            if len(set(move_ids)) != len(move_ids):
                raise HeadlessProductionError("A clip may only appear once in a move batch.")
            resolved = []
            for item in moves:
                clip = find_clip(timeline, str(item["clipId"]))
                start = _safe_number(item.get("start"), "start", 0)
                if args.get("snap", True):
                    start = snap_to_frame(start, timeline.fps)
                track_id = item.get("trackId") or clip.track_id
                if not any(track.track_id == track_id for track in timeline.tracks):
                    raise HeadlessProductionError(f"Unknown target track: {track_id}")
                resolved.append((clip, start, track_id))
            for clip, start, track_id in resolved:
                clip.start = start
                clip.track_id = track_id
                moved.append(_clip_row(clip))
            timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
            timeline.validate()
            return {"clips": moved}
        if name == "clips_remove":
            if not args.get("groupId") and not args.get("clipIds") and not args.get("clipId"):
                raise HeadlessProductionError("clips_remove requires clipId, clipIds or groupId.")
            if args.get("groupId"):
                clip_ids = _compound_clip_ids(project, str(args["groupId"]))
                groups = _compound_groups(project)
                target_group = str(args["groupId"])
                parent_id = groups[target_group].get("parent_group_id")
                if parent_id in groups:
                    groups[parent_id]["child_group_ids"] = [item for item in groups[parent_id].get("child_group_ids", []) if item != target_group]
                descendants = set()
                def collect_group(group_id):
                    if group_id in descendants:
                        return
                    descendants.add(group_id)
                    for child_id in groups.get(group_id, {}).get("child_group_ids", []):
                        collect_group(child_id)
                collect_group(target_group)
                for group_id in descendants:
                    groups.pop(group_id, None)
            else:
                clip_ids = [str(cid) for cid in args.get("clipIds", [args.get("clipId")]) if cid]
            removed = [remove_clip(timeline, cid, ripple=bool(args.get("ripple", False))) for cid in clip_ids]
            for group in _compound_groups(project).values():
                group["clip_ids"] = [cid for cid in group.get("clip_ids", []) if cid not in set(clip_ids)]
            return {"removedIds": [c.clip_id for c in removed]}
        if name == "clip_update":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            aliases = {"playbackRate": "playback_rate", "sourceIn": "source_in"}
            for incoming, value in args.items():
                key = aliases.get(incoming, incoming)
                if key in {"label", "volume", "opacity", "playback_rate", "source_in", "duration", "start"}:
                    setattr(clip, key, value)
            if isinstance(args.get("properties"), dict):
                clip.properties.update(deepcopy(args["properties"]))
            clip.validate()
            return {"clip": _clip_row(clip)}
        if name in {"compound_group_create", "compound_group_ungroup", "compound_group_move", "compound_group_retime", "compound_group_update"}:
            return self._apply_compound_group(name, project, timeline, args)
        if name in {"clip_transform", "clip_frame", "clip_speed", "clip_mask", "clip_stabilize", "timeline_background", "title_add", "captions_add", "keyframe_set", "keyframe_clear", "effect_layer_add", "effect_key_set", "overlay_gradient_edit"}:
            return self._apply_special(name, project, timeline, args)
        if name == "edit_apply":
            command = args.get("command")
            if not isinstance(command, dict):
                raise HeadlessProductionError("command must be an object.")
            op = command.get("op")
            mapping = {"addClip": "clip_add", "moveClips": "clips_move",
                       "trimClip": "clip_trim", "removeClip": "clips_remove",
                       "splitClip": "clips_split", "addTrack": "track_add"}
            if op not in mapping:
                raise HeadlessProductionError(f"Unsupported native edit command: {op}")
            return self._apply_operation(mapping[op], project, timeline, {**args, **command})
        raise HeadlessProductionError(f"Native timeline operation is not implemented: {name}")

    def _apply_compound_group(self, name, project, timeline, args):
        groups = _compound_groups(project)
        if name == "compound_group_create":
            clip_ids = args.get("clipIds", [])
            child_ids = args.get("childGroupIds", [])
            if (not isinstance(clip_ids, list) or not isinstance(child_ids, list)
                    or any(not isinstance(item, str) or not item for item in clip_ids + child_ids)):
                raise HeadlessProductionError("clipIds and childGroupIds must be arrays of non-empty strings.")
            if len(set(clip_ids)) != len(clip_ids) or len(set(child_ids)) != len(child_ids):
                raise HeadlessProductionError("Compound group members must be unique.")
            if len(clip_ids) + len(child_ids) < 2:
                raise HeadlessProductionError("A compound group requires at least two clips or child groups.")
            group_id = str(args.get("groupId") or args.get("_stableId") or uuid4())
            if group_id in groups:
                raise HeadlessProductionError(f"Compound group already exists: {group_id}")
            parent_id = args.get("parentGroupId")
            if parent_id is not None and parent_id not in groups:
                raise HeadlessProductionError(f"Unknown parent compound group: {parent_id}")
            for clip_id in clip_ids:
                clip = find_clip(timeline, str(clip_id))
                if clip.properties.get("compound_group_id"):
                    raise HeadlessProductionError(f"Clip {clip_id} already belongs to a compound group.")
            for child_id in child_ids:
                child = groups.get(child_id)
                if not isinstance(child, dict) or child.get("parent_group_id") is not None:
                    raise HeadlessProductionError(f"Child group is missing or already nested: {child_id}")
            groups[group_id] = {
                "group_id": group_id, "name": str(args.get("name", "Compound Clip")),
                "parent_group_id": parent_id, "clip_ids": [str(cid) for cid in clip_ids],
                "child_group_ids": [str(cid) for cid in child_ids],
            }
            for clip_id in clip_ids:
                find_clip(timeline, str(clip_id)).properties["compound_group_id"] = group_id
            for child_id in child_ids:
                groups[child_id]["parent_group_id"] = group_id
            if parent_id is not None:
                groups[parent_id].setdefault("child_group_ids", []).append(group_id)
            return {"group": deepcopy(groups[group_id]), "memberClipIds": _compound_clip_ids(project, group_id)}
        group_id = str(args.get("groupId", ""))
        if group_id not in groups:
            raise HeadlessProductionError(f"Unknown compound group: {group_id}")
        member_ids = _compound_clip_ids(project, group_id)
        members = [find_clip(timeline, clip_id) for clip_id in member_ids]
        group = groups[group_id]
        if name == "compound_group_ungroup":
            parent_id = group.get("parent_group_id")
            if parent_id in groups:
                parent = groups[parent_id]
                parent["child_group_ids"] = [item for item in parent.get("child_group_ids", []) if item != group_id]
                parent["clip_ids"].extend(group.get("clip_ids", []))
                parent["child_group_ids"].extend(group.get("child_group_ids", []))
            for clip_id in group.get("clip_ids", []):
                clip = find_clip(timeline, clip_id)
                clip.properties.pop("compound_group_id", None)
                if parent_id:
                    clip.properties["compound_group_id"] = parent_id
            for child_id in group.get("child_group_ids", []):
                groups[child_id]["parent_group_id"] = parent_id
            groups.pop(group_id)
            return {"ungroupedClipIds": member_ids}
        if name == "compound_group_move":
            origin = min((clip.start for clip in members), default=0.0)
            target = (_safe_number(args["start"], "start", 0) if "start" in args
                      else origin + _safe_number(args.get("delta", 0), "delta"))
            delta = target - origin
            track_id = args.get("trackId")
            if track_id is not None and not any(track.track_id == track_id for track in timeline.tracks):
                raise HeadlessProductionError(f"Unknown target track: {track_id}")
            moved = []
            for clip in members:
                start = clip.start + delta
                if args.get("snap", True):
                    start = snap_to_frame(start, timeline.fps)
                clip.start = start
                if track_id is not None:
                    clip.track_id = track_id
                moved.append(_clip_row(clip))
            timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
            timeline.validate()
            return {"groupId": group_id, "clips": moved}
        if name == "compound_group_retime":
            origin = min((clip.start for clip in members), default=0.0)
            factor = _safe_number(args.get("factor"), "factor", 0.01, 100.0)
            for clip in members:
                clip.start = snap_to_frame(origin + (clip.start - origin) * factor, timeline.fps)
                clip.duration = _safe_number(snap_to_frame(clip.duration * factor, timeline.fps),
                                              "retimed clip duration", 1 / timeline.fps, 86_400)
                clip.playback_rate = _safe_number(clip.playback_rate / factor, "retimed playback speed", 0.0625, 16)
                clip.validate()
            return {"groupId": group_id, "factor": factor, "clips": [_clip_row(clip) for clip in members]}
        if name == "compound_group_update":
            properties = args.get("properties")
            if not isinstance(properties, dict):
                raise HeadlessProductionError("properties must be an object.")
            allowed = {"transform", "canvas", "effects", "transition", "animation", "style"}
            if set(properties) - allowed:
                raise HeadlessProductionError("Compound group updates support transform, canvas, effects, transition, animation and style.")
            for clip in members:
                clip.properties.update(deepcopy(properties))
            return {"groupId": group_id, "updatedClipIds": member_ids}
        raise HeadlessProductionError(f"Unknown compound group operation: {name}")

    def _write_native_key(self, clip: TimelineClip, property_name: str,
                          at: float, value: Any, interpolation: str = "linear") -> dict[str, Any]:
        eases = {
            "linear": [0.0, 0.0, 1.0, 1.0],
            "ease-in": [0.42, 0.0, 1.0, 1.0],
            "ease-out": [0.0, 0.0, 0.58, 1.0],
            "ease-in-out": [0.42, 0.0, 0.58, 1.0],
        }
        if interpolation not in eases:
            raise HeadlessProductionError("interpolation must be linear, ease-in, ease-out or ease-in-out.")
        native = self._native_clip(clip)
        row = {"property": property_name, "at": at, "value": deepcopy(value), "ease": eases[interpolation]}
        native["keys"] = [key for key in native["keys"]
                          if not (key.get("property") == property_name and abs(float(key.get("at", -1)) - at) < 1e-9)]
        native["keys"].append(row)
        native["keys"].sort(key=lambda key: (str(key.get("property", "")), float(key.get("at", 0))))
        keyframes = clip.properties.setdefault("keyframes", {})
        if not isinstance(keyframes, dict):
            raise HeadlessProductionError(f"Clip {clip.clip_id} keyframe data is invalid.")
        values = keyframes.setdefault(property_name, [])
        values[:] = [key for key in values if abs(float(key.get("at", -1)) - at) >= 1e-9]
        values.append({"at": at, "value": deepcopy(value), "interpolation": interpolation})
        values.sort(key=lambda key: float(key["at"]))
        return row

    def _apply_special(self, name, project, timeline, args):
        if name == "timeline_background":
            background = deepcopy(args.get("background", {}))
            if not isinstance(background, dict) or background.get("kind") not in {"none", "blur", "color", "procedural", "image"}:
                raise HeadlessProductionError("background.kind must be none, blur, color, procedural or image.")
            if background["kind"] == "blur":
                background["amount"] = _safe_number(background.get("amount", 0.5), "background.amount", 0, 1)
            elif background["kind"] == "color":
                if not isinstance(background.get("color"), str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", background["color"]):
                    raise HeadlessProductionError("Color background requires a #RRGGBB color.")
            elif background["kind"] == "procedural":
                if not isinstance(background.get("pattern"), dict):
                    raise HeadlessProductionError("Procedural background requires a pattern object.")
            elif background["kind"] == "image":
                if not isinstance(background.get("mediaId"), str):
                    raise HeadlessProductionError("Image background requires mediaId.")
                _asset(project, background["mediaId"])
            project.setdefault("metadata", {})["timeline_background"] = background
            native_document = project.get("metadata", {}).get("concat_bridge", {}).get("document")
            if isinstance(native_document, dict):
                for native_timeline in native_document.get("timelines", []):
                    if isinstance(native_timeline, dict):
                        native_timeline["background"] = deepcopy(background)
            return {"background": background}
        if name == "title_add":
            track_id = str(args.get("trackId") or next((t.track_id for t in timeline.tracks if t.kind == "text"), ""))
            if not track_id:
                track = add_track(timeline, "Titles", kind="text")
                if args.get("_stableTrackId"):
                    track.track_id = str(args["_stableTrackId"])
                    timeline.validate()
                track_id = track.track_id
            stable_id = str(args.get("_stableId") or uuid4())
            text_value = str(args.get("text", "Title"))
            style = deepcopy(args.get("style", {}))
            clip = TimelineClip(asset_id=f"text:{stable_id}", track_id=track_id,
                clip_id=stable_id,
                start=_safe_number(args.get("start", 0), "start", 0),
                duration=_safe_number(args.get("duration", 3), "duration", 1 / timeline.fps),
                kind="text", label=text_value,
                properties={"text": text_value, "style": style,
                             "concat_native_clip": {"text": {**style, "content": text_value}}})
            add_clip(timeline, clip)
            return {"createdId": clip.clip_id}
        if name == "captions_add":
            track_id = str(args.get("trackId") or next((t.track_id for t in timeline.tracks if t.kind == "text"), ""))
            if not track_id:
                track = add_track(timeline, "Captions", kind="text")
                if args.get("_stableTrackId"):
                    track.track_id = str(args["_stableTrackId"])
                    timeline.validate()
                track_id = track.track_id
            created = []
            stable_ids = args.get("_stableIds", [])
            for cue_index, cue in enumerate(args.get("cues", [])):
                start = _safe_number(cue.get("start"), "cue.start", 0)
                end = _safe_number(cue.get("end"), "cue.end", start + 1 / timeline.fps)
                if end <= start:
                    raise HeadlessProductionError("Caption cue end must be after start.")
                stable_id = str(stable_ids[cue_index]) if cue_index < len(stable_ids) else str(uuid4())
                text_value = str(cue.get("text", ""))
                style = deepcopy(args.get("style", {}))
                clip = TimelineClip(asset_id=f"text:{stable_id}", track_id=track_id,
                    clip_id=stable_id,
                    start=start, duration=end - start, kind="text", label=text_value,
                    properties={"text": text_value, "caption": True, "style": style,
                                "concat_native_clip": {"text": {**style, "content": text_value}}})
                add_clip(timeline, clip)
                created.append(clip.clip_id)
            return {"createdIds": created}
        if name == "clip_speed":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            speed = _safe_number(args.get("speed", 1), "speed", 0.0625, 16)
            old_end = clip.end
            new_duration = _safe_number(snap_to_frame(clip.duration * clip.playback_rate / speed, timeline.fps),
                                         "new duration", 1 / timeline.fps, 86_400)
            delta = new_duration - clip.duration
            if delta > 0:
                for other in timeline.clips:
                    if other.track_id == clip.track_id and other.clip_id != clip.clip_id:
                        if other.start < old_end and other.end > old_end:
                            raise HeadlessProductionError("Slowing this clip would overlap another clip on its track.")
                for other in timeline.clips:
                    if other.track_id == clip.track_id and other.clip_id != clip.clip_id and other.start >= old_end:
                        other.start += delta
            clip.duration = new_duration
            clip.playback_rate = speed
            self._native_clip(clip)["speed"] = speed
            clip.validate()
            return {"clip": _clip_row(clip), "durationDelta": delta}
        if name == "clip_transform":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            requested = args.get("transform")
            if not isinstance(requested, dict) or not requested:
                raise HeadlessProductionError("transform must be a non-empty object.")
            aliases = {"offsetX": "x", "offsetY": "y", "flipH": "flip_h", "flipV": "flip_v",
                       "stretchX": "stretch_x", "stretchY": "stretch_y"}
            requested = {aliases.get(key, key): value for key, value in requested.items()}
            bounds = {"scale": (0.05, 8.0), "x": (-1.0, 1.0), "y": (-1.0, 1.0),
                      "rotation": (-180.0, 180.0), "opacity": (0.0, 1.0),
                      "stretch_x": (0.05, 8.0), "stretch_y": (0.05, 8.0)}
            allowed = set(bounds) | {"flip_h", "flip_v"}
            if set(requested) - allowed:
                raise HeadlessProductionError("Unsupported clip transform property.")
            transform = clip.properties.setdefault("transform", {})
            native = self._native_clip(clip)
            mapping = {"scale": "scale", "x": "offsetX", "y": "offsetY",
                       "rotation": "rotation", "opacity": "opacity",
                       "flip_h": "flipH", "flip_v": "flipV",
                       "stretch_x": "stretchX", "stretch_y": "stretchY"}
            for key, value in requested.items():
                if key in bounds:
                    value = _safe_number(value, key, *bounds[key])
                elif type(value) is not bool:
                    raise HeadlessProductionError(f"{key} must be boolean.")
                native[mapping[key]] = value
                if key == "opacity":
                    clip.opacity = float(value)
                transform[key] = value
            return {"clipId": clip.clip_id, "transform": transform, "native": native}
        if name == "clip_frame":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            if clip.kind not in {"image", "video"}:
                raise HeadlessProductionError("Framing requires an image or video clip.")
            asset = _asset(project, clip.asset_id)
            source_width, source_height = int(asset.get("width") or 0), int(asset.get("height") or 0)
            settings = project.get("settings", {})
            frame_width, frame_height = int(settings.get("width") or 0), int(settings.get("height") or 0)
            if min(source_width, source_height, frame_width, frame_height) <= 0:
                raise HeadlessProductionError("Framing requires source and project dimensions.")
            mode = args.get("mode", "fill")
            if mode in {"contain", "fit"}:
                mode = "fit"
                scale = min(frame_width / source_width, frame_height / source_height)
            elif mode in {"cover", "fill"}:
                mode = "fill"
                scale = max(frame_width / source_width, frame_height / source_height)
            else:
                raise HeadlessProductionError("mode must be fit or fill.")
            focal_x = _safe_number(args.get("focalX", 0.5), "focalX", 0, 1)
            focal_y = _safe_number(args.get("focalY", 0.5), "focalY", 0, 1)
            at = _safe_number(args.get("at", 0.0), "at", 0, 1)
            native = self._native_clip(clip)
            fitted = min(frame_width / source_width, frame_height / source_height)
            fitted_width = max(1.0, round(source_width * fitted))
            fitted_height = max(1.0, round(source_height * fitted))
            rotation = float(native.get("rotation", 0.0))
            dx = (focal_x - 0.5) * fitted_width * scale
            dy = (focal_y - 0.5) * fitted_height * scale
            from math import cos, radians, sin
            angle = radians(rotation)
            offset_x = -(dx * cos(angle) - dy * sin(angle)) / frame_width
            offset_y = -(dx * sin(angle) + dy * cos(angle)) / frame_height
            self._write_native_key(clip, "scale", at, scale)
            self._write_native_key(clip, "offsetX", at, offset_x)
            self._write_native_key(clip, "offsetY", at, offset_y)
            clip.properties["framing"] = {"mode": mode, "scale": scale, "at": at,
                                          "focalX": focal_x, "focalY": focal_y,
                                          "offsetX": offset_x, "offsetY": offset_y}
            return {"clipId": clip.clip_id, "framing": clip.properties["framing"]}
        if name == "clip_mask":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            mask = deepcopy(args.get("mask"))
            native = self._native_clip(clip)
            if mask is None:
                native.pop("mask", None)
                clip.properties.pop("mask", None)
            else:
                if not isinstance(mask, dict):
                    raise HeadlessProductionError("mask must be an object or null.")
                if set(mask) - {"shape", "x", "y", "width", "height", "rotation",
                                "roundness", "feather", "expansion", "opacity", "invert"}:
                    raise HeadlessProductionError("Unsupported clip mask property.")
                shape = mask.get("shape", "circle")
                if shape not in {"linear", "mirror", "circle", "rectangle", "heart", "star"}:
                    raise HeadlessProductionError("Unsupported clip mask shape.")
                normalized = {
                    "shape": shape,
                    "x": _safe_number(mask.get("x", 0), "mask.x", -2, 2),
                    "y": _safe_number(mask.get("y", 0), "mask.y", -2, 2),
                    "width": _safe_number(mask.get("width", {
                        "linear": 1.0, "mirror": 1.0, "rectangle": 0.8,
                        "circle": 0.66, "heart": 0.66, "star": 0.66,
                    }[shape]), "mask.width", 0.01, 4),
                    "height": _safe_number(mask.get("height", {
                        "linear": 1.0, "mirror": 0.33, "rectangle": 0.5,
                        "circle": 0.66, "heart": 0.66, "star": 0.66,
                    }[shape]), "mask.height", 0.01, 4),
                    "rotation": _safe_number(mask.get("rotation", 0), "mask.rotation", -360, 360),
                    "roundness": _safe_number(mask.get("roundness", 0), "mask.roundness", 0, 1),
                    "feather": _safe_number(mask.get("feather", 0), "mask.feather", 0, 1),
                    "expansion": _safe_number(mask.get("expansion", 0), "mask.expansion", -1, 1),
                    "opacity": _safe_number(mask.get("opacity", 1), "mask.opacity", 0, 1),
                    "invert": mask.get("invert", False),
                }
                if type(normalized["invert"]) is not bool:
                    raise HeadlessProductionError("mask.invert must be boolean.")
                native["mask"] = normalized
                clip.properties["mask"] = normalized
                mask = normalized
            return {"clipId": clip.clip_id, "mask": mask}
        if name == "clip_stabilize":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            if clip.kind != "video":
                raise HeadlessProductionError("Stabilization is available only for video clips.")
            enabled = args.get("enabled", True)
            if type(enabled) is not bool:
                raise HeadlessProductionError("enabled must be boolean.")
            native = self._native_clip(clip)
            if not enabled:
                native.pop("stabilize", None)
                clip.properties.pop("stabilization", None)
                return {"clipId": clip.clip_id, "enabled": False, "renderApplied": False}
            settings = args.get("settings", {})
            if not isinstance(settings, dict) or set(settings) - {"smoothness", "maxZoom", "tripod", "keepRotation"}:
                raise HeadlessProductionError("Unsupported stabilization setting.")
            stabilization = {
                "smoothness": _safe_number(settings.get("smoothness", 0.5), "smoothness", 0.0, 1.0),
                "maxZoom": _safe_number(settings.get("maxZoom", 1.2), "maxZoom", 1.0, 1.5),
                "tripod": bool(settings.get("tripod", False)),
                "keepRotation": bool(settings.get("keepRotation", False)),
            }
            if type(settings.get("tripod", False)) is not bool or type(settings.get("keepRotation", False)) is not bool:
                raise HeadlessProductionError("tripod and keepRotation must be boolean.")
            native["stabilize"] = stabilization
            clip.properties["stabilization"] = {"enabled": True, "settings": stabilization}
            return {"clipId": clip.clip_id, "stabilization": stabilization, "renderApplied": False}
        if name == "keyframe_set":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            prop = str(args.get("property", ""))
            aliases = {"x": "offsetX", "y": "offsetY", "offset_x": "offsetX", "offset_y": "offsetY",
                       "stretch_x": "stretchX", "stretch_y": "stretchY", "flip_h": "flipH", "flip_v": "flipV"}
            prop = aliases.get(prop, prop)
            allowed = {"scale", "offsetX", "offsetY", "rotation", "opacity", "volume",
                       "speed", "stretchX", "stretchY", "flipH", "flipV"}
            if prop not in allowed:
                raise HeadlessProductionError("Unsupported native keyframe property.")
            at = _safe_number(args.get("at"), "at", 0, 1)
            value = args.get("value")
            if prop in {"flipH", "flipV"}:
                if type(value) is not bool:
                    raise HeadlessProductionError(f"{prop} keyframe value must be boolean.")
            else:
                bounds = {"scale": (0.05, 8.0), "offsetX": (-1.0, 1.0), "offsetY": (-1.0, 1.0),
                          "rotation": (-360.0, 360.0), "opacity": (0.0, 1.0),
                          "volume": (0.0, 4.0), "speed": (0.0625, 16.0),
                          "stretchX": (0.05, 8.0), "stretchY": (0.05, 8.0)}
                value = _safe_number(value, f"{prop} value", *bounds[prop])
            interpolation = str(args.get("interpolation", "linear"))
            row = self._write_native_key(clip, prop, at, value, interpolation)
            return {"clipId": clip.clip_id, "property": prop,
                    "keyframe": row, "keyframes": clip.properties["keyframes"][prop]}
        if name == "keyframe_clear":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            prop = str(args.get("property", ""))
            aliases = {"x": "offsetX", "y": "offsetY", "offset_x": "offsetX", "offset_y": "offsetY"}
            prop = aliases.get(prop, prop)
            native = self._native_clip(clip)
            keys = clip.properties.setdefault("keyframes", {})
            if prop:
                removed = keys.pop(prop, None)
                native["keys"] = [key for key in native["keys"] if key.get("property") != prop]
                did_remove = removed is not None
            else:
                did_remove = bool(keys or native["keys"])
                keys.clear()
                native["keys"] = []
            return {"clipId": clip.clip_id, "removed": did_remove}
        if name == "effect_layer_add":
            track = next((t for t in timeline.tracks if t.track_id == args.get("trackId")), None)
            if track is None:
                track = add_track(timeline, str(args.get("trackName", "Effects")), kind="overlay")
                if args.get("_stableTrackId"):
                    track.track_id = str(args["_stableTrackId"])
                    timeline.validate()
            stable_id = str(args.get("_stableId") or uuid4())
            effect_id = str(args.get("effect", ""))
            if not effect_id.startswith("concat."):
                raise HeadlessProductionError("Effect layers require a native concat.* effect ID.")
            effect_settings = deepcopy(args.get("settings", {}))
            if not isinstance(effect_settings, dict):
                raise HeadlessProductionError("Effect settings must be an object.")
            clip = TimelineClip(asset_id=f"effect:{stable_id}", track_id=track.track_id,
                clip_id=stable_id,
                start=_safe_number(args.get("start", 0), "start", 0),
                duration=_safe_number(args.get("duration", timeline.duration or 1), "duration", 1 / timeline.fps),
                kind="overlay", label=effect_id,
                properties={"effect": effect_id, "settings": effect_settings,
                             "concat_native_clip": {"videoEffects": [
                                 {"id": effect_id, "params": effect_settings, "enabled": True, "keys": {}}
                             ]}})
            add_clip(timeline, clip)
            return {"createdId": clip.clip_id}
        if name == "effect_key_set":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            effect_id = str(args.get("effect", ""))
            key_name = str(args.get("key", ""))
            if not effect_id.startswith("concat.") or not key_name:
                raise HeadlessProductionError("effect_key_set requires a native concat.* effect and a parameter key.")
            at = _safe_number(args.get("at", 0), "at", 0, 1)
            value = _safe_number(args.get("value"), "value")
            native = self._native_clip(clip)
            effects = native.setdefault("videoEffects", [])
            if not isinstance(effects, list) or any(not isinstance(row, dict) for row in effects):
                raise HeadlessProductionError("Native effect chain is invalid.")
            effect = next((row for row in effects if row.get("id") == effect_id), None)
            if effect is None:
                effect = {"id": effect_id, "params": {}, "enabled": True, "keys": {}}
                effects.append(effect)
            effect_keys = effect.setdefault("keys", {})
            if not isinstance(effect_keys, dict):
                raise HeadlessProductionError("Native effect keyframe data is invalid.")
            effect_keys.setdefault(key_name, [])
            key_rows = effect_keys[key_name]
            if not isinstance(key_rows, list):
                raise HeadlessProductionError("Native effect parameter keys must be an array.")
            key_rows[:] = [row for row in key_rows if abs(float(row.get("at", -1)) - at) >= 1e-9]
            key_rows.append({"at": at, "value": value, "ease": [0.0, 0.0, 1.0, 1.0]})
            key_rows.sort(key=lambda row: row["at"])
            return {"clipId": clip.clip_id, "effect": effect_id, "key": key_name, "keyframes": key_rows}
        if name == "overlay_gradient_edit":
            clip = find_clip(timeline, str(args.get("clipId", "")))
            gradient = deepcopy(args.get("gradient", {}))
            if not isinstance(gradient, dict):
                raise HeadlessProductionError("gradient must be an object.")
            native = self._native_clip(clip)
            native_applied = False
            if gradient.get("kind") in {"none", "blur", "color", "procedural", "image"}:
                native["background"] = gradient
                native_applied = True
            elif {"style", "color", "accent"}.issubset(gradient):
                native["background"] = {"kind": "procedural", "pattern": gradient}
                native_applied = True
            clip.properties["gradient"] = gradient
            return {"clipId": clip.clip_id, "gradient": gradient,
                    "nativeBackgroundApplied": native_applied, "assetRasterized": False}
        raise HeadlessProductionError(f"Special operation is not implemented: {name}")

    def _resolve_batch_targets(self, operation: dict[str, Any],
                               project: dict[str, Any], timeline: TimelineDocument) -> dict[str, Any]:
        action = str(operation.get("action", ""))
        if action not in {"bulk_animation", "bulk_transition", "bulk_effects", "bulk_adjustment", "bulk_canvas"}:
            return operation
        if operation.get("clipIds") is not None and operation.get("target") is not None:
            raise HeadlessProductionError("Supply clipIds or target, not both.")
        if operation.get("clipIds") is not None:
            ids = operation.get("clipIds")
            if not isinstance(ids, list) or not ids or any(not isinstance(item, str) for item in ids):
                raise HeadlessProductionError("clipIds must be a non-empty array of clip IDs.")
            if len(set(ids)) != len(ids):
                raise HeadlessProductionError("clipIds must not contain duplicates.")
        else:
            target = operation.get("target")
            if not isinstance(target, dict) or not target:
                raise HeadlessProductionError(f"{action} requires clipIds or a target filter.")
            if target.get("selectedOnly"):
                raise HeadlessProductionError("Headless editing has no GUI selection; use clipIds or a track/time target.")
            kind = target.get("kind", "both")
            if kind not in {"image", "video", "both", "text", "audio", "shape", "layer", "any"}:
                raise HeadlessProductionError("Unsupported batch target kind.")
            track_id = target.get("trackId")
            start = _safe_number(target["start"], "target.start", 0) if "start" in target else None
            end = _safe_number(target["end"], "target.end", 0) if "end" in target else None
            if start is not None and end is not None and end < start:
                raise HeadlessProductionError("target.end must not be before target.start.")
            ids = []
            for clip in timeline.clips:
                kind_match = (True if kind == "any" else clip.kind in {"image", "video"} if kind == "both" else kind == clip.kind)
                if clip.properties.get("concat_native_clip", {}).get("canvasOwner") or not kind_match or track_id is not None and clip.track_id != track_id:
                    continue
                if start is not None and clip.end < start or end is not None and clip.start > end:
                    continue
                ids.append(clip.clip_id)
        groups = _compound_groups(project)
        compound = operation.get("compoundGroupId")
        if compound is not None:
            if not isinstance(compound, str) or compound not in groups:
                raise HeadlessProductionError("compoundGroupId must reference an existing compound group.")
            members = set(_compound_clip_ids(project, compound))
            if not set(ids).issubset(members):
                raise HeadlessProductionError("Batch target includes clips outside the requested compound group.")
        if action in {"bulk_animation", "bulk_transition", "bulk_effects", "bulk_adjustment", "bulk_color_grade", "bulk_canvas"}:
            invalid_kind = [clip_id for clip_id in ids if find_clip(timeline, clip_id).kind not in {"image", "video"}]
            if invalid_kind:
                raise HeadlessProductionError(f"{action} only supports image/video clips.")
        if action == "bulk_canvas" or action == "bulk_adjustment" and operation.get("mode") == "canvas":
            if compound is not None or any(find_clip(timeline, clip_id).properties.get("compound_group_id") for clip_id in ids):
                raise HeadlessProductionError("Canvas layout requires ungrouped media.")
        for clip_id in ids:
            if find_clip(timeline, clip_id).properties.get("concat_native_clip", {}).get("canvasOwner"):
                raise HeadlessProductionError("Canvas companion clips are protected; target their source clip.")
        return {**operation, "clipIds": ids}

    @staticmethod
    def _native_clip(clip: TimelineClip) -> dict[str, Any]:
        native = clip.properties.setdefault("concat_native_clip", {})
        if not isinstance(native, dict):
            raise HeadlessProductionError(f"Clip {clip.clip_id} has invalid native Concat metadata.")
        native.setdefault("keys", [])
        if not isinstance(native["keys"], list) or any(not isinstance(key, dict) for key in native["keys"]):
            raise HeadlessProductionError(f"Clip {clip.clip_id} native keyframe data is invalid.")
        return native

    @staticmethod
    def _native_keyed(clip: TimelineClip, native: dict[str, Any], property_name: str) -> bool:
        if any(key.get("property") == property_name for key in native.get("keys", []) if isinstance(key, dict)):
            return True
        keyframes = clip.properties.get("keyframes", {})
        return bool(keyframes.get(property_name)) if isinstance(keyframes, dict) else False

    def _clear_generated_motion(self, clip: TimelineClip, native: dict[str, Any]) -> bool:
        generated = clip.properties.pop("headless_generated_motion", [])
        if not generated:
            return False
        signatures = {(key.get("property"), round(float(key.get("at", -1)), 9), float(key.get("value", 0)))
                      for key in generated if isinstance(key, dict)}
        native["keys"] = [key for key in native.get("keys", [])
                          if (key.get("property"), round(float(key.get("at", -1)), 9), float(key.get("value", 0))) not in signatures]
        keyframes = clip.properties.setdefault("keyframes", {})
        for property_name, at, value in signatures:
            if property_name in keyframes:
                keyframes[property_name] = [
                    key for key in keyframes[property_name]
                    if not (round(float(key.get("at", -1)), 9) == at and float(key.get("value", 0)) == value)
                ]
                if not keyframes[property_name]:
                    keyframes.pop(property_name, None)
        return True

    def _basic_motion_keys(self, clip: TimelineClip, preset_index: int,
                           settings: dict[str, Any], frame: float) -> list[dict[str, Any]]:
        presets = {
            6: ("motion.push-in", "scale"),
            7: ("motion.pan-right", "offsetX"),
            8: ("motion.fade-in", "opacity"),
            37: ("motion.push-out", "scale"),
            38: ("motion.pan-left", "offsetX"),
            39: ("motion.pan-up", "offsetY"),
            40: ("motion.pan-down", "offsetY"),
            41: ("motion.fade-out", "opacity"),
            42: ("motion.rotate-left", "rotation"),
            43: ("motion.rotate-right", "rotation"),
            44: ("motion.opacity-pulse", "opacity"),
        }
        from .physics_motion import PHYSICS, physics_keys
        from .path_motion import PATHS, PROPERTIES, path_keys
        if preset_index in PATHS:
            native = self._native_clip(clip)
            transform = clip.properties.get("transform", {})
            base = {key: float(native.get(key, transform.get(alias, default)))
                    for key, alias, default in (("scale", "scale", 1.), ("offsetX", "x", 0.),
                        ("offsetY", "y", 0.), ("opacity", "opacity", clip.opacity))}
            if any(self._native_keyed(clip, native, key) for key in PROPERTIES):
                raise HeadlessProductionError("Authored keyframes are protected.")
            try:
                return path_keys(preset_index, base, clip.duration, frame, settings)
            except ValueError as exc:
                raise HeadlessProductionError(str(exc)) from exc
        if preset_index in PHYSICS:
            native = self._native_clip(clip)
            transform = clip.properties.get("transform", {})
            base = {key: float(native.get(key, transform.get(alias, default)))
                    for key, alias, default in (("scale", "scale", 1.), ("offsetX", "x", 0.),
                        ("offsetY", "y", 0.), ("rotation", "rotation", 0.))}
            if any(self._native_keyed(clip, native, key) for key in PHYSICS[preset_index][1]):
                raise HeadlessProductionError("Authored keyframes are protected.")
            try:
                return physics_keys(preset_index, base, clip.duration, frame, settings)
            except ValueError as exc:
                raise HeadlessProductionError(str(exc)) from exc
        if preset_index not in presets:
            raise HeadlessProductionError("This animation preset requires the upstream motion catalogue provider.")
        if clip.kind not in {"image", "video"}:
            raise HeadlessProductionError("Basic motion presets require image or video clips.")
        native = self._native_clip(clip)
        preset_id, property_name = presets[preset_index]
        if self._native_keyed(clip, native, property_name):
            raise HeadlessProductionError(f"Clip {clip.clip_id} already has authored {property_name} keys.")
        if set(settings) - {"strength", "duration", "speed"}:
            raise HeadlessProductionError("Basic animation settings support strength, duration and speed.")
        strength = _safe_number(settings.get("strength", 1.0), "strength", 0.1, 2.0)
        last = ceil(clip.duration / frame - 1e-9) - 1
        if last < 1:
            raise HeadlessProductionError("Motion preset requires at least two visible frames.")
        # The minimum useful duration is one visible frame, not 10% of a clip.
        # This allows short in/out phases even when the source clip is very long.
        minimum_duration_factor = min(1.0, frame / clip.duration)
        default_duration = 0.1 if preset_index == 41 else 1.0
        duration_factor = _safe_number(
            settings.get("duration", default_duration), "duration", minimum_duration_factor, 1.0
        )
        speed = _safe_number(settings.get("speed", 1.0), "speed", 0.25, 3.0)
        transform = clip.properties.get("transform", {})
        if not isinstance(transform, dict):
            transform = {}
        scale = float(native.get("scale", transform.get("scale", 1.0)))
        offset_x = float(native.get("offsetX", transform.get("x", 0.0)))
        offset_y = float(native.get("offsetY", transform.get("y", 0.0)))
        rotation = float(native.get("rotation", transform.get("rotation", 0.0)))
        opacity = float(native.get("opacity", clip.opacity))
        base = {
            "scale": scale, "offsetX": offset_x, "offsetY": offset_y,
            "rotation": rotation, "opacity": opacity,
        }
        if preset_index == 6:
            first, final = scale, min(scale * 1.18, 8.0)
        elif preset_index == 7:
            first, final = offset_x, min(offset_x + 0.08, 1.0)
        elif preset_index == 8:
            first, final = 0.0, opacity
        elif preset_index == 37:
            first, final = min(scale * (1.0 + 0.18 * strength), 8.0), scale
        elif preset_index == 38:
            first, final = offset_x, max(offset_x - 0.08, -1.0)
        elif preset_index == 39:
            first, final = offset_y, max(offset_y - 0.08, -1.0)
        elif preset_index == 40:
            first, final = offset_y, min(offset_y + 0.08, 1.0)
        elif preset_index == 41:
            first, final = opacity, 0.0
        elif preset_index == 42:
            first, final = rotation, max(rotation - 12.0, -360.0)
        elif preset_index == 43:
            first, final = rotation, min(rotation + 12.0, 360.0)
        else:
            first, final = opacity, opacity * 0.65
        if preset_index == 37:
            strength = 1.0
        final = first + (final - first) * strength
        if property_name == "scale":
            final = min(8.0, max(0.05, final))
        elif property_name == "opacity":
            final = min(1.0, max(0.0, final))
        elif property_name == "rotation":
            final = min(360.0, max(-360.0, final))
        else:
            final = min(1.0, max(-1.0, final))
        end_frame = max(1, min(last, int(round(last * duration_factor / speed))))
        if preset_index == 41:
            # Fade-out is an OUT phase: hold the original value until its
            # requested duration window, then fade to zero at the clip tail.
            start_frame = max(0, last - end_frame)
            start_at = start_frame * frame / clip.duration
            end_at = last * frame / clip.duration
        else:
            start_at = 0.0
            end_at = end_frame * frame / clip.duration
        linear = [0.0, 0.0, 1.0, 1.0]
        ease = [0.42, 0.0, 0.58, 1.0]
        points = [{"at": start_at, "value": first, "ease": linear},
                  {"at": end_at, "value": final, "ease": ease}]
        if preset_index == 44:
            if end_frame < 2:
                raise HeadlessProductionError("Opacity pulse requires at least three visible frames.")
            middle = max(1, min(end_frame - 1, int(round(end_frame / 2))))
            points = [
                {"at": 0.0, "value": first, "ease": linear},
                {"at": middle * frame / clip.duration, "value": final, "ease": ease},
                {"at": end_at, "value": first, "ease": ease},
            ]
        return [{"property": property_name, **point} for point in points]

    def _validate_color_grade_settings(self, preset_id: str, settings: dict[str, Any]) -> dict[str, float]:
        """Validate colour controls against the bundled native effect manifest.

        Curve coordinates use the upstream flat parameter convention:
        luma.0.x, luma.0.y, luma.1.x, luma.1.y (and red/green/blue).
        """
        if not isinstance(settings, dict) or not settings:
            raise HeadlessProductionError("Color grading requires a non-empty settings object.")

        if preset_id not in {"concat.adjust", "concat.curves"} and not preset_id.startswith("concat.lut-"):
            raise HeadlessProductionError(f"Unsupported native colour-grade preset: {preset_id}")
        if not re.fullmatch(r"concat\.[a-z0-9-]+", preset_id):
            raise HeadlessProductionError("Invalid native colour-grade preset ID.")

        parameter_rows: list[dict[str, Any]] = []
        manifest_path = Path(__file__).with_name("data") / "effects" / f"{preset_id}.toml"
        if manifest_path.is_file():
            try:
                manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
                parameter_rows = manifest.get("param", [])
            except (OSError, tomllib.TOMLDecodeError) as exc:
                raise HeadlessProductionError(f"Cannot read colour effect manifest: {preset_id}") from exc
        elif preset_id.startswith("concat.lut-"):
            lut_path = Path(__file__).with_name("data") / "cinematic_luts.json"
            try:
                lut_rows = json.loads(lut_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise HeadlessProductionError("Cannot read the cinematic LUT catalogue.") from exc
            lut = next((row for row in lut_rows if isinstance(row, dict) and row.get("id") == preset_id), None)
            if lut is None:
                raise HeadlessProductionError(f"Unknown cinematic LUT: {preset_id}")
            parameter_rows = lut.get("params", [])
        else:
            raise HeadlessProductionError(f"Unsupported native colour-grade preset: {preset_id}")

        parameters = {
            str(row.get("key")): row for row in parameter_rows
            if isinstance(row, dict) and row.get("key")
        }
        curve_names = {
            key for key, row in parameters.items() if row.get("type") == "curve"
        }
        normalized: dict[str, float] = {}
        curve_points: dict[str, dict[int, dict[str, float]]] = {}
        for key, value in settings.items():
            parameter = parameters.get(key)
            wheel = re.fullmatch(r"(lift|gamma|gain)\.([xym])", str(key))
            if wheel and parameters.get(wheel.group(1), {}).get("type") == "wheel":
                normalized[str(key)] = _safe_number(value, str(key), -1, 1)
                continue
            if parameter is not None:
                if parameter.get("type") == "wheel":
                    # The Studio scalar Lift/Gamma/Gain controls are master
                    # luminance; the native renderer expects the .m channel.
                    normalized[f"{key}.m"] = _safe_number(value, key, parameter.get("min"), parameter.get("max"))
                    continue
                if parameter.get("type") == "curve":
                    raise HeadlessProductionError(
                        f"{key} is a curve; provide point coordinates such as {key}.0.x and {key}.0.y."
                    )
                normalized[key] = _safe_number(
                    value, key, parameter.get("min"), parameter.get("max")
                )
                continue
            match = re.fullmatch(r"(luma|red|green|blue)\.(\d{1,2})\.(x|y)", str(key))
            if not match or match.group(1) not in curve_names:
                raise HeadlessProductionError(f"Unknown colour-grade parameter: {key}")
            channel, point_text, axis = match.groups()
            point_index = int(point_text)
            if point_index > 15:
                raise HeadlessProductionError("Curve point indexes must be between 0 and 15.")
            coordinate = _safe_number(value, str(key), 0.0, 1.0)
            normalized[str(key)] = coordinate
            curve_points.setdefault(channel, {}).setdefault(point_index, {})[axis] = coordinate

        for channel, points in curve_points.items():
            ordered = sorted(points.items())
            if len(ordered) < 2:
                raise HeadlessProductionError(f"{channel} curve requires at least two points.")
            if any(set(point.keys()) != {"x", "y"} for _, point in ordered):
                raise HeadlessProductionError(f"Every {channel} curve point requires both x and y.")
            x_values = [point["x"] for _, point in ordered]
            if any(right <= left for left, right in zip(x_values, x_values[1:])):
                raise HeadlessProductionError(f"{channel} curve x coordinates must increase strictly.")
        return normalized

    def _apply_batch_preset(self, action: str, operation: dict[str, Any],
                            project: dict[str, Any], timeline: TimelineDocument) -> dict[str, Any]:
        mode = str(operation.get("mode", ""))
        ids = operation.get("clipIds", [])
        changed: list[str] = []
        skipped: list[str] = []
        if action == "bulk_adjustment":
            if mode in {"set", "canvas"}:
                settings = operation.get("settings")
                if not isinstance(settings, dict) or not settings:
                    raise HeadlessProductionError("Supply non-empty adjustment settings.")
                allowed = {"scale", "x", "y", "rotation", "opacity", "flip_h", "flip_v"}
                if set(settings) - allowed or any(value is None for value in settings.values()):
                    raise HeadlessProductionError("Unsupported or null adjustment setting.")
                bounds = {"scale": (0.05, 8.0), "x": (-1.0, 1.0), "y": (-1.0, 1.0),
                          "rotation": (-180.0, 180.0), "opacity": (0.0, 1.0)}
                if mode == "canvas" and set(settings) - {"scale", "x", "y"}:
                    raise HeadlessProductionError("Canvas adjustment accepts scale, x and y only.")
                for key, bounds_pair in bounds.items():
                    if key in settings:
                        _safe_number(settings[key], key, *bounds_pair)
                for key in ("flip_h", "flip_v"):
                    if key in settings and type(settings[key]) is not bool:
                        raise HeadlessProductionError(f"{key} must be boolean.")
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    native = self._native_clip(clip)
                    transform = clip.properties.setdefault("transform", {})
                    mappings = {"scale": "scale", "x": "offsetX", "y": "offsetY",
                                "rotation": "rotation", "opacity": "opacity",
                                "flip_h": "flipH", "flip_v": "flipV"}
                    did_change = False
                    for key, value in settings.items():
                        native_key = mappings[key]
                        if self._native_keyed(clip, native, native_key):
                            continue
                        native[native_key] = value
                        if key == "opacity":
                            clip.opacity = float(value)
                        elif key in {"scale", "x", "y", "rotation"}:
                            transform[key] = value
                        did_change = True
                    if did_change:
                        changed.append(clip_id)
                    else:
                        skipped.append(clip_id)
            elif mode == "background":
                # SceneBuilder's Canvas effect is per original picture on the lowest
                # media lane, not Gaussian blur applied to the foreground picture.
                preset = operation.get("presetId")
                settings = operation.get("settings", {})
                if not isinstance(settings, dict):
                    raise HeadlessProductionError("Canvas effect settings must be an object.")
                if preset == "none" and not settings:
                    background = {"kind": "none"}
                elif preset == "blur" and set(settings) <= {"softness"}:
                    background = {"kind": "blur", "amount": _safe_number(
                        settings.get("softness", 50), "Canvas softness", 0, 100) / 100}
                elif preset == "color" and set(settings) <= {"color"}:
                    color = settings.get("color", "#ffffff")
                    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                        raise HeadlessProductionError("Canvas color must be #RRGGBB.")
                    background = {"kind": "color", "color": color.lower()}
                else:
                    raise HeadlessProductionError("Unsupported Canvas effect or settings.")
                from .canvas_presets import background_targets
                eligible = background_targets(timeline)
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    if clip_id not in eligible:
                        skipped.append(clip_id)
                        continue
                    native = self._native_clip(clip)
                    # Remove retained aliases that otherwise override the native
                    # background on the exported worker manifest.
                    for field in ("background_color", "background"):
                        clip.properties.pop(field, None)
                    native["background"] = deepcopy(background)
                    changed.append(clip_id)
            elif mode in {"fit", "fill"}:
                if operation.get("settings") is not None:
                    raise HeadlessProductionError("Fit/Fill do not accept settings.")
                at = _safe_number(operation.get("at", 0.0), "at", 0.0, 1.0)
                focal_x = _safe_number(operation["focalX"], "focalX", 0.0, 1.0) if "focalX" in operation else 0.5
                focal_y = _safe_number(operation["focalY"], "focalY", 0.0, 1.0) if "focalY" in operation else 0.5
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    clip.properties["framing"] = {"mode": mode, "at": at, "focalX": focal_x, "focalY": focal_y}
                    self._native_clip(clip)["framing"] = deepcopy(clip.properties["framing"])
                    changed.append(clip_id)
            else:
                raise HeadlessProductionError("Unsupported bulk_adjustment mode.")
        elif action == "bulk_canvas":
            if mode == "remove":
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    native = self._native_clip(clip)
                    had = "canvasPreset" in native
                    from .canvas_presets import remove_owned
                    try:
                        remove_owned(timeline, clip)
                    except ValueError as exc:
                        raise HeadlessProductionError(str(exc)) from exc
                    (changed if had else skipped).append(clip_id)
            elif mode == "apply":
                preset = args_number = operation.get("presetNumber")
                if isinstance(preset, bool) or not isinstance(preset, int) or preset < 1:
                    raise HeadlessProductionError("Canvas apply requires a positive presetNumber.")
                settings = operation.get("settings", {})
                if not isinstance(settings, dict):
                    raise HeadlessProductionError("Canvas settings must be an object.")
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    native = self._native_clip(clip)
                    from .canvas_presets import CANVAS, apply_canvas, remove_owned, canvas_settings, shifted_center_y
                    if preset in CANVAS:
                        try:
                            apply_canvas(project, timeline, clip, preset, settings)
                        except ValueError as exc:
                            raise HeadlessProductionError(str(exc)) from exc
                        changed.append(clip_id)
                        continue
                    if preset not in {7, 8}:
                        raise HeadlessProductionError("Unsupported Canvas preset.")
                    try:
                        percent, position = canvas_settings(settings, default_size=100.)
                        remove_owned(timeline, clip)
                    except ValueError as exc:
                        raise HeadlessProductionError(str(exc)) from exc
                    native["canvasPreset"] = {"presetNumber": preset, "settings": deepcopy(settings)}
                    if preset in {7, 8}:
                        # SceneBuilder Cinema Frame / Editorial Panel: these two
                        # layouts require no additional shape or overlay clips.
                        x, y, w, h, color = (
                            (.025, .145, .95, .71, "#050505") if preset == 7 else
                            (.38, .08, .56, .84, "#f1e7dc")
                        )
                        asset = _asset(project, clip.asset_id)
                        sw, sh = float(asset.get("width") or 0), float(asset.get("height") or 0)
                        cw, ch = float(project["settings"]["width"]), float(project["settings"]["height"])
                        if min(sw, sh) <= 0:
                            raise HeadlessProductionError("Probe media dimensions before applying Canvas presets.")
                        fit = min(cw / sw, ch / sh)
                        scale = min(w * cw / (sw * fit), h * ch / (sh * fit))
                        cx, cy = x + w / 2, y + h / 2
                        scale = min(scale * percent / 100,
                                    2 * min(cx, 1-cx) * cw / (sw*fit),
                                    2 * min(cy, 1-cy) * ch / (sh*fit))
                        cy = shifted_center_y(cy, sh * fit * scale / ch, position)
                        keys = ("canvasViewportV1", "background", "canvasRole", "background_color", "mask")
                        clip.properties.setdefault("headless_canvas_original", {
                            "native": {k: deepcopy(native[k]) for k in keys if k in native},
                            "properties": {k: deepcopy(clip.properties[k]) for k in keys if k in clip.properties},
                        })
                        native["canvasViewportV1"] = {
                            "version": 1, "scale": scale,
                            "x": cx - .5, "y": cy - .5,
                            "width": sw * fit * scale / cw, "height": sh * fit * scale / ch, "rotation": 0, "radius": 0,
                        }
                        native["background"] = {"kind": "color", "color": color}
                        native["canvasRole"] = "backdrop"
                        for key in ("canvasViewportV1", "background", "canvasRole", "background_color"):
                            clip.properties.pop(key, None)
                    clip.properties["canvas"] = deepcopy(native["canvasPreset"])
                    changed.append(clip_id)
            else:
                raise HeadlessProductionError("Unsupported bulk_canvas mode.")
        elif action == "bulk_color_grade":
            preset_id = str(operation.get("presetId") or "concat.adjust")
            if mode == "reset":
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    native = self._native_clip(clip)
                    effects = native.setdefault("videoEffects", [])
                    if not isinstance(effects, list) or any(not isinstance(effect, dict) for effect in effects):
                        raise HeadlessProductionError(f"Clip {clip_id} native effect chain is invalid.")
                    remaining = [
                        effect for effect in effects
                        if not (
                            effect.get("id") in {"concat.adjust", "concat.curves"}
                            or str(effect.get("id", "")).startswith(("concat.lut-", "concat.look."))
                        )
                    ]
                    if len(remaining) != len(effects):
                        native["videoEffects"] = remaining
                        clip.properties["videoEffects"] = deepcopy(remaining)
                        changed.append(clip_id)
                    else:
                        skipped.append(clip_id)
            elif mode == "remove":
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    native = self._native_clip(clip)
                    effects = native.setdefault("videoEffects", [])
                    if not isinstance(effects, list) or any(not isinstance(effect, dict) for effect in effects):
                        raise HeadlessProductionError(f"Clip {clip_id} native effect chain is invalid.")
                    remaining = [effect for effect in effects if effect.get("id") != preset_id]
                    if len(remaining) != len(effects):
                        native["videoEffects"] = remaining
                        clip.properties["videoEffects"] = deepcopy(remaining)
                        changed.append(clip_id)
                    else:
                        skipped.append(clip_id)
            elif mode == "apply":
                requested = operation.get("settings")
                if not isinstance(requested, dict) or not requested:
                    raise HeadlessProductionError("bulk_color_grade apply requires non-empty settings.")
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    native = self._native_clip(clip)
                    effects = native.setdefault("videoEffects", [])
                    if not isinstance(effects, list) or any(not isinstance(effect, dict) for effect in effects):
                        raise HeadlessProductionError(f"Clip {clip_id} native effect chain is invalid.")
                    existing = next((effect for effect in effects if effect.get("id") == preset_id), {})
                    existing_params = existing.get("params", {})
                    if not isinstance(existing_params, dict):
                        raise HeadlessProductionError(f"Clip {clip_id} has invalid {preset_id} parameters.")
                    merged = {**deepcopy(existing_params), **deepcopy(requested)}
                    settings = self._validate_color_grade_settings(preset_id, merged)
                    effect = {**deepcopy(existing), "id": preset_id, "params": settings, "enabled": True}
                    updated = [row for row in effects if row.get("id") != preset_id] + [effect]
                    native["videoEffects"] = updated
                    # The browser preview reads this mirror to display its explicit
                    # "colour effect pending" notice; native Concat data remains authoritative.
                    clip.properties["videoEffects"] = deepcopy(updated)
                    changed.append(clip_id)
            else:
                raise HeadlessProductionError("bulk_color_grade mode must be apply, remove or reset.")
        elif action == "bulk_effects":
            if mode in {"random", "favorites", "particle", "remove_particles"}:
                provider = self._provider("bulk_effects")
                if callable(provider):
                    return provider({**operation, "timeline": timeline, "project": project})
                raise HeadlessProductionError(f"bulk_effects mode {mode!r} requires the upstream effect catalogue provider.")
            preset_id = operation.get("presetId")
            for clip_id in ids:
                clip = find_clip(timeline, clip_id)
                native = self._native_clip(clip)
                effects = native.setdefault("videoEffects", [])
                if not isinstance(effects, list) or any(not isinstance(effect, dict) for effect in effects):
                    raise HeadlessProductionError(f"Clip {clip_id} native effect chain is invalid.")
                if mode == "remove":
                    native["videoEffects"] = []
                    changed.append(clip_id)
                elif mode == "remove_preset":
                    if not isinstance(preset_id, str):
                        raise HeadlessProductionError("remove_preset requires presetId.")
                    remaining = [effect for effect in effects if effect.get("id") != preset_id]
                    if len(remaining) != len(effects):
                        native["videoEffects"] = remaining
                        changed.append(clip_id)
                    else:
                        skipped.append(clip_id)
                elif mode == "apply":
                    if not isinstance(preset_id, str) or not preset_id.startswith("concat."):
                        raise HeadlessProductionError("apply requires a native concat.* presetId.")
                    settings = operation.get("settings", {})
                    if not isinstance(settings, dict) or any(
                        isinstance(value, bool) or not isinstance(value, (int, float)) or not float("-inf") < float(value) < float("inf")
                        for value in settings.values()
                    ):
                        raise HeadlessProductionError("Effect settings must contain finite numeric parameters.")
                    effect = {"id": preset_id, "params": deepcopy(settings), "enabled": True}
                    native["videoEffects"] = [row for row in effects if row.get("id") != preset_id] + [effect]
                    clip.properties["videoEffects"] = deepcopy(native["videoEffects"])
                    changed.append(clip_id)
                else:
                    raise HeadlessProductionError("Unsupported bulk_effects mode.")
        elif action == "bulk_transition":
            if mode in {"random", "favorites"}:
                provider = self._provider("bulk_transition")
                if callable(provider):
                    return provider({**operation, "timeline": timeline, "project": project})
                raise HeadlessProductionError(f"bulk_transition mode {mode!r} requires the upstream transition catalogue provider.")
            preset_id = operation.get("presetId")
            if mode == "remove":
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    native = self._native_clip(clip)
                    for key in ("transition", "transition_duration", "transition_params", "transition_intensity"):
                        clip.properties.pop(key, None)
                    if native.pop("transitionIn", None) is not None:
                        changed.append(clip_id)
                    else:
                        skipped.append(clip_id)
            elif mode == "apply":
                if not isinstance(preset_id, str) or not preset_id.startswith("concat."):
                    raise HeadlessProductionError("Transition apply requires a native concat.* presetId.")
                requested_duration = _safe_number(operation.get("duration", 0.9), "duration", 0.1, 10.0)
                intensity = _safe_number(operation.get("intensity", 1.0), "intensity", 0.0, 1.0)
                params = operation.get("settings", {})
                if not isinstance(params, dict) or any(
                    isinstance(value, bool) or not isinstance(value, (int, float)) or not float("-inf") < float(value) < float("inf")
                    for value in params.values()
                ):
                    raise HeadlessProductionError("Transition settings must contain finite numeric parameters.")
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    previous = [other for other in timeline.clips
                                if other.track_id == clip.track_id and other.clip_id != clip_id
                                and other.kind in {"video", "image"} and abs(other.end - clip.start) < 0.5 / timeline.fps]
                    if not previous:
                        skipped.append(clip_id)
                        continue
                    duration = min(requested_duration, clip.duration, min(other.duration for other in previous))
                    if duration < 0.1:
                        skipped.append(clip_id)
                        continue
                    native = self._native_clip(clip)
                    for key in ("transition", "transition_duration", "transition_params", "transition_intensity"):
                        clip.properties.pop(key, None)
                    native["transitionIn"] = {"id": preset_id, "duration": duration,
                                              "intensity": intensity, "params": deepcopy(params)}
                    changed.append(clip_id)
            else:
                raise HeadlessProductionError("Unsupported bulk_transition mode.")
        elif action == "bulk_animation":
            if mode in {"random", "favorites", "canvas_random", "canvas_favorites", "smart_apply",
                        "smart_random", "smart_favorites", "unified", "unified_random",
                        "unified_favorites", "unified_remove"}:
                provider = self._provider("bulk_animation")
                if callable(provider):
                    return provider({**operation, "timeline": timeline, "project": project})
                raise HeadlessProductionError(f"bulk_animation mode {mode!r} requires the upstream motion catalogue provider.")
            if mode == "remove":
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    native = self._native_clip(clip)
                    if self._clear_generated_motion(clip, native):
                        changed.append(clip_id)
                    else:
                        skipped.append(clip_id)
            elif mode == "apply":
                index = operation.get("presetIndex")
                if isinstance(index, bool) or not isinstance(index, int):
                    raise HeadlessProductionError("Animation apply requires presetIndex.")
                settings = operation.get("settings", {})
                if not isinstance(settings, dict):
                    raise HeadlessProductionError("Animation settings must be an object.")
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    native = self._native_clip(clip)
                    self._clear_generated_motion(clip, native)
                    duration_seconds = operation.get("durationSeconds")
                    if duration_seconds is not None:
                        duration_seconds = _safe_number(duration_seconds, "durationSeconds", 0.1, 3600.0)
                        frame_duration = 1.0 / timeline.fps
                        minimum_duration_factor = min(1.0, frame_duration / clip.duration)
                        requested_factor = duration_seconds / clip.duration
                        settings_for_clip = {
                            **settings,
                            "duration": min(1.0, max(minimum_duration_factor, requested_factor)),
                        }
                    else:
                        settings_for_clip = settings
                    keys = self._basic_motion_keys(clip, index, settings_for_clip, 1.0 / timeline.fps)
                    native_keys = native.setdefault("keys", [])
                    if not isinstance(native_keys, list):
                        raise HeadlessProductionError(f"Clip {clip_id} native keyframe data is invalid.")
                    native_keys.extend(deepcopy(keys))
                    properties = clip.properties.setdefault("keyframes", {})
                    if not isinstance(properties, dict):
                        raise HeadlessProductionError(f"Clip {clip_id} keyframe data is invalid.")
                    for key in keys:
                        properties.setdefault(key["property"], []).append({
                            "at": key["at"], "value": key["value"],
                            "interpolation": "linear" if key["ease"] == [0.0, 0.0, 1.0, 1.0] else "ease-in-out",
                        })
                    clip.properties["headless_generated_motion"] = deepcopy(keys)
                    changed.append(clip_id)
            elif mode == "in_out":
                settings = operation.get("settings", {})
                if not isinstance(settings, dict) or set(settings) - {"in", "out"}:
                    raise HeadlessProductionError("in_out settings may contain only in and out phases.")
                phases = []
                for phase_name in ("in", "out"):
                    phase = settings.get(phase_name)
                    if phase is None:
                        continue
                    if not isinstance(phase, dict):
                        raise HeadlessProductionError(f"{phase_name} phase must be an object.")
                    preset_index = phase.get("presetIndex")
                    if isinstance(preset_index, bool) or not isinstance(preset_index, int):
                        raise HeadlessProductionError(f"{phase_name} phase requires presetIndex.")
                    phase_settings = phase.get("settings", {})
                    if not isinstance(phase_settings, dict):
                        raise HeadlessProductionError(f"{phase_name} phase settings must be an object.")
                    phases.append((phase_name, preset_index, phase_settings, phase.get("durationSeconds")))
                if not phases:
                    raise HeadlessProductionError("in_out requires an in or out phase.")
                for clip_id in ids:
                    clip = find_clip(timeline, clip_id)
                    native = self._native_clip(clip)
                    self._clear_generated_motion(clip, native)
                    generated_keys = []
                    phase_spans = {}
                    for phase_name, preset_index, phase_settings, duration_seconds in phases:
                        if duration_seconds is None:
                            duration_seconds = min(0.5, clip.duration / 3.0)
                        duration_seconds = _safe_number(duration_seconds, f"{phase_name}.durationSeconds",
                                                        1 / timeline.fps, clip.duration)
                        span = duration_seconds / clip.duration
                        phase_spans[phase_name] = span
                        phase_settings_for_keys = phase_settings
                        if phase_name == "out" and preset_index == 41:
                            # durationSeconds already defines this OUT phase's span;
                            # generate a full relative fade so it maps exactly to the clip tail.
                            phase_settings_for_keys = {**phase_settings, "duration": 1.0}
                        phase_keys = self._basic_motion_keys(
                            clip, preset_index, phase_settings_for_keys, 1.0 / timeline.fps
                        )
                        if phase_name == "out" and preset_index == 41 and phase_keys:
                            phase_keys[-1]["at"] = 1.0
                        start_at = 0.0 if phase_name == "in" else 1.0 - span
                        for key in phase_keys:
                            generated_keys.append({**key, "at": start_at + key["at"] * span})
                    if phase_spans.get("in", 0) + phase_spans.get("out", 0) > 1.0 + 1e-9:
                        raise HeadlessProductionError("In and out animation phases cannot overlap.")
                    native_keys = native.setdefault("keys", [])
                    if not isinstance(native_keys, list):
                        raise HeadlessProductionError(f"Clip {clip_id} native keyframe data is invalid.")
                    native_keys.extend(deepcopy(generated_keys))
                    native_keys.sort(key=lambda key: (str(key.get("property", "")), float(key.get("at", 0))))
                    keyframes = clip.properties.setdefault("keyframes", {})
                    for key in generated_keys:
                        keyframes.setdefault(key["property"], []).append({
                            "at": key["at"], "value": key["value"],
                            "interpolation": "linear" if key["ease"] == [0.0, 0.0, 1.0, 1.0] else "ease-in-out",
                        })
                    for property_name in keyframes:
                        keyframes[property_name].sort(key=lambda key: float(key["at"]))
                    clip.properties["headless_generated_motion"] = deepcopy(generated_keys)
                    changed.append(clip_id)
            else:
                raise HeadlessProductionError("Unsupported bulk_animation mode.")
        else:
            raise HeadlessProductionError(f"Unsupported batch preset action: {action}")
        return {"action": action, "mode": mode, "requestedClipIds": ids,
                "changedClipIds": changed, "skippedClipIds": skipped,
                "changedCount": len(changed), "skippedCount": len(skipped),
                "renderedPixelsVerified": False}

    def _batch(self, args):
        root, current = self._load(args.get("path", ""))
        with self._lock(root):
            root, current = self._load(root)
            self._check_revision(root, current, str(args.get("expectedRevision", "")))
            operations = args.get("operations")
            if not isinstance(operations, list) or not operations or len(operations) > 1024:
                raise HeadlessProductionError("operations must contain 1 to 1024 entries.")
            candidate = deepcopy(current)
            timeline = _timeline(candidate)
            reports = []
            for index, operation in enumerate(operations):
                if not isinstance(operation, dict):
                    raise HeadlessProductionError(f"Operation {index} must be an object.")
                action = str(operation.get("action", ""))
                operation = self._resolve_batch_targets(operation, candidate, timeline)
                seed = sha256(_canonical({
                    "projectId": current.get("project_id"),
                    "expectedRevision": args.get("expectedRevision"),
                    "operationIndex": index,
                    "operation": operation,
                })).hexdigest()
                from uuid import UUID
                stable = str(UUID(seed[:32]))
                stable_ids = []
                for child_index in range(max(len(operation.get("assetIds") or []), len(operation.get("cues") or []), 1)):
                    child_seed = sha256(f"{seed}:{child_index}".encode("ascii")).hexdigest()
                    stable_ids.append(str(UUID(child_seed[:32])))
                stable_operation = {
                    **operation, "_stableId": stable, "_stableIds": stable_ids,
                    "_stableTrackId": str(UUID(sha256(f"{seed}:track".encode("ascii")).hexdigest()[:32])),
                    "_deterministicSeed": seed,
                }
                if action in {"bulk_animation", "bulk_transition", "bulk_effects", "bulk_adjustment", "bulk_color_grade", "bulk_canvas"}:
                    provider = self._provider(action)
                    if callable(provider):
                        report = provider({**stable_operation, "timeline": timeline, "project": candidate})
                    else:
                        report = self._apply_batch_preset(action, stable_operation, candidate, timeline)
                    if args.get("requireAll") and isinstance(report, dict) and report.get("skippedCount", 0):
                        raise HeadlessProductionError(f"{action} did not change every requested target.")
                    reports.append(report)
                else:
                    reports.append(self._apply_operation(action, candidate, timeline, stable_operation))
            timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
            _store_timeline(candidate, timeline)
            timeline.validate()
            group_errors = _validate_compound_groups(candidate, timeline)
            if group_errors:
                raise HeadlessProductionError("; ".join(group_errors))
            candidate_revision = project_revision(candidate)
            if args.get("dryRun", True):
                result = {"success": True, "dryRun": True, "revision": self._revision(root, current),
                          "candidateRevision": candidate_revision, "operations": reports}
                if args.get("includeCandidate"):
                    result["candidateProject"] = candidate
                return result
            if str(args.get("expectedCandidateRevision", "")) != candidate_revision:
                raise HeadlessProductionError("Candidate revision conflict; repeat dry-run with unchanged inputs.")
            committed = self._commit(root, current, candidate)
            return {"success": True, "dryRun": False, "revision": committed,
                    "candidateRevision": candidate_revision, "operations": reports}

    def _history_action(self, name, args):
        root, current = self._load(args.get("path", ""))
        with self._lock(root):
            root, current = self._load(root)
            self._check_revision(root, current, str(args.get("expectedRevision", "")))
            history = self._read_history(root)
            source, target = ("undo", "redo") if name == "edit_undo" else ("redo", "undo")
            if not history[source]:
                raise HeadlessProductionError(f"Nothing to {name.removeprefix('edit_')}.")
            snapshot = history[source].pop()
            history[target].append(current)
            history[target] = history[target][-50:]
            self._persist_with_history(root, snapshot, history)
            _, persisted = self._load(root)
            return {"success": True, "revision": self._revision(root, persisted)}

    def _recipe_plan(self, args):
        operations = args.get("operations")
        if not isinstance(operations, list) or not operations:
            raise HeadlessProductionError("Recipe requires a non-empty operations array.")
        root, project = self._load(args.get("path", ""))
        revision = self._revision(root, project)
        if args.get("expectedRevision") != revision:
            raise HeadlessProductionError(f"Revision conflict. Current revision is {revision}.")
        batch = self._batch({"path": str(root), "expectedRevision": revision,
                             "dryRun": True, "operations": operations})
        return {"recipeVersion": 1, "name": args.get("name", "Recipe"),
                "validation": "native-operation-validation", "batch": {
                    "path": str(root), "expectedRevision": revision,
                    "dryRun": True, "operations": operations},
                "candidateRevision": batch["candidateRevision"],
                "operationReport": batch["operations"], "gpuVerified": False}



PROVIDER_REQUIRED_TOOLS: set[str] = set()


def _tool_schema(name: str) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    required: list[str] = []
    if name == "c_builder_headless_inspect":
        properties.update({
            "story": {"type": "string", "minLength": 1, "maxLength": 512},
            "projectFolder": {"type": "string", "minLength": 1, "maxLength": 4096},
            "offset": {"type": "integer", "minimum": 0},
            "mediaOffset": {"type": "integer", "minimum": 0},
            "narrationOffset": {"type": "integer", "minimum": 0},
        })
    elif name == "c_builder_headless_generate":
        properties.update({
            "expectedRevision": {"type": "string", "minLength": 64, "maxLength": 64, "pattern": "^[0-9a-f]{64}$"},
            "confirm": {"type": "boolean", "const": True},
            "projectFolder": {"type": "string", "minLength": 1, "maxLength": 4096},
            "story": {"type": "string", "minLength": 1, "maxLength": 512},
            "timelinePlan": {"type": "object"},
            "profile": {"type": "object"},
            "introSeconds": {"type": "integer", "minimum": 0},
            "introVideoIds": {"type": "array", "maxItems": 100, "items": {"type": "integer", "minimum": 0}},
            "musicSettings": {"type": "object", "properties": {
                "enabled": {"type": "boolean"},
                "normalVolume": {"type": "number", "minimum": 0, "maximum": 1},
                "supportingVolume": {"type": "number", "minimum": 0, "maximum": 1},
            }, "required": ["enabled", "normalVolume", "supportingVolume"], "additionalProperties": False},
        })
        required.extend(["expectedRevision", "confirm"])
    elif name in {"effects_list", "template_list"}:
        if name == "effects_list":
            properties.update({
                "kind": {"type": "string", "enum": ["effect", "filter", "audio", "transition", "generator"]},
                "category": {"type": "string", "maxLength": 128},
                "query": {"type": "string", "maxLength": 128},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            })
    elif name == "template_instantiate":
        properties.update({
            "template": {"type": "string", "minLength": 1, "maxLength": 4096},
            "location": {"type": "string", "minLength": 1, "maxLength": 4096},
            "name": {"type": "string", "minLength": 1, "maxLength": 120},
            "fills": {"type": "array", "maxItems": 1000, "items": {
                "type": "object",
                "properties": {
                    "mediaId": {"type": "string", "minLength": 1, "maxLength": 128},
                    "file": {"type": "string", "minLength": 1, "maxLength": 4096},
                },
                "required": ["mediaId", "file"],
                "additionalProperties": False,
            }},
        })
        required.extend(["template", "location", "name", "fills"])
    else:
        properties["path"] = {"type": "string", "minLength": 1, "maxLength": 4096}
        required.append("path")
        if name not in READ_ONLY:
            properties["expectedRevision"] = {"type": "string", "minLength": 1, "maxLength": 128}
            required.append("expectedRevision")

    if name == "clip_add":
        properties.update({"assetId": {"type": "string", "minLength": 1},
                           "trackId": {"type": "string", "minLength": 1},
                           "start": {"type": "number", "minimum": 0},
                           "duration": {"type": "number", "exclusiveMinimum": 0}})
        required.extend(["assetId", "trackId", "start"])
    elif name == "clips_add_sequence":
        properties.update({"assetIds": {"type": "array", "minItems": 1, "maxItems": 1000, "items": {"type": "string"}},
                           "trackId": {"type": "string"}, "start": {"type": "number", "minimum": 0}})
        required.append("assetIds")
    elif name == "clip_trim":
        properties.update({"clipId": {"type": "string"}, "edge": {"type": "string", "enum": ["start", "end"]},
                           "delta": {"type": "number"}, "ripple": {"type": "boolean"}})
        required.extend(["clipId", "edge", "delta"])
    elif name == "clips_split":
        properties.update({"clipId": {"type": "string"}, "at": {"type": "number", "minimum": 0}})
        required.extend(["clipId", "at"])
    elif name == "clips_move":
        properties.update({"clipId": {"type": "string"}, "moves": {"type": "array", "items": {"type": "object"}},
                           "groupId": {"type": "string"}, "start": {"type": "number", "minimum": 0},
                           "trackId": {"type": "string"}, "snap": {"type": "boolean"}})
    elif name == "clips_remove":
        properties.update({"clipId": {"type": "string"}, "clipIds": {"type": "array", "items": {"type": "string"}},
                           "groupId": {"type": "string"}, "ripple": {"type": "boolean"}})
    elif name in {"clip_update", "clip_mask", "clip_stabilize", "clip_frame",
                  "clip_transform", "clip_speed", "keyframe_set", "keyframe_clear",
                  "effect_key_set", "compositing_inspect", "framing_plan"}:
        properties["clipId"] = {"type": "string", "minLength": 1}
        required.append("clipId")
        if name == "clip_mask":
            properties["mask"] = {"type": "object"}
            required.append("mask")
        elif name == "clip_transform":
            properties["transform"] = {"type": "object"}
            required.append("transform")
        elif name == "clip_speed":
            properties["speed"] = {"type": "number", "minimum": 0.0625, "maximum": 16}
            required.append("speed")
        elif name == "keyframe_set":
            properties.update({"property": {"type": "string"}, "at": {"type": "number", "minimum": 0},
                               "value": {}, "interpolation": {"type": "string"}})
            required.extend(["property", "at", "value"])
        elif name == "keyframe_clear":
            properties["property"] = {"type": "string"}
        elif name == "effect_key_set":
            properties.update({"effect": {"type": "string"}, "key": {"type": "string"},
                               "at": {"type": "number", "minimum": 0}, "value": {}})
            required.extend(["effect", "key", "at", "value"])
        elif name == "framing_plan":
            properties["mode"] = {"type": "string", "enum": ["fit", "fill", "contain", "cover"]}
    elif name == "track_add":
        properties.update({"name": {"type": "string", "minLength": 1},
                           "kind": {"type": "string", "enum": ["video", "audio", "text", "overlay"]}})
        required.append("name")
    elif name == "title_add":
        properties.update({"text": {"type": "string"}, "start": {"type": "number", "minimum": 0},
                           "duration": {"type": "number", "exclusiveMinimum": 0}, "trackId": {"type": "string"},
                           "style": {"type": "object"}})
        required.append("text")
    elif name == "captions_add":
        properties.update({"cues": {"type": "array", "minItems": 1, "items": {"type": "object"}},
                           "trackId": {"type": "string"}, "style": {"type": "object"}})
        required.append("cues")
    elif name == "effect_layer_add":
        properties.update({"effect": {"type": "string"}, "start": {"type": "number", "minimum": 0},
                           "duration": {"type": "number", "exclusiveMinimum": 0},
                           "trackId": {"type": "string"}, "settings": {"type": "object"}})
        required.append("effect")
    elif name == "timeline_background":
        properties["background"] = {"type": "object"}
        required.append("background")
    elif name == "overlay_gradient_edit":
        properties.update({"clipId": {"type": "string"}, "gradient": {"type": "object"}})
        required.extend(["clipId", "gradient"])
    elif name == "preset_catalogue":
        properties["family"] = {"type": "string", "minLength": 1}
        required.append("family")
    elif name == "smart_template_library":
        properties.update({
            "mode": {"type": "string", "enum": ["save", "update", "rename", "delete", "favorite", "style_save", "style_apply", "style_update", "style_rename", "style_delete", "style_favorite"]},
            "id": {"type": "string", "minLength": 1, "maxLength": 128},
            "name": {"type": "string", "minLength": 1, "maxLength": 128},
            "recipe": {"type": "object"},
            "favorite": {"type": "boolean"},
            "confirm": {"type": "boolean", "const": True},
        })
        required.extend(["mode", "confirm", "expectedRevision"])
    elif name == "caption_preset_library":
        properties.update({
            "mode": {"type": "string", "enum": ["save", "rename", "update", "delete", "apply"]},
            "id": {"type": "string", "minLength": 1, "maxLength": 128},
            "name": {"type": "string", "minLength": 1, "maxLength": 80},
            "sourceClipId": {"type": "string", "minLength": 1, "maxLength": 128},
            "clipIds": {"type": "array", "minItems": 1, "maxItems": 500, "items": {"type": "string"}},
            "wordGroup": {"type": "object", "properties": {"min": {"type": "integer", "minimum": 1, "maximum": 20}, "max": {"type": "integer", "minimum": 1, "maximum": 20}}, "required": ["min", "max"], "additionalProperties": False},
            "confirm": {"type": "boolean", "const": True},
        })
        required.extend(["mode", "confirm", "expectedRevision"])
    elif name == "overlay_preset_library":
        properties.update({
            "mode": {"type": "string", "enum": ["save", "update", "rename", "delete", "favorite", "tags", "collection_create", "collection_add", "collection_remove", "collection_rename", "collection_delete"]},
            "id": {"type": "string", "minLength": 1, "maxLength": 128},
            "name": {"type": "string", "minLength": 1, "maxLength": 80},
            "groupId": {"type": "string", "minLength": 1, "maxLength": 128},
            "typography": {"type": "boolean"},
            "favorite": {"type": "boolean"},
            "tags": {"type": "array", "maxItems": 32, "items": {"type": "string", "minLength": 1, "maxLength": 32}},
            "assetId": {"type": "string", "minLength": 1, "maxLength": 128},
            "confirm": {"type": "boolean", "const": True},
        })
        required.extend(["mode", "confirm", "expectedRevision"])
    elif name == "overlay_asset_prepare":
        properties.update({
            "id": {"type": "string", "minLength": 1, "maxLength": 128},
            "name": {"type": "string", "minLength": 1, "maxLength": 80},
            "width": {"type": "integer", "minimum": 16, "maximum": 4096},
            "height": {"type": "integer", "minimum": 16, "maximum": 4096},
            "gradient": {"type": "object", "properties": {"from": {"type": "string", "minLength": 7, "maxLength": 9}, "to": {"type": "string", "minLength": 7, "maxLength": 9}, "angle": {"type": "number", "minimum": -360, "maximum": 360}}, "required": ["from", "to"], "additionalProperties": False},
            "confirm": {"type": "boolean", "const": True},
        })
        required.extend(["confirm", "expectedRevision"])
    elif name == "sfx_library":
        properties.update({
            "mode": {"type": "string", "enum": ["prepare", "favorite"]},
            "id": {"type": "string", "minLength": 1, "maxLength": 128},
            "favorite": {"type": "boolean"},
            "confirm": {"type": "boolean", "const": True},
        })
        required.extend(["mode", "id", "confirm"])
        required = [key for key in required if key != "expectedRevision"]
    elif name == "caption_configure":
        properties.update({
            "presetId": {"type": "string", "minLength": 1, "maxLength": 128},
            "fontSizePx": {"type": "number", "minimum": 6, "maximum": 16384},
            "lineSpacing": {"type": "number", "minimum": 0.5, "maximum": 3},
            "maxLines": {"type": "integer", "minimum": 0, "maximum": 3},
            "wordSpacingPx": {"type": "number", "minimum": 0, "maximum": 1638},
            "wordGroup": {"type": "object", "properties": {"min": {"type": "integer", "minimum": 1, "maximum": 20}, "max": {"type": "integer", "minimum": 1, "maximum": 20}}, "required": ["min", "max"], "additionalProperties": False},
        })
        required.append("presetId")
    elif name == "batch_edit":
        properties.update({
            "operations": {
                "type": "array",
                "description": "Ordered native edit operations. Bulk actions: bulk_animation, bulk_transition, bulk_effects, bulk_adjustment, bulk_color_grade and bulk_canvas. bulk_color_grade supports concat.adjust, concat.curves and concat.lut-*; curve coordinates use flat keys such as luma.0.x and luma.0.y. Bulk actions accept clipIds or a target filter with kind, trackId, start and/or end. Headless mode has no GUI selection; do not use selectedOnly.",
                "minItems": 1,
                "maxItems": 1024,
                "items": {
                    "type": "object",
                    "description": "One native edit operation. Use action for the operation name; bulk actions additionally use mode, clipIds or target, and settings. bulk_color_grade applies manifest-validated colour settings to image/video clips.",
                    "properties": {
                        "action": {"type": "string"},
                        "mode": {"type": "string"},
                        "clipIds": {"type": "array", "items": {"type": "string"}},
                        "target": {
                            "type": "object",
                            "properties": {
                                "kind": {"type": "string", "enum": ["image", "video", "both", "text", "audio", "shape", "layer", "any"]},
                                "trackId": {"type": "string"},
                                "start": {"type": "number", "minimum": 0},
                                "end": {"type": "number", "minimum": 0},
                                "selectedOnly": {"type": "boolean"}
                            }
                        },
                        "settings": {"type": "object"}
                    },
                    "required": ["action"],
                    "additionalProperties": True
                }
            },
            "dryRun": {"type": "boolean"},
            "expectedCandidateRevision": {"type": "string"},
            "includeCandidate": {"type": "boolean"},
            "requireAll": {"type": "boolean"}
        })
        required.append("operations")
    elif name == "edit_apply":
        properties["command"] = {"type": "object"}
        required.append("command")
    elif name == "recipe_plan":
        properties.update({"operations": {"type": "array", "minItems": 1, "items": {"type": "object"}},
                           "name": {"type": "string"}})
        required.append("operations")
    elif name == "clips_select":
        properties.update({"kind": {"type": "string"}, "trackId": {"type": "string"},
                           "start": {"type": "number"}, "end": {"type": "number"},
                           "offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 500}})
    elif name == "text_placement_plan":
        properties["protectedRects"] = {"type": "array", "items": {"type": "object"}}
    elif name == "mask_geometry":
        for key in ("x", "y", "width", "height", "rotation", "feather", "expansion"):
            properties[key] = {"type": "number"}

    return {"type": "object", "properties": properties,
            "required": list(dict.fromkeys(required)), "additionalProperties": True}


def register_tools(registry: Any, services: Any) -> list[str]:
    """Register implemented production tools through Agent 1's shared registry.

    Required registry interface: register(name, description, handler, input_schema).
    Provider-backed template tools are omitted until their actual native
    project-template implementation is connected; no placeholder handlers
    are advertised.
    """
    engine = HeadlessProductionService(services)
    register = getattr(registry, "register", None)
    if not callable(register):
        raise TypeError("MCP registry must expose register(name, description, handler, input_schema).")
    registered: list[str] = []
    for name in TOOL_NAMES:
        if name in PROVIDER_REQUIRED_TOOLS and not callable(engine._provider(name)):
            continue
        schema = _tool_schema(name)
        def handler(arguments: dict[str, Any], _name=name):
            return engine.invoke(_name, arguments)
        register(name, TOOL_DESCRIPTIONS[name], handler, schema)
        registered.append(name)
    if hasattr(services, "capabilities"):
        current = list(getattr(services, "capabilities", []) or [])
        services.capabilities = list(dict.fromkeys(current + registered))
    return registered
