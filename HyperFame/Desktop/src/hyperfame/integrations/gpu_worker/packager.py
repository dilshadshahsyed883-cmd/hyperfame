"""Native HyperFame implementation of the Concat GPU bundle contract.

This module deliberately has no Scene Builder imports, submodule lookup, Git
commands, or runtime downloads. It writes the same version-1 bundle envelope
consumed by the separately deployed GPU Worker.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Callable


PROJECT_NAMES = ("concat.json", "wolfcut.json")
SAFE_MEDIA = re.compile(r"media/[a-f0-9]{32}(?:\.[a-z0-9]{1,12})?")
LIMIT = 500 * 1024 ** 3
MAX_PROJECT_MANIFEST_BYTES = 128 * 1024 * 1024
MAX_CONTROL_BYTES = 16 * 1024 * 1024
MAX_MEDIA_REFERENCES = 20_000

RENDER_CONTRACT_ID = "concat-cuda-hybrid-v1"
RENDER_CONTRACT_VERSION = 2
COMPOUND_BUNDLE_CONTRACT_VERSION = 3
MASK_BUNDLE_CONTRACT_VERSION = 4
COMPOUND_TIMING_BUNDLE_CONTRACT_VERSION = 5
SUPPORTED_RENDER_CONTRACTS = {
    1,
    RENDER_CONTRACT_VERSION,
    COMPOUND_BUNDLE_CONTRACT_VERSION,
    MASK_BUNDLE_CONTRACT_VERSION,
    COMPOUND_TIMING_BUNDLE_CONTRACT_VERSION,
}


class BundleError(ValueError):
    """Invalid project, media reference, or GPU bundle."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _active_timeline(document: dict[str, Any]) -> dict[str, Any]:
    timelines = document.get("timelines") or [document]
    if (not isinstance(timelines, list) or not timelines
            or not all(isinstance(item, dict) for item in timelines)):
        raise BundleError("Invalid Concat project timelines.")
    return next(
        (item for item in timelines if item.get("id") == document.get("activeTimelineId")),
        timelines[0],
    )


def _requires_compound_timing(document: dict[str, Any]) -> bool:
    active = _active_timeline(document)
    styles = active.get("concatCompoundStylesV1", {})
    geometry = active.get("concatCompoundGeometryV1", {})
    if not isinstance(styles, dict) or not isinstance(geometry, dict):
        raise BundleError("Invalid compound timing metadata.")
    if any(not isinstance(style, dict) for style in styles.values()):
        raise BundleError("Invalid compound style.")
    return bool(geometry or any("animationClock" in style for style in styles.values()))


def _requires_mask_renderer(document: dict[str, Any]) -> bool:
    active = _active_timeline(document)
    styles = active.get("concatCompoundStylesV1") or {}
    if not isinstance(styles, dict):
        raise BundleError("Invalid compound styles.")
    for clip in [*(active.get("clips") or []), *styles.values()]:
        if not isinstance(clip, dict):
            raise BundleError("Invalid mask owner.")
        mask = clip.get("mask")
        if mask is not None and (
            clip.get("kind") in ("text", "shape")
            or not isinstance(mask, dict)
            or "expansion" in mask
            or "opacity" in mask
        ):
            return True
        keys = clip.get("keys") or []
        if any(
            isinstance(key, dict)
            and isinstance(key.get("property"), str)
            and key["property"].startswith("mask")
            for key in keys
        ):
            return True
    return False


def _render_contract(document: dict[str, Any]) -> dict[str, Any]:
    if _requires_compound_timing(document):
        version = COMPOUND_TIMING_BUNDLE_CONTRACT_VERSION
    elif _requires_mask_renderer(document):
        version = MASK_BUNDLE_CONTRACT_VERSION
    else:
        active = _active_timeline(document)
        styles = active.get("concatCompoundStylesV1", {})
        geometry = active.get("concatCompoundGeometryV1", {})
        if not isinstance(styles, dict) or not isinstance(geometry, dict):
            raise BundleError("Invalid compound parent metadata.")
        version = COMPOUND_BUNDLE_CONTRACT_VERSION if styles or geometry else RENDER_CONTRACT_VERSION
    return {"id": RENDER_CONTRACT_ID, "version": version}


def _transition_sfx_available(root: Path, item: dict[str, Any]) -> bool:
    """Accept only cached WAV files inside the project's dedicated SFX cache."""
    try:
        raw = Path(item["path"])
        candidate = raw if raw.is_absolute() else root / raw
        if candidate.is_symlink() or candidate.parent.is_symlink():
            return False
        resolved = candidate.resolve(strict=True)
        return (
            resolved.parent == root / ".transition-sfx-v1"
            and resolved.suffix.lower() == ".wav"
            and resolved.is_file()
        )
    except (KeyError, TypeError, ValueError, OSError):
        return False


def _apply_transition_sfx_projection(
    document: dict[str, Any], root: Path
) -> tuple[dict[str, Any], bool]:
    """Materialize HyperFame's render-only SFX projection into the Concat copy."""
    if "transitionSfxRender" not in document:
        return document, False

    result = dict(document)
    projection = result.pop("transitionSfxRender")
    enabled = result.pop("transitionSfxEnabled", True)
    if not projection or not enabled:
        return result, True
    if not isinstance(projection, dict):
        raise BundleError("Invalid transition SFX projection.")

    media = projection.get("media")
    clips = projection.get("clips")
    track = projection.get("track")
    if (
        not isinstance(media, list)
        or not isinstance(clips, list)
        or not isinstance(track, dict)
        or track.get("id") != "__transition_sfx_render"
    ):
        raise BundleError("Invalid transition SFX render records.")
    if len(media) > 56 or len(clips) > 50_000:
        raise BundleError("Transition SFX projection exceeds catalogue limits.")

    media_ids: set[str] = set()
    valid_media = []
    for item in media:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or not item["id"].startswith("__transition_sfx_media_")
            or item["id"] in media_ids
            or item.get("kind") != "audio"
            or not isinstance(item.get("path"), str)
        ):
            raise BundleError("Invalid transition SFX media.")
        media_ids.add(item["id"])
        if _transition_sfx_available(root, item):
            valid_media.append(item)

    available_ids = {item["id"] for item in valid_media}
    cue_ids: set[str] = set()
    valid_clips = []
    for clip in clips:
        if (
            not isinstance(clip, dict)
            or not isinstance(clip.get("id"), str)
            or not clip["id"].startswith("__transition_sfx_cue_")
            or clip["id"] in cue_ids
            or clip.get("kind") != "audio"
            or clip.get("trackId") != "__transition_sfx_render"
            or clip.get("mediaId") not in media_ids
        ):
            raise BundleError("Invalid transition SFX cue.")
        cue_ids.add(clip["id"])
        if clip["mediaId"] in available_ids:
            valid_clips.append(clip)

    if not valid_clips:
        return result, True

    used_media_ids = {clip["mediaId"] for clip in valid_clips}
    valid_media = [item for item in valid_media if item["id"] in used_media_ids]
    root_media = result.get("media")
    if not isinstance(root_media, list):
        raise BundleError("Concat project media must be a list.")

    timelines = result.get("timelines")
    if isinstance(timelines, list) and timelines:
        active_index = next(
            (index for index, item in enumerate(timelines)
             if isinstance(item, dict) and item.get("id") == result.get("activeTimelineId")),
            0,
        )
        active = timelines[active_index]
        if not isinstance(active, dict):
            raise BundleError("Invalid active Concat timeline.")
        tracks = active.get("tracks")
        timeline_clips = active.get("clips")
        if not isinstance(tracks, list) or not isinstance(timeline_clips, list):
            raise BundleError("Invalid active Concat timeline tracks or clips.")
        if any(item.get("id") == track["id"] for item in tracks if isinstance(item, dict)):
            raise BundleError("Transition SFX track ID collides with authored project.")
        if any(item.get("id") in cue_ids for item in timeline_clips if isinstance(item, dict)):
            raise BundleError("Transition SFX cue ID collides with authored project.")
        active = dict(active, tracks=tracks + [track], clips=timeline_clips + valid_clips)
        updated_timelines = list(timelines)
        updated_timelines[active_index] = active
        result["timelines"] = updated_timelines
    else:
        tracks = result.get("tracks")
        timeline_clips = result.get("clips")
        if not isinstance(tracks, list) or not isinstance(timeline_clips, list):
            raise BundleError("Concat project tracks and clips must be lists.")
        if any(item.get("id") == track["id"] for item in tracks if isinstance(item, dict)):
            raise BundleError("Transition SFX track ID collides with authored project.")
        if any(item.get("id") in cue_ids for item in timeline_clips if isinstance(item, dict)):
            raise BundleError("Transition SFX cue ID collides with authored project.")
        result["tracks"] = tracks + [track]
        result["clips"] = timeline_clips + valid_clips

    existing_media_ids = {
        item.get("id") for item in root_media if isinstance(item, dict)
    }
    if existing_media_ids.intersection(media_ids):
        raise BundleError("Transition SFX media ID collides with authored project.")
    result["media"] = root_media + valid_media
    return result, True


def _load_project(root: Path) -> tuple[str, dict[str, Any], bytes]:
    for filename in PROJECT_NAMES:
        path = root / filename
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            raw = stream.read(MAX_PROJECT_MANIFEST_BYTES + 1)
        size = len(raw)
        if not 0 < size <= MAX_PROJECT_MANIFEST_BYTES:
            raise BundleError(
                f"Concat project JSON must be 1-{MAX_PROJECT_MANIFEST_BYTES} bytes (got {size})."
            )
        try:
            document = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BundleError(f"Invalid Concat project JSON: {exc}") from exc
        if not isinstance(document, dict) or not isinstance(document.get("media", []), list):
            raise BundleError("Invalid Concat project media list.")
        return filename, document, raw
    raise BundleError("No concat.json or legacy wolfcut.json found.")


def media_member(source: Path) -> str:
    suffix = source.suffix.lower().lstrip(".")
    suffix = "." + suffix if re.fullmatch(r"[a-z0-9]{1,12}", suffix) else ""
    return "media/" + hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:32] + suffix


def pack(root: str | Path, destination: str | Path, *,
         progress: Callable[[int, str], None] | None = None) -> dict[str, int]:
    """Create a worker-compatible version-1 ZIP without changing source files."""
    source_root = Path(root).expanduser().resolve(strict=True)
    output = Path(destination).expanduser().absolute()
    if not source_root.is_dir() or output.exists():
        raise BundleError("Source must be a directory; destination ZIP must be new.")

    manifest_name, document, original_bytes = _load_project(source_root)
    document, projected = _apply_transition_sfx_projection(document, source_root)
    media = document.get("media", [])
    if len(media) > MAX_MEDIA_REFERENCES:
        raise BundleError("Too many media entries.")

    seen: dict[str, tuple[str, Path, str, int]] = {}
    references = []
    total_bytes = 0
    for index, item in enumerate(media):
        if progress and index % max(1, len(media) // 20) == 0:
            progress(5 + 20 * index // len(media), "Checking media…")
        if not isinstance(item, dict):
            raise BundleError("Invalid media record.")
        raw_path = item.get("path", "")
        if raw_path is None or raw_path == "":
            continue
        if not isinstance(raw_path, str):
            raise BundleError("Invalid media path.")
        candidate = Path(raw_path).expanduser()
        source = (candidate if candidate.is_absolute() else source_root / candidate).resolve(strict=True)
        if not source.is_file():
            raise BundleError(f"Media path is not a file: {raw_path}")
        identity = str(source)
        if identity not in seen:
            member = media_member(source)
            size = source.stat().st_size
            total_bytes += size
            if total_bytes > LIMIT:
                raise BundleError("Too many media bytes for one archive.")
            seen[identity] = (member, source, sha256_file(source), size)
        member, _, digest, size = seen[identity]
        references.append({"index": index, "member": member, "sha256": digest, "size": size})

    control = {
        "version": 1,
        "project_file": manifest_name,
        "references": references,
        "render_contract": _render_contract(document),
    }
    control_bytes = json.dumps(control, sort_keys=True).encode("utf-8")
    if len(control_bytes) > MAX_CONTROL_BYTES:
        raise BundleError("Bundle control manifest exceeds 16 MiB.")

    if projected:
        project_bytes = json.dumps(
            document, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        if len(project_bytes) > MAX_PROJECT_MANIFEST_BYTES:
            raise BundleError("GPU project with transition SFX exceeds 128 MiB.")
    else:
        project_bytes = original_bytes

    output.parent.mkdir(parents=True, exist_ok=True)
    archive_file = output.open("xb")
    try:
        with archive_file, zipfile.ZipFile(archive_file, "w", allowZip64=True) as archive:
            archive.writestr("bundle.json", control_bytes)
            archive.writestr(
                "project/" + manifest_name,
                project_bytes,
                compress_type=zipfile.ZIP_DEFLATED,
            )
            completed = 0
            size_total = max(1, total_bytes)
            last_percent = -1
            for member, source, expected_digest, expected_size in seen.values():
                written = 0
                digest = hashlib.sha256()
                with source.open("rb") as reader, archive.open(member, "w", force_zip64=True) as writer:
                    for block in iter(lambda: reader.read(1024 * 1024), b""):
                        written += len(block)
                        if written > expected_size:
                            raise BundleError("Media changed while preparing bundle.")
                        digest.update(block)
                        writer.write(block)
                        completed += len(block)
                        percent = 25 + 40 * completed // size_total
                        if progress and percent != last_percent:
                            progress(percent, "Writing ZIP…")
                            last_percent = percent
                if written != expected_size or digest.hexdigest() != expected_digest:
                    raise BundleError("Media changed while preparing bundle.")
    except BaseException:
        output.unlink(missing_ok=True)
        raise

    return {
        "files": len(seen),
        "references": len(references),
        "bytes": total_bytes,
    }


def restore(archive_path: str | Path, destination: str | Path, *,
            progress: Callable[[int, str], None] | None = None) -> dict[str, Any]:
    """Safely restore a version-1 worker bundle for local round-trip verification."""
    archive_path = Path(archive_path).expanduser().resolve(strict=True)
    output = Path(destination).expanduser().absolute()
    if output.exists():
        raise BundleError("Destination already exists; will not overwrite.")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".hyperfame-concat-transfer-", dir=output.parent))
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(set(names)) or "bundle.json" not in names:
                raise BundleError("Duplicate or missing archive entry.")
            if sum(info.file_size for info in infos) > LIMIT:
                raise BundleError("Archive is too large to extract.")
            if any(stat.S_ISLNK(info.external_attr >> 16) for info in infos):
                raise BundleError("Archive contains a symlink.")

            control_size = archive.getinfo("bundle.json").file_size
            if not 0 < control_size <= MAX_CONTROL_BYTES:
                raise BundleError("Invalid bundle control manifest size.")
            try:
                control = json.loads(archive.read("bundle.json"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise BundleError(f"Invalid bundle control manifest: {exc}") from exc
            if (
                not isinstance(control, dict)
                or control.get("version") != 1
                or control.get("project_file") not in PROJECT_NAMES
            ):
                raise BundleError("Unsupported bundle format.")

            declared = control.get("render_contract")
            if "render_contract" in control and (
                not isinstance(declared, dict)
                or declared.get("id") != RENDER_CONTRACT_ID
                or type(declared.get("version")) is not int
                or declared["version"] not in SUPPORTED_RENDER_CONTRACTS
            ):
                raise BundleError("Concat ZIP render contract does not match this GPU worker.")

            references = control.get("references")
            if not isinstance(references, list) or len(references) > MAX_MEDIA_REFERENCES:
                raise BundleError("Invalid media references.")
            members: dict[str, tuple[str, int]] = {}
            for item in references:
                if not isinstance(item, dict):
                    raise BundleError("Invalid media reference.")
                member = item.get("member")
                if not isinstance(member, str) or not SAFE_MEDIA.fullmatch(member):
                    raise BundleError("Unsafe media path.")
                if type(item.get("index")) is not int or type(item.get("size")) is not int:
                    raise BundleError("Invalid media reference index or size.")
                digest = item.get("sha256")
                if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
                    raise BundleError("Invalid media checksum.")
                if item["size"] < 0 or (
                    member in members and members[member] != (digest, item["size"])
                ):
                    raise BundleError("Conflicting media reference.")
                members[member] = (digest, item["size"])

            project_name = control["project_file"]
            project_member = "project/" + project_name
            if set(names) != {"bundle.json", project_member, *members}:
                raise BundleError("Archive has missing or unexpected files.")
            project_size = archive.getinfo(project_member).file_size
            if not 0 < project_size <= MAX_PROJECT_MANIFEST_BYTES:
                raise BundleError("Invalid packaged Concat project JSON size.")
            original = archive.read(project_member)
            try:
                document = json.loads(original.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise BundleError(f"Invalid packaged Concat project JSON: {exc}") from exc
            if not isinstance(document, dict) or not isinstance(document.get("media", []), list):
                raise BundleError("Invalid packaged Concat project.")
            if _requires_compound_timing(document) and (
                not declared or declared.get("version") != COMPOUND_TIMING_BUNDLE_CONTRACT_VERSION
            ):
                raise BundleError("Independent compound timing requires render contract version 5.")

            expected_indices = set()
            for index, item in enumerate(document.get("media", [])):
                if not isinstance(item, dict):
                    raise BundleError("Invalid media record in packaged project.")
                raw_path = item.get("path")
                if raw_path is None or raw_path == "":
                    continue
                if not isinstance(raw_path, str):
                    raise BundleError("Invalid media path in packaged project.")
                expected_indices.add(index)

            restored_indices = set()
            for item in references:
                index = item["index"]
                if index not in expected_indices or index in restored_indices:
                    raise BundleError("Unexpected or duplicate media index.")
                restored_indices.add(index)
                document["media"][index]["path"] = str(output / item["member"])
            if restored_indices != expected_indices:
                raise BundleError("Missing bundled media reference.")

            completed = 0
            size_total = max(1, sum(size for _, size in members.values()))
            last_percent = -1
            for member, (expected_digest, expected_size) in members.items():
                if archive.getinfo(member).file_size != expected_size:
                    raise BundleError("Archive media size differs from its reference.")
                target = staging / member
                target.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                written = 0
                with archive.open(member, "r") as reader, target.open("xb") as writer:
                    for block in iter(lambda: reader.read(1024 * 1024), b""):
                        written += len(block)
                        if written > expected_size:
                            raise BundleError("Archive media exceeds its declared size.")
                        digest.update(block)
                        writer.write(block)
                        completed += len(block)
                        percent = 65 + 30 * completed // size_total
                        if progress and percent != last_percent:
                            progress(percent, "Verifying media…")
                            last_percent = percent
                if written != expected_size or digest.hexdigest() != expected_digest:
                    raise BundleError("Archive media checksum mismatch.")

            (staging / (project_name + ".original")).write_bytes(original)
            (staging / project_name).write_text(
                json.dumps(document, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        staging.rename(output)
        return {
            "files": len(members),
            "references": len(references),
            "project": str(output / project_name),
        }
    finally:
        if staging.exists():
            shutil.rmtree(staging)
