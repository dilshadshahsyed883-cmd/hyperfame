"""Headless C Builder inspection and native HyperFame project generation.

The adapter reuses HyperFame's media scanner, manifest parser, C Builder planner,
Concat bridge and project/timeline models. It has no Qt dependency.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any

from hyperfame.core.media_library import MediaAsset, scan_media_folder
from hyperfame.core.project import create_project, load_project, save_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.core.transcript import TranscriptCue
from hyperfame.modules.c_builder.concat_bridge import import_concat_document
from hyperfame.modules.c_builder.engine import build_timeline
from hyperfame.modules.c_builder.manifest import load_project_manifest
from hyperfame.modules.c_builder.models import CBuilderPreferences
from hyperfame.modules.c_builder.narration import (
    duration_cues, parse_narration_json, probe_audio_duration,
)
from .engine import HeadlessProductionError, project_revision


class CBuilderHeadlessError(HeadlessProductionError):
    """Invalid, stale, or unsafe C Builder headless operation."""


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _file_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", prefix=f".{path.name}.", suffix=".tmp",
                                     dir=path.parent, encoding="utf-8", delete=False) as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
        temporary = Path(stream.name)
    os.replace(temporary, path)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _direct_dir(root: Path, name: str) -> Path | None:
    matches = [p for p in root.iterdir()
               if p.is_dir() and not p.is_symlink() and p.name.casefold() == name.casefold()]
    if len(matches) > 1:
        raise CBuilderHeadlessError(f"Multiple folders named {name!r} exist.")
    return matches[0] if matches else None


def _stable_asset_id(asset: MediaAsset) -> str:
    path = str(Path(asset.path).resolve()).replace("/", "\\")
    if os.name == "nt":
        path = path.removeprefix("\\\\?\\").rstrip("\\").casefold()
    stat = Path(asset.path).stat()
    digest = sha256()
    digest.update(path.encode("utf-8"))
    digest.update(b"\0")
    digest.update(asset.media_type.encode("ascii"))
    digest.update(int(stat.st_size).to_bytes(8, "little", signed=False))
    digest.update(int(stat.st_mtime_ns).to_bytes(8, "little", signed=False))
    return "asset-" + digest.hexdigest()[:24]


def _asset_inventory(asset: MediaAsset, root: Path) -> dict[str, Any]:
    path = Path(asset.path).resolve()
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError:
        relative = path.name
    parts = Path(relative).parts
    library = parts[0] if len(parts) > 1 else "root"
    stat = path.stat()
    return {
        "assetId": asset.asset_id,
        "library": library,
        "filename": asset.filename,
        "path": str(path),
        "kind": asset.media_type,
        "durationSeconds": asset.duration,
        "width": asset.width,
        "height": asset.height,
        "frameRate": asset.frame_rate,
        "hasAudio": asset.has_audio,
        "sizeBytes": stat.st_size,
        "modifiedNs": stat.st_mtime_ns,
    }


def _native_timeline_template(story: str, sections: list[dict[str, Any]],
                              assets: dict[str, MediaAsset]) -> dict[str, Any]:
    media, clips = [], []
    for index, section in enumerate(sections, 1):
        asset = assets[section["asset_id"]]
        media_id = asset.asset_id
        media.append({
            "id": media_id, "path": str(Path(asset.path).resolve()),
            "name": asset.filename, "kind": "audio", "duration": section["duration_seconds"],
            "hasAudio": True,
        })
        clips.append({
            "id": f"c1s{index}", "trackId": "T3", "mediaId": media_id,
            "name": asset.filename, "kind": "audio",
            "start": section["offset_seconds"], "duration": section["duration_seconds"],
            "sourceStart": 0.0, "speed": 1.0, "volume": 1.0, "opacity": 1.0,
        })
    video = {"width": 1920, "height": 1080, "rateNum": 30, "rateDen": 1}
    timeline = {
        "id": "TL1", "name": "Main Timeline", "video": video,
        "tracks": [{"id": "T3", "name": "Narration", "visible": True, "muted": False}],
        "clips": clips,
    }
    return {
        "concat": "0.1.0", "version": 1, "name": story, "video": video,
        "media": media, "tracks": timeline["tracks"], "clips": clips,
        "fonts": [], "timelines": [timeline], "activeTimelineId": "TL1",
    }


class CBuilderHeadless:
    def __init__(self, services: Any = None) -> None:
        self.services = services or {}

    def _service(self, name: str, default=None):
        if isinstance(self.services, dict):
            return self.services.get(name, default)
        return getattr(self.services, name, default)

    def _root(self, args: dict[str, Any]) -> Path:
        raw = args.get("projectFolder") or self._service("c_builder_root")
        if not isinstance(raw, str) or not raw.strip():
            raise CBuilderHeadlessError(
                "Set projectFolder or configure services.c_builder_root for Headless C Builder."
            )
        supplied = Path(raw).expanduser()
        if supplied.is_symlink():
            raise CBuilderHeadlessError("C Builder project folders cannot be symbolic links.", "unauthorized_path")
        workspace = self._service("workspace")
        if workspace is not None and callable(getattr(workspace, "resolve", None)):
            root = Path(workspace.resolve(raw))
        else:
            root = supplied.resolve(strict=True)
        if not root.is_dir():
            raise CBuilderHeadlessError("projectFolder must be an existing directory.")
        allowed = self._service("allowed_roots") or (
            getattr(workspace, "authorized_roots", ()) if workspace is not None else ()
        )
        if allowed and not any(_inside(root, Path(item).expanduser().resolve()) for item in allowed):
            raise CBuilderHeadlessError("C Builder project folder is outside authorized roots.", "unauthorized_path")
        return root

    @contextmanager
    def _root_lock(self, root: Path):
        lock_path = root / ".hyperfame-cbuilder.lock"
        descriptor = None
        deadline = time.monotonic() + 10.0
        while descriptor is None:
            try:
                descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.write(descriptor, str(os.getpid()).encode("ascii"))
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise CBuilderHeadlessError("C Builder source library is locked by another operation.")
                time.sleep(0.05)
        try:
            yield
        finally:
            os.close(descriptor)
            try:
                lock_path.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _apply_archive_path_map(project: dict[str, Any], path_map: dict[str, str],
                                workspace_root: Path) -> None:
        for asset in project.get("assets", []):
            source = str(Path(asset.get("path", "")).resolve())
            if source in path_map:
                asset["path"] = path_map[source]
                asset["relative_path"] = Path(path_map[source]).resolve().relative_to(workspace_root).as_posix()
        native = project.get("metadata", {}).get("concat_bridge", {}).get("document")
        if isinstance(native, dict):
            for row in native.get("media", []):
                source = str(Path(row.get("path", "")).resolve())
                if source in path_map:
                    row["path"] = path_map[source]

    def _persist_project(self, project_root: Path, project: dict[str, Any]) -> None:
        projects = self._service("projects")
        if projects is None:
            save_project(project_root, project)
            return
        session = projects._session(str(project_root))
        revisions = self._service("revisions")
        if revisions is None:
            raise CBuilderHeadlessError("Shared revision service is unavailable.", "dependency_unavailable")
        revisions.after_mutation(project_root, project)
        session.document = project
        projects.save(str(project_root))

    def _refresh_open_session(self, project_root: Path) -> None:
        projects = self._service("projects")
        revisions = self._service("revisions")
        if projects is None or revisions is None:
            return
        try:
            session = projects._session(str(project_root))
            _, document = load_project(project_root)
            session.document = document
            session.saved_revision = revisions.read(project_root, document)
        except Exception:
            return

    def _recover_pending(self, root: Path) -> None:
        journal = root / ".hyperfame-cbuilder-used.json"
        if journal.is_symlink():
            raise CBuilderHeadlessError("Used-media journal cannot be a symbolic link.")
        if not journal.is_file():
            return
        try:
            record = json.loads(journal.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CBuilderHeadlessError("Used-media journal is unreadable; source files were not changed.") from exc
        if record.get("state") != "pending":
            return
        backup = Path(record.get("backup", ""))
        project_root = Path(record.get("project", ""))
        if not _inside(backup.resolve(), root) or not _inside(project_root.resolve(), root) or backup.is_symlink() or not backup.is_file():
            raise CBuilderHeadlessError("Pending used-media transaction has no safe project backup; manual recovery is required.")
        backup_bytes = backup.read_bytes()
        if sha256(backup_bytes).hexdigest() != record.get("backupSha256"):
            raise CBuilderHeadlessError("Used-media project backup hash mismatch; all files have been preserved.")
        try:
            _, current_project = load_project(project_root)
            current_revision = project_revision(current_project)
        except Exception as exc:
            raise CBuilderHeadlessError(f"Pending archive project cannot be verified; media was preserved: {exc}", "conflict") from exc
        allowed_revisions = {record.get("beforeProjectRevision"), record.get("afterProjectRevision")}
        if current_revision not in allowed_revisions:
            raise CBuilderHeadlessError("Project changed during a pending archive transaction; media and project were preserved.", "conflict")
        failures = []
        for item in reversed(record.get("moves", [])):
            source, target = Path(item["source"]), Path(item["target"])
            if not _inside(source.resolve(strict=False), root) or not _inside(target.resolve(strict=False), root):
                failures.append("A journal path escapes the source root.")
                continue
            source_exists = source.exists() or source.is_symlink()
            target_exists = target.exists() or target.is_symlink()
            if source_exists and target_exists:
                failures.append(f"Both original and archive paths exist; preserving both: {source}")
                continue
            if not source_exists and target_exists:
                try:
                    if target.is_symlink() or not target.is_file() or _file_hash(target) != item["sha256"]:
                        raise OSError(f"Archive hash mismatch; preserving {target}")
                    source.parent.mkdir(parents=True, exist_ok=True)
                    os.rename(target, source)
                except OSError as exc:
                    failures.append(str(exc))
            elif not source_exists and not target_exists:
                failures.append(f"Both original and archive media are missing: {source}")
        if failures:
            record["recoveryErrors"] = failures
            _atomic_json(journal, record)
            raise CBuilderHeadlessError(f"Used-media recovery is incomplete; files preserved: {failures}")
        if current_revision == record.get("afterProjectRevision"):
            project_file = project_root / "hyperfame.project.json"
            with tempfile.NamedTemporaryFile("wb", prefix=".hyperfame-project-recovery-",
                                             dir=project_root, delete=False) as restore:
                restore.write(backup_bytes)
                restore.flush()
                os.fsync(restore.fileno())
                temp_project = Path(restore.name)
            os.replace(temp_project, project_file)
        backup.unlink(missing_ok=True)
        record["state"] = "rolled_back"
        record["recoveredAtNs"] = time.time_ns()
        record["recoveryErrors"] = []
        _atomic_json(journal, record)
        self._refresh_open_session(project_root)

    def _scan(self, root: Path) -> list[MediaAsset]:
        rows = scan_media_folder(root, probe_metadata=True)
        result = []
        for asset in rows:
            path = Path(asset.path).resolve()
            relative = path.relative_to(root)
            if any(part.casefold() in {"used", "zip and project folder"} for part in relative.parts):
                continue
            if not _inside(path, root):
                continue
            asset.asset_id = _stable_asset_id(asset)
            result.append(asset)
        return sorted(result, key=lambda a: (a.media_type, a.filename.casefold(), a.path.casefold()))

    def _inspect_state(self, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("projectFolder") and args.get("story"):
            raise CBuilderHeadlessError("projectFolder and story are mutually exclusive.")
        root = self._root(args)
        with self._root_lock(root):
            self._recover_pending(root)
        assets = self._scan(root)
        by_path = {str(Path(a.path).resolve()): a for a in assets}
        narration_root = _direct_dir(root, "Narration")
        if narration_root is None:
            raise CBuilderHeadlessError("C Builder source folder is missing Narration/.")
        sections: list[dict[str, Any]] = []
        cues: list[TranscriptCue] = []
        supporting: list[dict[str, Any]] = []
        package_metadata: dict[str, Any] = {}
        manifest_path = None
        story = ""

        # A versioned C Builder manifest takes precedence over the legacy
        # single-story MP3/JSON layout.
        for candidate in sorted(root.glob("*.json")):
            if candidate.is_symlink() or not candidate.is_file():
                continue
            try:
                header = json.loads(candidate.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(header, dict) and header.get("schema") == "concat.cbuilder.project":
                manifest_path = candidate
                break

        if manifest_path is not None:
            if args.get("story"):
                raise CBuilderHeadlessError("story cannot be supplied with a project manifest.")
            manifest = load_project_manifest(manifest_path, root, assets)
            sections = manifest["sections"]
            cues = manifest["cues"]
            supporting = manifest["supporting_placements"]
            package_metadata = manifest.get("package_metadata", {}) or {}
            story = manifest_path.stem
            duration = float(manifest["narration_duration"])
        else:
            pairs = []
            for audio in sorted(narration_root.iterdir(), key=lambda p: p.name.casefold()):
                if audio.is_file() and not audio.is_symlink() and audio.suffix.casefold() == ".mp3":
                    sidecar = audio.with_suffix(".json")
                    if sidecar.is_file() and not sidecar.is_symlink():
                        pairs.append((audio.stem, audio, sidecar))
            if not pairs:
                raise CBuilderHeadlessError("Narration/ must contain at least one matching MP3 and JSON story pair.")
            requested = args.get("story")
            if requested is None and len(pairs) != 1:
                return {"stories": [row[0] for row in pairs], "selectionRequired": True,
                        "projectRoot": str(root)}
            selected = next((row for row in pairs if row[0] == requested), None) if requested else pairs[0]
            if selected is None:
                raise CBuilderHeadlessError("Choose an exact story name returned by inspection.")
            story, audio, transcript = selected
            audio_asset = by_path.get(str(audio.resolve()))
            if audio_asset is None or audio_asset.media_type != "audio":
                raise CBuilderHeadlessError("Narration audio was not included in the scanned inventory.")
            audio_duration = audio_asset.duration or probe_audio_duration(audio)
            if not audio_duration or audio_duration <= 0 or audio_duration > 86_400:
                raise CBuilderHeadlessError(f"Narration duration is unavailable or invalid: {audio.name}")
            audio_asset.duration = audio_duration
            cues = parse_narration_json(transcript)
            if not cues:
                cues = duration_cues(audio_duration)
            if any(cue.start < 0 or cue.end > audio_duration + 0.001 for cue in cues):
                raise CBuilderHeadlessError("Narration transcript exceeds its audio duration.")
            sections = [{
                "section_id": story, "asset_id": audio_asset.asset_id,
                "filename": audio_asset.filename, "offset_seconds": 0.0,
                "duration_seconds": audio_duration,
                "has_timestamped_transcript": True, "text": "",
            }]
            duration = audio_duration

        narration_ids = {section["asset_id"] for section in sections}
        if not narration_ids or any(asset_id not in {a.asset_id for a in assets} for asset_id in narration_ids):
            raise CBuilderHeadlessError("Narration sections reference media missing from the scanned inventory.")
        inventory = [_asset_inventory(a, root) for a in assets]
        transcript_hashes = []
        if manifest_path is None:
            for section in sections:
                sidecar = narration_root / f"{story}.json"
                if sidecar.is_file() and not sidecar.is_symlink():
                    transcript_hashes.append(_file_hash(sidecar))
        _, planning_compatibility = self._planning_profile_preferences(
            package_metadata.get("planning_profile")
        )
        identity = {
            "story": story,
            "assets": [(row["assetId"], row["sizeBytes"], row["modifiedNs"]) for row in inventory],
            "sections": sections,
            "cues": [cue.to_dict() for cue in cues],
            "supporting": supporting,
            "package_metadata": package_metadata,
            "manifest": _file_hash(manifest_path) if manifest_path else None,
            "transcripts": transcript_hashes,
        }
        revision = sha256(_json_bytes(identity)).hexdigest()
        asset_by_id = {a.asset_id: a for a in assets}
        template = _native_timeline_template(story, sections, asset_by_id)
        offset = max(0, int(args.get("offset", 0)))
        media_offset = max(0, int(args.get("mediaOffset", 0)))
        narration_offset = max(0, int(args.get("narrationOffset", 0)))
        intro_root = _direct_dir(root, "intro")
        intro_assets = [a for a in assets if intro_root and _inside(Path(a.path).resolve(), intro_root.resolve())
                        and a.media_type in {"video", "image"}]
        media_rows = inventory[media_offset:media_offset + 50]
        narration_rows = [
            {"segmentId": cue.index, "startSeconds": cue.start,
             "endSeconds": cue.end, "text": cue.text}
            for cue in cues[narration_offset:narration_offset + 100]
        ]
        return {
            "revision": revision, "story": story, "durationSeconds": duration,
            "projectRoot": str(root), "sectionCount": len(sections),
            "timelineGenerationReady": True, "readinessIssues": [],
            "mediaInventory": media_rows, "mediaInventoryCount": len(inventory),
            "mediaOffset": media_offset,
            "nextMediaOffset": media_offset + len(media_rows) if media_offset + len(media_rows) < len(inventory) else None,
            "narrationSegments": narration_rows, "narrationCount": len(cues),
            "narrationOffset": narration_offset,
            "nextNarrationOffset": narration_offset + len(narration_rows) if narration_offset + len(narration_rows) < len(cues) else None,
            "introVideos": [{"id": i, "assetId": a.asset_id, "filename": a.filename,
                             "durationSeconds": a.duration} for i, a in enumerate(intro_assets[offset:offset + 100], offset)],
            "introCount": len(intro_assets),
            "nextOffset": offset + min(100, max(0, len(intro_assets) - offset)) if offset + 100 < len(intro_assets) else None,
            "supportingClips": supporting, "timelineTemplate": template,
            "planningProfileCompatibility": planning_compatibility,
            "packageMetadata": {
                "planningProfile": package_metadata.get("planning_profile"),
                "videoSpeeds": package_metadata.get("video_speeds", []),
                "typography": package_metadata.get("typography", [])[:100],
                "typographyCount": len(package_metadata.get("typography", [])),
                "captions": package_metadata.get("captions", [])[:100],
                "captionsCount": len(package_metadata.get("captions", [])),
                "soundEffects": package_metadata.get("sound_effects", [])[:100],
                "soundEffectsCount": len(package_metadata.get("sound_effects", [])),
                "truncated": any(len(package_metadata.get(key, [])) > 100
                                 for key in ("typography", "captions", "sound_effects")),
            },
            "timelinePlanSchema": "concat.cbuilder.timeline-plan",
            "timelinePlanVersion": 1,
            "assetIds": sorted(a.asset_id for a in assets if a.asset_id not in narration_ids),
            "musicAssets": [row for row in inventory if row["kind"] == "audio" and row["assetId"] not in narration_ids],
            # Private in-process snapshot fields consumed by generate(); inspect()
            # removes them before returning a tool response.
            "mediaInventoryAll": inventory,
            "narrationSources": [
                {"assetId": section["asset_id"],
                 "path": str(Path(asset_by_id[section["asset_id"]].path).resolve()),
                 "filename": section["filename"],
                 "offsetSeconds": section["offset_seconds"],
                 "durationSeconds": section["duration_seconds"], "order": index}
                for index, section in enumerate(sections)
            ],
            "_sections": sections,
            "_cues": cues,
            "_supporting": supporting,
            "_package_metadata": package_metadata,
            "_assets": assets,
        }

    def inspect(self, args: dict[str, Any]) -> dict[str, Any]:
        state = self._inspect_state(args)
        return {key: value for key, value in state.items()
                if not key.startswith("_") and key not in {"mediaInventoryAll", "narrationSources"}}

    @staticmethod
    def _planning_profile_preferences(profile: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        if not isinstance(profile, dict):
            return {}, {"appliedFields": [], "preservedOnlyFields": []}

        def field(camel: str, snake: str | None = None):
            return profile.get(camel, profile.get(snake or camel))

        values: dict[str, Any] = {}
        applied: list[str] = []
        preserved: list[str] = []

        overall = field("overallVideoPercent", "overall_video_percent")
        if overall is not None:
            if isinstance(overall, bool) or not isinstance(overall, (int, float)) or not 0 <= float(overall) <= 100:
                raise CBuilderHeadlessError("planning.overallVideoPercent must be between 0 and 100.")
            values["video_percent"] = float(overall)
            values["image_percent"] = 100.0 - float(overall)
            applied.append("overallVideoPercent")

        for source_key, low_key, high_key in (
            ("imageSeconds", "image_min_seconds", "image_max_seconds"),
            ("videoSeconds", "video_min_seconds", "video_max_seconds"),
        ):
            pair = field(source_key, source_key.replace("S", "_s", 1).lower())
            if pair is not None:
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise CBuilderHeadlessError(f"planning.{source_key} must contain [minimum, maximum].")
                if any(isinstance(item, bool) or not isinstance(item, (int, float)) for item in pair):
                    raise CBuilderHeadlessError(f"planning.{source_key} values must be numeric.")
                values[low_key], values[high_key] = float(pair[0]), float(pair[1])
                applied.append(source_key)

        for source_key, target_key in (
            ("maxVideos", "max_consecutive_video"),
            ("maxImages", "max_consecutive_image"),
            ("repeatLimit", "repeat_limit"),
            ("seed", "random_seed"),
        ):
            value = field(source_key, {
                "maxVideos": "max_videos",
                "maxImages": "max_images",
                "repeatLimit": "repeat_limit",
                "seed": "seed",
            }[source_key])
            if value is not None:
                if type(value) is not int or value < 0:
                    raise CBuilderHeadlessError(f"planning.{source_key} must be a non-negative integer.")
                values[target_key] = value
                applied.append(source_key)

        allow_repeats = field("allowRepeats", "allow_repeats")
        if allow_repeats is not None:
            if type(allow_repeats) is not bool:
                raise CBuilderHeadlessError("planning.allowRepeats must be a boolean.")
            if not allow_repeats:
                values["repeat_limit"] = 0
            applied.append("allowRepeats")

        intro_seconds = field("videoIntroSeconds", "video_intro_seconds")
        if intro_seconds is not None:
            if isinstance(intro_seconds, bool) or not isinstance(intro_seconds, (int, float)) or not 0 <= float(intro_seconds) <= 3600:
                raise CBuilderHeadlessError("planning.videoIntroSeconds must be between 0 and 3600.")
            values["intro_duration"] = float(intro_seconds)
            values["intro_min_seconds"] = 0.1
            values["intro_max_seconds"] = 3600.0
            applied.append("videoIntroSeconds")

        curve = field("curve")
        if curve is not None:
            if not isinstance(curve, list) or len(curve) > 1000:
                raise CBuilderHeadlessError("planning.curve must be an array of at most 1000 anchors.")
            if curve:
                endpoints = (curve[0], curve[-1])
                percentages = []
                for endpoint in endpoints:
                    if not isinstance(endpoint, dict):
                        raise CBuilderHeadlessError("planning.curve anchors must be objects.")
                    ratio = endpoint.get("video")
                    if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not 0 <= float(ratio) <= 1:
                        raise CBuilderHeadlessError("planning.curve anchor video values must be ratios between 0 and 1.")
                    percentages.append(float(ratio) * 100.0)
                values["opening_video_percent"] = percentages[0]
                values["ending_video_percent"] = percentages[-1]
                applied.append("curveEndpoints")
                if len(curve) > 2:
                    preserved.append("curveInteriorAnchors")

        for key in ("ratioBySeconds", "pins", "introSelection", "mediaSelection"):
            if key in profile:
                preserved.append(key)

        return values, {
            "appliedFields": sorted(set(applied)),
            "preservedOnlyFields": sorted(set(preserved)),
        }

    @staticmethod
    def _map_package_interval(start: float, end: float, supporting: list[dict[str, Any]]) -> list[dict[str, float]]:
        if end <= start:
            return []
        anchors = []
        for row in supporting:
            if not row.get("enabled", True):
                continue
            anchor = float(row.get("anchor_seconds", 0.0))
            duration = float(row.get("source_end", 0.0)) - float(row.get("source_start", 0.0))
            if duration > 0:
                anchors.append((anchor, duration))
        boundaries = [start]
        boundaries.extend(sorted({anchor for anchor, _ in anchors if start < anchor < end}))
        boundaries.append(end)
        mapped = []
        for source_start, source_end in zip(boundaries, boundaries[1:]):
            start_shift = sum(duration for anchor, duration in anchors if anchor <= source_start)
            end_shift = sum(duration for anchor, duration in anchors if anchor < source_end)
            timeline_start = source_start + start_shift
            timeline_end = source_end + end_shift
            if timeline_end > timeline_start:
                mapped.append({
                    "source_start": source_start,
                    "source_end": source_end,
                    "timeline_start": timeline_start,
                    "duration": timeline_end - timeline_start,
                })
        return mapped

    def _apply_package_metadata(
        self,
        project: dict[str, Any],
        assets: list[MediaAsset],
        package_metadata: dict[str, Any],
        supporting: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not package_metadata:
            return {"videoSpeedClips": 0, "typographyClips": 0, "captionClips": 0, "soundEffectClips": 0}

        timeline = TimelineDocument.from_dict(project.get("timeline", {}))
        asset_by_id = {asset.asset_id: asset for asset in assets}
        builder_state = project.setdefault("metadata", {}).setdefault("c_builder", {})
        plan_summary = builder_state.get("plan_summary", {})
        preferences = builder_state.get("preferences", {})
        intro_offset = float(plan_summary.get("intro_duration", preferences.get("intro_duration", 0.0)) or 0.0)
        intro_roles = {"intro", "intro_video", "intro_narration", "intro_music"}
        intro_offset = max(
            intro_offset,
            max((clip.end for clip in timeline.clips
                 if clip.properties.get("role") in intro_roles), default=0.0),
        )

        applied = {"videoSpeedClips": 0, "typographyClips": 0, "captionClips": 0, "soundEffectClips": 0}

        for rule in package_metadata.get("video_speeds", []):
            matches = sorted(
                [clip for clip in timeline.clips
                 if clip.asset_id == rule["asset_id"] and clip.kind == "video"],
                key=lambda clip: clip.start,
            )
            occurrence = rule.get("occurrence")
            if occurrence is not None:
                if occurrence > len(matches):
                    raise CBuilderHeadlessError(
                        f"videoSpeeds occurrence {occurrence} does not exist for {rule['media_filename']}."
                    )
                matches = [matches[occurrence - 1]]
            for clip in matches:
                clip.playback_rate = float(rule["speed"])
                applied["videoSpeedClips"] += 1

        def ensure_track(name: str, kind: str, preferred_id: str) -> TimelineTrack:
            existing = next((track for track in timeline.tracks
                             if track.name == name and track.kind == kind), None)
            if existing is not None:
                return existing
            used_ids = {track.track_id for track in timeline.tracks}
            track_id = preferred_id
            suffix = 1
            while track_id in used_ids:
                track_id = f"{preferred_id}-{suffix}"
                suffix += 1
            track = TimelineTrack(
                name=name, kind=kind, track_id=track_id,
                order=max((item.order for item in timeline.tracks), default=-1) + 1,
            )
            timeline.tracks.append(track)
            return track

        for kind, rows, track_name, track_id in (
            ("typography", package_metadata.get("typography", []), "C Builder — Typography", "T6"),
            ("caption", package_metadata.get("captions", []), "C Builder — Captions", "T7"),
        ):
            if not rows:
                continue
            track = ensure_track(track_name, "text", track_id)
            for index, row in enumerate(rows, 1):
                segments = self._map_package_interval(
                    float(row["start_seconds"]), float(row["end_seconds"]), supporting
                )
                for segment_index, segment in enumerate(segments, 1):
                    start = segment["timeline_start"] + intro_offset
                    duration = segment["duration"]
                    text_value = row["text"]
                    duplicate = any(
                        clip.kind == "text"
                        and clip.properties.get("text") == text_value
                        and abs(clip.start - start) < 0.001
                        and abs(clip.duration - duration) < 0.001
                        for clip in timeline.clips
                    )
                    if duplicate:
                        continue
                    timeline.clips.append(TimelineClip(
                        asset_id=f"package-{kind}-{index}-{segment_index}",
                        track_id=track.track_id,
                        start=start,
                        duration=duration,
                        kind="text",
                        label=text_value[:80],
                        properties={
                            "c_builder_generated": True,
                            "role": kind,
                            "text": text_value,
                            "style": deepcopy(row.get("style", {})),
                            "offset_x": float(row.get("offset_x", 0.0)),
                            "offset_y": float(row.get("offset_y", 0.0)),
                            "scale": float(row.get("scale", 1.0)),
                        },
                    ))
                    applied["typographyClips" if kind == "typography" else "captionClips"] += 1

        sound_rows = package_metadata.get("sound_effects", [])
        if sound_rows:
            track = ensure_track("C Builder — Sound Effects", "audio", "A2")
            project_assets = project.setdefault("assets", [])
            existing_asset_ids = {
                row.get("asset_id") for row in project_assets if isinstance(row, dict)
            }
            for row in sound_rows:
                asset = asset_by_id.get(row["asset_id"])
                if asset is None:
                    raise CBuilderHeadlessError(
                        f"Sound effect asset is missing from the scanned library: {row['media_filename']}."
                    )
                if asset.asset_id not in existing_asset_ids:
                    project_assets.append(asset.to_dict())
                    existing_asset_ids.add(asset.asset_id)
                source_start = float(row["start_seconds"])
                source_end = source_start + float(row["duration_seconds"])
                segments = self._map_package_interval(source_start, source_end, supporting)
                for segment_index, segment in enumerate(segments, 1):
                    start = segment["timeline_start"] + intro_offset
                    duration = segment["duration"]
                    source_in = float(row["source_start_seconds"]) + (segment["source_start"] - source_start)
                    duplicate = any(
                        clip.kind == "audio"
                        and clip.asset_id == asset.asset_id
                        and abs(clip.start - start) < 0.001
                        and abs(clip.duration - duration) < 0.001
                        and abs(clip.source_in - source_in) < 0.001
                        for clip in timeline.clips
                    )
                    if duplicate:
                        continue
                    first_segment = abs(segment["source_start"] - source_start) < 0.001
                    last_segment = abs(segment["source_end"] - source_end) < 0.001
                    timeline.clips.append(TimelineClip(
                        asset_id=asset.asset_id,
                        track_id=track.track_id,
                        start=start,
                        duration=duration,
                        source_in=source_in,
                        kind="audio",
                        volume=float(row["volume"]),
                        label=f"Sound effect — {row['media_filename']}",
                        properties={
                            "c_builder_generated": True,
                            "role": "sound_effect",
                            "media_filename": row["media_filename"],
                            "fade_in_seconds": float(row["fade_in_seconds"]) if first_segment else 0.0,
                            "fade_out_seconds": float(row["fade_out_seconds"]) if last_segment else 0.0,
                        },
                    ))
                    applied["soundEffectClips"] += 1

        timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
        timeline.validate()
        project["timeline"] = timeline.to_dict()
        builder_state["package_metadata"] = deepcopy(package_metadata)
        builder_state["package_metadata_applied"] = applied
        return applied

    def _validate_plan(self, plan: Any, state: dict[str, Any], root: Path) -> dict[str, Any]:
        if not isinstance(plan, dict) or set(plan) - {"schema", "version", "source", "document", "editorialNotes"}:
            raise CBuilderHeadlessError("timelinePlan must be a version-1 C Builder timeline-plan object.")
        if plan.get("schema") != "concat.cbuilder.timeline-plan" or plan.get("version") != 1:
            raise CBuilderHeadlessError("Unsupported timelinePlan schema/version.")
        source = plan.get("source")
        if not isinstance(source, dict) or set(source) - {"builderRevision", "assetIds", "story"}:
            raise CBuilderHeadlessError("timelinePlan.source has an invalid shape.")
        if source.get("builderRevision") != state["revision"]:
            raise CBuilderHeadlessError("Timeline plan was created from a stale inventory revision.")
        if source.get("story") not in (None, state["story"]):
            raise CBuilderHeadlessError("Timeline plan story does not match the inspected story.")
        notes = plan.get("editorialNotes")
        if notes is not None and (not isinstance(notes, str) or len(notes) > 12_000):
            raise CBuilderHeadlessError("editorialNotes must be a string of at most 12,000 characters.")
        declared = source.get("assetIds")
        if not isinstance(declared, list) or len(declared) > 1000:
            raise CBuilderHeadlessError("source.assetIds must be an array of at most 1,000 stable asset IDs.")
        if any(not isinstance(item, str) or not re.fullmatch(r"asset-[0-9a-f]{24}", item) for item in declared):
            raise CBuilderHeadlessError("source.assetIds contains an invalid inventory ID.")
        if len(set(declared)) != len(declared):
            raise CBuilderHeadlessError("source.assetIds must not contain duplicate IDs.")

        document = deepcopy(plan.get("document"))
        if not isinstance(document, dict) or document.get("concat") != "0.1.0" or document.get("version") != 1:
            raise CBuilderHeadlessError("timelinePlan.document must be a native Concat v1 document.")
        media = document.get("media")
        timelines = document.get("timelines")
        if not isinstance(media, list) or not isinstance(timelines, list) or len(timelines) != 1:
            raise CBuilderHeadlessError("Native document requires a media array and exactly one timeline.")
        fonts = document.get("fonts", [])
        if not isinstance(fonts, list) or len(media) > 1000 or len(fonts) > 1000 or len(_json_bytes(document)) > 32 * 1024 * 1024:
            raise CBuilderHeadlessError("Native document exceeds media/font/document-size limits.")
        inventory = {row["assetId"]: row for row in state["mediaInventoryAll"]}
        narration = state["narrationSources"]
        narration_paths = {str(Path(row["path"]).resolve()): row for row in narration}
        old_media_to_asset: dict[str, str] = {}
        referenced_asset_ids: set[str] = set()
        used_media_ids: set[str] = set()
        media_ids: set[str] = set()
        media_path_ids: set[str] = set()
        normalized_media = []
        for row in media:
            if not isinstance(row, dict):
                raise CBuilderHeadlessError("Native media rows must be objects.")
            old_id = row.get("id")
            raw_path = row.get("path")
            if not isinstance(old_id, str) or not old_id or old_id in media_ids:
                raise CBuilderHeadlessError("Native media IDs must be nonempty and unique.")
            media_ids.add(old_id)
            if not isinstance(raw_path, str) or not Path(raw_path).is_absolute():
                raise CBuilderHeadlessError("Native media paths must be absolute inspected source paths.")
            path = Path(raw_path)
            if path.is_symlink() or not path.is_file():
                raise CBuilderHeadlessError(f"Native media must reference a regular source file: {path}")
            canonical = str(path.resolve())
            if canonical in media_path_ids:
                raise CBuilderHeadlessError(f"Native document lists the same source media more than once: {path}")
            media_path_ids.add(canonical)
            narration_row = narration_paths.get(canonical)
            if narration_row:
                if str(row.get("kind", "")).casefold() != "audio" or row.get("hasAudio") is False:
                    raise CBuilderHeadlessError("Narration sources must remain audio media.")
                stable_id = narration_row["assetId"]
            else:
                matched = next((item for item in inventory.values() if str(Path(item["path"]).resolve()) == canonical), None)
                if matched is None:
                    raise CBuilderHeadlessError(f"Native media is outside the inspected inventory: {path}")
                if str(row.get("kind", "")).casefold() != matched["kind"]:
                    raise CBuilderHeadlessError(f"Native media kind disagrees with inventory: {path.name}")
                if bool(row.get("hasAudio", False)) != bool(matched["hasAudio"]):
                    raise CBuilderHeadlessError(f"Native audio-stream metadata disagrees with inventory: {path.name}")
                stable_id = matched["assetId"]
                referenced_asset_ids.add(stable_id)
            old_media_to_asset[old_id] = stable_id
            stat = path.stat()
            expected = inventory.get(stable_id)
            if expected and (stat.st_size != expected["sizeBytes"] or stat.st_mtime_ns != expected["modifiedNs"]):
                raise CBuilderHeadlessError(f"Media changed after inspection: {path}")
            if expected:
                expected_duration = expected.get("durationSeconds")
                actual_duration = row.get("duration")
                if expected_duration is not None and actual_duration is not None:
                    if isinstance(actual_duration, bool) or not isinstance(actual_duration, (int, float)) or not isfinite(actual_duration) or abs(float(expected_duration) - float(actual_duration)) > 0.05:
                        raise CBuilderHeadlessError(f"Native media duration disagrees with inventory: {path.name}")
                for field in ("width", "height"):
                    if expected.get(field) is not None and row.get(field) is not None and int(expected[field]) != int(row[field]):
                        raise CBuilderHeadlessError(f"Native media {field} disagrees with inventory: {path.name}")
            normalized = deepcopy(row)
            normalized.update({"id": stable_id, "path": canonical})
            normalized_media.append(normalized)
        if set(declared) != referenced_asset_ids:
            raise CBuilderHeadlessError("source.assetIds must list every non-narration media item in document.media exactly once.")

        timeline = timelines[0]
        if not isinstance(timeline, dict):
            raise CBuilderHeadlessError("Native timeline must be an object.")
        video = timeline.get("video") or document.get("video")
        if not isinstance(video, dict):
            raise CBuilderHeadlessError("Native timeline requires video settings.")
        for key in ("width", "height", "rateNum", "rateDen"):
            value = video.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
                raise CBuilderHeadlessError(f"Native timeline video setting {key} must be positive and finite.")
        tracks = timeline.get("tracks")
        clips = timeline.get("clips")
        if not isinstance(tracks, list) or not isinstance(clips, list) or len(tracks) > 64 or len(clips) > 20_000:
            raise CBuilderHeadlessError("Native timeline tracks/clips exceed the supported limits.")
        track_ids = [row.get("id") for row in tracks if isinstance(row, dict)]
        if len(track_ids) != len(tracks) or any(not isinstance(i, str) or not i for i in track_ids):
            raise CBuilderHeadlessError("Native track IDs must be nonempty strings.")
        if len(set(track_ids)) != len(track_ids):
            raise CBuilderHeadlessError("Native track IDs must be unique.")
        clip_ids = set()
        duration = 0.0
        normalized_clips = []
        media_kind = {row["id"]: row["kind"] for row in normalized_media}
        narration_clip_rows: dict[str, list[dict[str, Any]]] = {row["assetId"]: [] for row in narration}
        for clip in clips:
            if not isinstance(clip, dict):
                raise CBuilderHeadlessError("Native clip rows must be objects.")
            clip_id = clip.get("id")
            track_id = clip.get("trackId")
            kind = str(clip.get("kind", "")).casefold()
            start, length = clip.get("start"), clip.get("duration")
            if not isinstance(clip_id, str) or not clip_id or clip_id in clip_ids:
                raise CBuilderHeadlessError("Native clip IDs must be nonempty and unique.")
            clip_ids.add(clip_id)
            if track_id not in track_ids:
                raise CBuilderHeadlessError(f"Clip {clip_id} references a missing track.")
            if kind not in {"video", "image", "audio", "text", "layer", "shape"}:
                raise CBuilderHeadlessError(f"Unsupported native clip kind: {kind}")
            if isinstance(start, bool) or not isinstance(start, (int, float)) or not isfinite(start) or start < 0:
                raise CBuilderHeadlessError(f"Clip {clip_id} has invalid start time.")
            if isinstance(length, bool) or not isinstance(length, (int, float)) or not isfinite(length) or length <= 0 or start + length > 86_400:
                raise CBuilderHeadlessError(f"Clip {clip_id} has invalid duration.")
            duration = max(duration, float(start + length))
            row = deepcopy(clip)
            old_media_id = str(row.get("mediaId") or "")
            if kind in {"video", "image", "audio"}:
                if old_media_id not in old_media_to_asset:
                    raise CBuilderHeadlessError(f"Media clip {clip_id} references missing media.")
                stable_id = old_media_to_asset[old_media_id]
                expected_kind = media_kind[stable_id]
                if kind == "image" and expected_kind != "image" or kind == "video" and expected_kind != "video" or kind == "audio" and (expected_kind == "image" or not next((m.get("hasAudio", False) for m in normalized_media if m["id"] == stable_id), False)):
                    raise CBuilderHeadlessError(f"Clip {clip_id} kind disagrees with its media.")
                media_row = next(m for m in normalized_media if m["id"] == stable_id)
                source_duration = media_row.get("duration")
                if isinstance(source_duration, (int, float)) and not isinstance(source_duration, bool):
                    if float(source_start := row.get("sourceStart", 0.0)) + float(length) * float(row.get("speed", 1.0)) > float(source_duration) + 0.05:
                        raise CBuilderHeadlessError(f"Clip {clip_id} exceeds its source media duration.")
                row["mediaId"] = stable_id
                used_media_ids.add(stable_id)
                if stable_id in narration_clip_rows:
                    narration_clip_rows[stable_id].append(row)
            else:
                if old_media_id:
                    raise CBuilderHeadlessError(f"Non-media clip {clip_id} must not reference media.")
                row["mediaId"] = ""
            speed = row.get("speed", 1.0)
            source_start = row.get("sourceStart", 0.0)
            if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not isfinite(speed) or speed <= 0:
                raise CBuilderHeadlessError(f"Clip {clip_id} has invalid playback speed.")
            if isinstance(source_start, bool) or not isinstance(source_start, (int, float)) or not isfinite(source_start) or source_start < 0:
                raise CBuilderHeadlessError(f"Clip {clip_id} has invalid source in-point.")
            normalized_clips.append(row)
        if used_media_ids != set(media_kind):
            raise CBuilderHeadlessError("Every native media item must be used by at least one timeline clip.")

        narration_timeline = []
        for source in narration:
            rows = sorted(narration_clip_rows[source["assetId"]], key=lambda row: float(row.get("sourceStart", 0)))
            if not rows:
                raise CBuilderHeadlessError(f"Native document omits narration source: {source['filename']}")
            cursor = 0.0
            shift = None
            for row in rows:
                speed = float(row.get("speed", 1.0))
                source_start = float(row.get("sourceStart", 0.0))
                clip_duration = float(row["duration"])
                if abs(speed - 1.0) > 0.0001 or row.get("speedCurve") is not None or abs(source_start - cursor) > 0.002:
                    raise CBuilderHeadlessError("Narration must preserve full source coverage and original playback speed.")
                expected_start = float(source["offsetSeconds"]) + source_start
                current_shift = float(row["start"]) - expected_start
                if current_shift < -0.002 or shift is not None and abs(current_shift - shift) > 0.002:
                    raise CBuilderHeadlessError("Narration timing/order was changed in the timeline plan.")
                shift = current_shift if shift is None else shift
                cursor += clip_duration
                narration_timeline.append((float(row["start"]), float(row["start"]) + clip_duration, source["order"], source_start, row["id"]))
            if abs(cursor - float(source["durationSeconds"])) > 0.002:
                raise CBuilderHeadlessError(f"Timeline omits part of narration source {source['filename']}.")
        narration_timeline.sort()
        if any(a[1] > b[0] + 0.002 for a, b in zip(narration_timeline, narration_timeline[1:])):
            raise CBuilderHeadlessError("Narration audio clips overlap on the timeline.")
        if duration <= 0:
            raise CBuilderHeadlessError("Timeline plan contains no clips.")

        document["media"] = normalized_media
        timeline["clips"] = normalized_clips
        document["timelines"] = timelines
        active_id = document.get("activeTimelineId")
        if active_id != timeline.get("id"):
            raise CBuilderHeadlessError("activeTimelineId must reference the only timeline.")
        return document

    def _archive_used_visuals(self, root: Path, project_root: Path, project: dict,
                              assets: list[MediaAsset]) -> dict[str, Any]:
        with self._root_lock(root):
            self._recover_pending(root)
            return self._archive_used_visuals_locked(root, project_root, project, assets)

    def _archive_used_visuals_locked(self, root: Path, project_root: Path, project: dict,
                                     assets: list[MediaAsset]) -> dict[str, Any]:
        timeline = TimelineDocument.from_dict(project["timeline"])
        by_id = {a.asset_id: a for a in assets}
        used_ids = {clip.asset_id for clip in timeline.clips if clip.kind in {"video", "image"}}
        moves = []
        reserved = set()
        for asset_id in sorted(used_ids):
            asset = by_id.get(asset_id)
            if asset is None:
                continue
            source = Path(asset.path).resolve()
            if not _inside(source, root) or source.is_symlink() or not source.is_file():
                raise CBuilderHeadlessError(f"Refusing to archive unsafe source media: {source}")
            relative = source.relative_to(root)
            if "used" in {part.casefold() for part in relative.parts}:
                raise CBuilderHeadlessError(f"Source media is already in a used archive: {source}")
            if relative.parts and relative.parts[0].casefold() in {"clips", "supporting clips"}:
                archive_root = root / relative.parts[0]
                archive_relative = Path(*relative.parts[1:])
                if not archive_relative.parts or archive_root.is_symlink() or not archive_root.is_dir():
                    raise CBuilderHeadlessError(f"Unsafe source media library: {archive_root}")
            else:
                archive_root, archive_relative = root, relative
            base = archive_root / "used" / archive_relative
            target = base
            suffix = 1
            while target.exists() or target.is_symlink() or target in reserved:
                suffix += 1
                target = base.with_name(f"{base.stem} ({suffix}){base.suffix}")
                if suffix > 100_000:
                    raise CBuilderHeadlessError("Too many used-media filename collisions.")
            reserved.add(target)
            stat = source.stat()
            moves.append({"source": str(source), "target": str(target),
                          "size": stat.st_size, "mtimeNs": stat.st_mtime_ns,
                          "sha256": _file_hash(source), "assetId": asset_id})
        if not moves:
            return {"verified": True, "sourcesMoved": False, "movedCount": 0, "expectedCount": 0}
        journal = root / ".hyperfame-cbuilder-used.json"
        previous = {"transactions": []}
        if journal.is_symlink():
            raise CBuilderHeadlessError("Used-media journal cannot be a symbolic link.")
        if journal.exists():
            try:
                previous = json.loads(journal.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise CBuilderHeadlessError("Used-media journal is unreadable; refusing new archival.") from exc
            if previous.get("state") == "pending":
                raise CBuilderHeadlessError("A pending used-media transaction requires recovery before another generation.")
        before_project = project_root / "hyperfame.project.json"
        backup_path = project_root / ".hyperfame-cbuilder-project.backup"
        if backup_path.exists():
            raise CBuilderHeadlessError("A project recovery backup already exists; manual recovery is required.")
        before_bytes = before_project.read_bytes()
        with backup_path.open("xb") as backup_stream:
            backup_stream.write(before_bytes)
            backup_stream.flush()
            os.fsync(backup_stream.fileno())
        transactions = list(previous.get("transactions", []))
        path_map = {str(Path(item["source"]).resolve()): item["target"] for item in moves}
        expected_project = deepcopy(project)
        self._apply_archive_path_map(expected_project, path_map, root)
        record = {"version": 1, "state": "pending", "project": str(project_root),
                  "backup": str(backup_path), "backupSha256": sha256(before_bytes).hexdigest(),
                  "beforeProjectRevision": project_revision(project),
                  "afterProjectRevision": project_revision(expected_project),
                  "moves": moves, "transactions": transactions}
        _atomic_json(journal, record)
        completed = []
        try:
            for item in moves:
                source, target = Path(item["source"]), Path(item["target"])
                if source.stat().st_size != item["size"] or source.stat().st_mtime_ns != item["mtimeNs"] or _file_hash(source) != item["sha256"]:
                    raise CBuilderHeadlessError(f"Source media changed during archival preflight: {source}")
                if not _inside(target.parent, root):
                    raise CBuilderHeadlessError(f"Archive destination escapes the source root: {target}")
                current = root
                for part in target.parent.relative_to(root).parts:
                    current = current / part
                    if current.exists() or current.is_symlink():
                        if current.is_symlink() or not current.is_dir():
                            raise CBuilderHeadlessError(f"Archive destination contains an unsafe path: {current}")
                    else:
                        current.mkdir()
                if target.exists() or target.is_symlink():
                    raise CBuilderHeadlessError(f"Archive destination already exists: {target}")
                os.rename(source, target)
                completed.append(item)
                if _file_hash(target) != item["sha256"]:
                    raise CBuilderHeadlessError(f"Archived media verification failed: {target}")
            moved_paths = {item["assetId"]: item["target"] for item in moves}
            for asset in project.get("assets", []):
                if asset.get("asset_id") in moved_paths:
                    asset["path"] = moved_paths[asset["asset_id"]]
                    asset["relative_path"] = Path(moved_paths[asset["asset_id"]]).relative_to(root).as_posix()
            bridge = project.get("metadata", {}).get("concat_bridge", {})
            native = bridge.get("document") if isinstance(bridge, dict) else None
            if isinstance(native, dict):
                for media in native.get("media", []):
                    for item in moves:
                        if media.get("id") == item["assetId"]:
                            media["path"] = item["target"]
            self._persist_project(project_root, project)
            record["state"] = "committed"
            record["movedCount"] = len(completed)
            record["transactions"] = transactions + [{
                "project": str(project_root), "movedCount": len(completed),
                "moves": moves, "committedAtNs": time.time_ns(),
            }]
            _atomic_json(journal, record)
            backup_path.unlink(missing_ok=True)
            return {"verified": True, "sourcesMoved": True,
                    "movedCount": len(completed), "expectedCount": len(moves),
                    "archiveJournal": str(journal)}
        except Exception as exc:
            rollback_errors = []
            if not rollback_errors and disk_revision == record.get("afterProjectRevision"):
                try:
                    with tempfile.NamedTemporaryFile("wb", prefix=".hyperfame-project-restore-",
                                                     dir=project_root, delete=False) as restore:
                        restore.write(before_bytes)
                        restore.flush()
                        os.fsync(restore.fileno())
                        restore_path = Path(restore.name)
                    os.replace(restore_path, before_project)
                except OSError as rollback_exc:
                    rollback_errors.append(str(rollback_exc))
            for item in reversed(completed):
                source, target = Path(item["source"]), Path(item["target"])
                try:
                    if source.exists() or source.is_symlink():
                        raise OSError(f"Original path occupied; preserving {target}")
                    if _file_hash(target) != item["sha256"]:
                        raise OSError(f"Archived file changed; preserving {target}")
                    source.parent.mkdir(parents=True, exist_ok=True)
                    os.rename(target, source)
                except OSError as rollback_exc:
                    rollback_errors.append(str(rollback_exc))
            record["state"] = "pending" if rollback_errors else "rolled_back"
            record["error"] = str(exc)
            record["rollbackErrors"] = rollback_errors
            _atomic_json(journal, record)
            if not rollback_errors:
                backup_path.unlink(missing_ok=True)
                self._refresh_open_session(project_root)
            if rollback_errors:
                raise CBuilderHeadlessError(
                    f"Used-media archival failed: {exc}. Recovery required; files preserved: {rollback_errors}"
                ) from exc
            raise CBuilderHeadlessError(f"Used-media archival failed and was rolled back: {exc}") from exc

    def generate(self, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("confirm") is not True:
            raise CBuilderHeadlessError("Generation requires confirm:true.")
        expected = args.get("expectedRevision")
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise CBuilderHeadlessError("expectedRevision must be a 64-character lowercase SHA-256 revision.")
        inspect_args = {"projectFolder": args.get("projectFolder")} if args.get("projectFolder") else {}
        if args.get("story"):
            inspect_args["story"] = args["story"]
        state = self._inspect_state(inspect_args)
        if state.get("selectionRequired"):
            raise CBuilderHeadlessError("Select a story by running inspection with its exact story name.")
        if state["revision"] != expected:
            raise CBuilderHeadlessError("C Builder source inventory changed; inspect again before generation.")
        root = Path(state["projectRoot"])
        assets = state["_assets"]
        asset_by_id = {asset.asset_id: asset for asset in assets}
        state["sections"] = state["_sections"]
        state["cues"] = state["_cues"]
        state["supporting"] = state["_supporting"]
        package_metadata = state.get("_package_metadata", {})
        planning_values, planning_compatibility = self._planning_profile_preferences(
            package_metadata.get("planning_profile")
        )
        if args.get("timelinePlan") is not None:
            document = self._validate_plan(args["timelinePlan"], state, root)
        else:
            document = None

        title = str((args.get("timelinePlan") or {}).get("document", {}).get("name") or state["story"])
        title = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", title).strip(" .") or "C Builder Project"
        output_parent = root / "Zip and Project Folder"
        output_parent.mkdir(parents=True, exist_ok=True)
        project_root = output_parent / title
        suffix = 1
        while project_root.exists():
            suffix += 1
            project_root = output_parent / f"{title} ({suffix})"
            if suffix > 100_000:
                raise CBuilderHeadlessError("Too many generated project name collisions.")
        project = create_project(project_root, title)
        try:
            if document is not None:
                with tempfile.NamedTemporaryFile("w", suffix=".json", prefix=".timeline-plan-",
                                                 dir=root, encoding="utf-8", delete=False) as stream:
                    json.dump(document, stream, ensure_ascii=False, allow_nan=False)
                    temp_path = Path(stream.name)
                try:
                    imported, imported_assets = import_concat_document(temp_path, project_root, project)
                finally:
                    temp_path.unlink(missing_ok=True)
                imported["metadata"]["c_builder_headless"] = {
                    "builder_revision": expected, "story": state["story"],
                    "timeline_plan_schema": "concat.cbuilder.timeline-plan",
                    "editorial_notes": (args.get("timelinePlan") or {}).get("editorialNotes", ""),
                    "source_asset_ids": (args.get("timelinePlan") or {}).get("source", {}).get("assetIds", []),
                }
                package_metadata_applied = self._apply_package_metadata(
                    imported, assets, package_metadata, state["supporting"]
                )
                imported["metadata"]["c_builder_headless"]["planning_profile_compatibility"] = {
                    "appliedFields": [],
                    "preservedOnlyFields": planning_compatibility["preservedOnlyFields"] + (
                        ["planningProfile"] if package_metadata.get("planning_profile") else []
                    ),
                }
                save_project(project_root, imported)
                project = imported
            else:
                preference_values = dict(planning_values)
                explicit_profile = args.get("profile", {})
                if isinstance(explicit_profile, dict):
                    preference_values.update(explicit_profile)
                preferences = CBuilderPreferences.from_dict(preference_values)
                preferences.narration_asset_id = state["sections"][0]["asset_id"]
                if args.get("introSeconds"):
                    preferences.intro_duration = float(args["introSeconds"])
                intro_ids = args.get("introVideoIds") or []
                intro_root = _direct_dir(root, "intro")
                intro_assets = [a for a in assets if intro_root and _inside(Path(a.path).resolve(), intro_root.resolve())
                                and a.media_type == "video"]
                if intro_ids:
                    index = int(intro_ids[0])
                    if not 0 <= index < len(intro_assets):
                        raise CBuilderHeadlessError("introVideoIds contains an unknown intro inventory index.")
                    preferences.intro_asset_id = intro_assets[index].asset_id
                music_settings = args.get("musicSettings")
                if music_settings is not None:
                    if not isinstance(music_settings, dict) or set(music_settings) != {"enabled", "normalVolume", "supportingVolume"}:
                        raise CBuilderHeadlessError("musicSettings requires enabled, normalVolume and supportingVolume only.")
                    if type(music_settings["enabled"]) is not bool or any(
                        isinstance(music_settings[key], bool) or not isinstance(music_settings[key], (int, float))
                        or not 0 <= float(music_settings[key]) <= 1
                        for key in ("normalVolume", "supportingVolume")
                    ):
                        raise CBuilderHeadlessError("Music volumes must be numeric gains from 0 to 1.")
                    preferences.music_enabled = bool(music_settings["enabled"])
                    preferences.music_volume = float(music_settings["normalVolume"])
                preferences.validate()
                cues = state["cues"]
                plan, _ = build_timeline(
                    project_root, project, assets, cues, preferences,
                    supporting_placements=state["supporting"],
                    narration_sections=state["sections"],
                )
                project_root, project = load_project(project_root)
                project.setdefault("metadata", {}).setdefault("c_builder_headless", {}).update({
                    "builder_revision": expected, "story": state["story"],
                    "legacy_planner": True, "plan": plan,
                    "planning_profile_compatibility": planning_compatibility,
                })
                package_metadata_applied = self._apply_package_metadata(
                    project, assets, package_metadata, state["supporting"]
                )
                save_project(project_root, project)

            projects = self._service("projects")
            if projects is not None:
                projects.open(str(project_root))
                project = projects.get(str(project_root))["project"]
            archive = self._archive_used_visuals(root, project_root, project, assets)
            if projects is not None:
                final_project = projects.get(str(project_root))["project"]
            else:
                _, final_project = load_project(project_root)
            if document is not None:
                plan_record = deepcopy(args["timelinePlan"])
                bridge = final_project.get("metadata", {}).get("concat_bridge", {})
                if isinstance(bridge, dict) and isinstance(bridge.get("document"), dict):
                    plan_record["document"] = bridge["document"]
                plan_record["archive"] = archive
                plan_path = project_root / "timeline-plan.json"
                with plan_path.open("x", encoding="utf-8") as stream:
                    json.dump(plan_record, stream, ensure_ascii=False, indent=2, allow_nan=False)
                    stream.write("\n")
            timeline = TimelineDocument.from_dict(final_project["timeline"])
            return {
                "success": True, "projectPath": str(project_root),
                "projectId": final_project["project_id"], "story": state["story"],
                "revision": expected, "durationSeconds": timeline.duration,
                "trackCount": len(timeline.tracks), "clipCount": len(timeline.clips),
                "mediaCount": len(final_project["assets"]),
                "timelinePlanFile": str(project_root / "timeline-plan.json") if document is not None else None,
                "archive": archive, "packageMetadataApplied": package_metadata_applied,
                "planningProfileCompatibility": planning_compatibility,
                "rendered": False, "exported": False,
            }
        except Exception:
            # Keep a generated project if archival is pending: its manifest and
            # journal are recovery evidence. Otherwise remove only an empty or
            # incomplete folder created by this invocation.
            journal = root / ".hyperfame-cbuilder-used.json"
            if not journal.exists():
                try:
                    import shutil
                    shutil.rmtree(project_root)
                except OSError:
                    pass
            raise
