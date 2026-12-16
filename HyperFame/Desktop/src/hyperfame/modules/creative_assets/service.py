"""Project-owned asset materialization and non-destructive effect operations."""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import struct
import tempfile
import wave
from copy import deepcopy
from pathlib import Path
from typing import Any
import uuid

from hyperfame.core.settings import application_data_dir
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack

from .catalog import build_catalogue, source_root


class CreativeAssetError(ValueError):
    """A creative asset cannot be safely imported or applied."""


class ColorGradingRecipeUnavailable(CreativeAssetError):
    """A named preset is visible but its source-verified recipe is not available."""


ADJUST_BOUNDS = {
    "temperature": (2000.0, 11000.0),
    "exposure": (-3.0, 3.0),
    "tint": (-100.0, 100.0),
    "saturation": (-100.0, 100.0),
    "brightness": (-100.0, 100.0),
    "contrast": (-100.0, 100.0),
    "highlights": (-100.0, 100.0),
    "shadows": (-100.0, 100.0),
    "whites": (-100.0, 100.0),
    "blacks": (-100.0, 100.0),
    "sharpen": (0.0, 100.0),
    "fade": (0.0, 100.0),
    "vignette": (0.0, 100.0),
}


def _open_project(context) -> tuple[Path, dict[str, Any]]:
    if context is None or not getattr(context, "is_open", False):
        raise CreativeAssetError("Open a HyperFame project first.")
    root = Path(context.root).expanduser().resolve(strict=True)
    document = context.document
    if not isinstance(document, dict):
        raise CreativeAssetError("The active project document is unavailable.")
    return root, deepcopy(document)


def _safe_project_target(root: Path, relative: str) -> Path:
    candidate = (root / relative).absolute()
    if not candidate.is_relative_to(root):
        raise CreativeAssetError("Asset path escapes the active project.")
    parent = candidate.parent
    parent.mkdir(parents=True, exist_ok=True)
    resolved_parent = parent.resolve(strict=True)
    if not resolved_parent.is_relative_to(root):
        raise CreativeAssetError("Asset directory resolves outside the active project.")
    cursor = parent
    while cursor != root:
        if cursor.is_symlink():
            raise CreativeAssetError("Project asset directories cannot be symbolic links.")
        cursor = cursor.parent
    if candidate.exists() or candidate.is_symlink():
        if candidate.is_symlink() or not candidate.is_file():
            raise CreativeAssetError("Refusing to replace a non-regular project asset.")
    return candidate


def _write_once(path: Path, payload: bytes) -> Path:
    if not payload:
        raise CreativeAssetError("Refusing to write an empty creative asset.")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if path.is_symlink() or not path.is_file() or path.read_bytes() != payload:
            raise CreativeAssetError(f"Existing project asset differs; refusing to overwrite: {path.name}")
        return path
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _asset_record(
    document: dict[str, Any],
    root: Path,
    *,
    asset_id: str,
    path: Path,
    media_type: str,
    creative_asset: dict[str, Any],
    duration: float | None = None,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any]:
    assets = document.setdefault("assets", [])
    if not isinstance(assets, list):
        raise CreativeAssetError("Project assets must be a list.")
    relative = path.resolve(strict=True).relative_to(root).as_posix()
    record = {
        "asset_id": asset_id,
        "path": str(path.resolve(strict=True)),
        "relative_path": relative,
        "filename": path.name,
        "media_type": media_type,
        "extension": path.suffix.lower(),
        "size_bytes": path.stat().st_size,
        "sha256": _sha256(path.read_bytes()),
        "creative_asset": creative_asset,
    }
    if duration is not None:
        record["duration"] = float(duration)
    if width is not None:
        record["width"] = int(width)
    if height is not None:
        record["height"] = int(height)
    existing = next((item for item in assets if isinstance(item, dict) and item.get("asset_id") == asset_id), None)
    if existing is not None:
        if existing.get("sha256") != record["sha256"] or existing.get("relative_path") != relative:
            raise CreativeAssetError(f"Project already contains a different asset with ID {asset_id}.")
        return existing
    assets.append(record)
    return record


def _timeline(document: dict[str, Any]) -> TimelineDocument:
    return TimelineDocument.from_dict(document.get("timeline", {}) or {})


def _track(timeline: TimelineDocument, kind: str, name: str, requested: str | None = None) -> TimelineTrack:
    if requested:
        found = next((item for item in timeline.tracks if item.track_id == requested), None)
        if found is None or found.kind != kind or found.locked:
            raise CreativeAssetError(f"Select an unlocked {kind} track.")
        return found
    found = next((item for item in sorted(timeline.tracks, key=lambda value: value.order, reverse=True)
                  if item.kind == kind and not item.locked), None)
    if found is not None:
        return found
    found = TimelineTrack(name=name, kind=kind, order=len(timeline.tracks))
    timeline.tracks.append(found)
    return found


def _overlay_track(timeline: TimelineDocument, requested: str | None = None) -> TimelineTrack:
    if requested:
        return _track(timeline, "video", "Overlays", requested)
    existing = next(
        (item for item in timeline.tracks
         if item.kind == "video" and item.name.casefold() == "overlays" and not item.locked),
        None,
    )
    if existing is not None:
        return existing
    order = max((item.order for item in timeline.tracks), default=-1) + 1
    track = TimelineTrack(name="Overlays", kind="video", order=order)
    timeline.tracks.append(track)
    return track


def _commit(
    context, root: Path, document: dict[str, Any],
    timeline: TimelineDocument | None = None,
    label: str = "Creative Assets Change",
) -> None:
    if timeline is not None:
        document["timeline"] = timeline.to_dict()
    if hasattr(context, "replace_document_undoable"):
        context.replace_document_undoable(document, label)
    else:
        context.replace_document(document, persist=True)


def _builtin_sound_bytes(sound: dict[str, Any]) -> bytes:
    if sound["kind"] == "bundled":
        source = source_root() / sound["source_path"]
        if not source.is_file() or source.is_symlink():
            raise CreativeAssetError(f"Bundled sound is missing: {sound['name']}")
        payload = source.read_bytes()
        expected = sound.get("wav_sha256")
        if expected and _sha256(payload) != expected:
            raise CreativeAssetError(f"Bundled sound hash mismatch: {sound['name']}")
        return payload

    voice_by_id = {
        "sfx.whoosh": "Whoosh",
        "sfx.impact": "Impact",
        "sfx.click": "Click",
        "sfx.pop": "Pop",
        "sfx.chime": "Chime",
        "sfx.riser": "Riser",
    }
    voice = voice_by_id.get(sound["id"])
    if voice is None:
        raise CreativeAssetError("Unknown synthesized sound ID.")
    return _synthesize_wav(voice, int(sound["duration_ms"]))


def _synthesize_wav(voice: str, duration_ms: int) -> bytes:
    """Bit-compatible port of the upstream deterministic 48 kHz mono SFX generator."""
    rate = 48000
    samples = rate * duration_ms // 1000
    data_length = samples * 2
    output = bytearray()
    output.extend(b"RIFF")
    output.extend(struct.pack("<I", 36 + data_length))
    output.extend(b"WAVEfmt ")
    output.extend(struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16))
    output.extend(b"data")
    output.extend(struct.pack("<I", data_length))

    rng = 0x6D2B79F5
    low = 0.0
    tau = math.tau
    for index in range(samples):
        t = index / rate
        x = index / max(1, samples)
        rng ^= (rng << 13) & 0xFFFFFFFF
        rng ^= rng >> 17
        rng ^= (rng << 5) & 0xFFFFFFFF
        rng &= 0xFFFFFFFF
        noise = (rng / 0xFFFFFFFF) * 2.0 - 1.0
        low = 0.94 * low + 0.06 * noise
        band = noise - low
        if voice == "Whoosh":
            value = (0.58 * band + 0.42 * low) * math.sin(math.pi * x) ** 2
        elif voice == "Impact":
            value = 0.78 * math.sin(tau * (48.0 * t + 7.0 * (1.0 - math.exp(-9.0 * t)))) * math.exp(-7.0 * t) + 0.22 * noise * math.exp(-40.0 * t)
        elif voice == "Click":
            value = (0.5 * noise + 0.5 * math.sin(tau * 1800.0 * t)) * math.exp(-65.0 * t)
        elif voice == "Pop":
            value = math.sin(tau * (190.0 * t + 3.0 * (1.0 - math.exp(-30.0 * t)))) * math.exp(-20.0 * t)
        elif voice == "Chime":
            value = (math.sin(tau * 660.0 * t) + 0.42 * math.sin(tau * 990.0 * t) + 0.18 * math.sin(tau * 1320.0 * t)) * 0.55 * math.exp(-4.2 * t)
        elif voice == "Riser":
            value = (0.44 * band + 0.38 * low + 0.18 * math.sin(tau * (180.0 * t + 340.0 * t * t))) * x ** 2
        else:
            raise CreativeAssetError(f"Unsupported synthesized sound voice: {voice}")
        envelope = min(1.0, max(0.0, t / 0.004)) * min(1.0, max(0.0, (1.0 - x) / 0.08))
        sample = max(-32768, min(32767, int(math.floor(value * envelope * 0.76 * 32767.0 + 0.5))
                                  if value >= 0 else int(math.ceil(value * envelope * 0.76 * 32767.0 - 0.5))))
        output.extend(struct.pack("<h", sample))
    return bytes(output)


def add_builtin_sound_to_timeline(
    context,
    sound_id: str,
    *,
    start: float | None = None,
    track_id: str | None = None,
) -> str:
    catalogue = build_catalogue()
    sound = next((item for item in catalogue["sounds"] if item["id"] == sound_id), None)
    if sound is None:
        raise CreativeAssetError(f"Unknown built-in sound: {sound_id}")
    root, document = _open_project(context)
    payload = _builtin_sound_bytes(sound)
    filename = sound_id.replace(".", "-") + ".wav"
    target = _safe_project_target(root, f"audio/sfx/{filename}")
    _write_once(target, payload)
    asset_id = "creative-sfx-" + sound_id.replace(".", "-")
    _asset_record(
        document, root, asset_id=asset_id, path=target, media_type="audio",
        duration=sound["duration_seconds"],
        creative_asset={
            "kind": "sound", "id": sound_id, "name": sound["name"],
            "category": sound["category"], "license": "CC0-1.0",
            "source_repository": catalogue["source_repository"],
            "source_path": sound["source_path"], "sha256": _sha256(payload),
        },
    )
    timeline = _timeline(document)
    lane = _track(timeline, "audio", "Sound Effects", track_id)
    clip_start = timeline.duration if start is None else float(start)
    if not math.isfinite(clip_start) or clip_start < 0:
        raise CreativeAssetError("Sound placement time must be a non-negative finite number.")
    clip = TimelineClip(
        asset_id=asset_id, track_id=lane.track_id, start=clip_start,
        duration=float(sound["duration_seconds"]), kind="audio",
        volume=float(sound["default_gain"]), label=sound["name"],
        properties={"creative_asset_id": sound_id, "license": "CC0-1.0"},
    )
    timeline.clips.append(clip)
    timeline.duration = max(timeline.duration, clip.end)
    _commit(context, root, document, timeline, "Add Built-in Sound Effect")
    return clip.clip_id


def import_user_sound_to_mine(source_file: str | Path) -> dict[str, Any]:
    """Copy a user-owned WAV into the offline Mine library without claiming a license."""
    raw_source = Path(source_file).expanduser()
    if raw_source.is_symlink():
        raise CreativeAssetError("Symbolic-link sound sources are not accepted.")
    source = raw_source.resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != ".wav":
        raise CreativeAssetError("Mine currently accepts regular WAV files only.")
    try:
        with wave.open(str(source), "rb") as audio:
            frames = audio.getnframes()
            rate = audio.getframerate()
            if frames <= 0 or rate <= 0:
                raise CreativeAssetError("The WAV file has no usable audio frames.")
            duration = frames / rate
    except (wave.Error, OSError) as exc:
        raise CreativeAssetError(f"Unable to read WAV metadata: {exc}") from exc
    if source.stat().st_size > 100 * 1024 * 1024:
        raise CreativeAssetError("Mine WAV files must be no larger than 100 MB.")
    payload = source.read_bytes()
    digest = _sha256(payload)
    folder = application_data_dir() / "creative-assets" / "mine"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{digest}.wav"
    sidecar = folder / f"{digest}.json"
    _write_once(target, payload)
    if sidecar.is_symlink():
        raise CreativeAssetError("Symbolic-link Mine metadata is not accepted.")
    if sidecar.is_file():
        try:
            existing = json.loads(sidecar.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and existing.get("sha256") == digest:
                return {**existing, "path": str(target)}
        except (OSError, ValueError):
            pass
        sidecar.unlink()
    record = {
        "id": "mine-" + digest[:24],
        "name": source.stem,
        "filename": source.name,
        "path": str(target),
        "duration": duration,
        "sha256": digest,
        "license": "user-provided; not verified by HyperFame",
    }
    _write_once(sidecar, json.dumps(record, ensure_ascii=False, indent=2).encode("utf-8"))
    return record


def list_mine_sounds() -> list[dict[str, Any]]:
    folder = application_data_dir() / "creative-assets" / "mine"
    if not folder.is_dir():
        return []
    result = []
    for path in sorted(folder.glob("*.wav")):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            with wave.open(str(path), "rb") as audio:
                duration = audio.getnframes() / audio.getframerate()
        except (wave.Error, OSError, ZeroDivisionError):
            continue
        digest = _sha256(path.read_bytes())
        sidecar = folder / f"{digest}.json"
        record = {}
        if sidecar.is_file() and not sidecar.is_symlink():
            try:
                loaded = json.loads(sidecar.read_text(encoding="utf-8"))
                record = loaded if isinstance(loaded, dict) else {}
            except (OSError, ValueError):
                record = {}
        if record.get("sha256") not in {None, digest}:
            continue
        result.append({
            "id": "mine-" + digest[:24],
            "name": str(record.get("name") or path.stem),
            "filename": str(record.get("filename") or path.name),
            "path": str(path), "duration": duration, "sha256": digest,
            "license": str(record.get("license") or "user-provided; not verified by HyperFame"),
        })
    return result


def remove_mine_sound(sound_id: str) -> bool:
    """Remove a global Mine WAV; project-owned copies are deliberately untouched."""
    sound = next((item for item in list_mine_sounds() if item["id"] == sound_id), None)
    if sound is None:
        return False
    folder = (application_data_dir() / "creative-assets" / "mine").resolve(strict=True)
    path = Path(sound["path"])
    if path.is_symlink():
        raise CreativeAssetError("Symbolic-link Mine entries cannot be removed.")
    resolved = path.resolve(strict=True)
    if resolved.parent != folder or resolved.suffix.lower() != ".wav":
        raise CreativeAssetError("Mine entry path is outside the managed library.")
    resolved.unlink()
    sidecar = folder / f"{sound['sha256']}.json"
    if sidecar.is_file() and not sidecar.is_symlink() and sidecar.resolve(strict=True).parent == folder:
        sidecar.unlink()
    return True


def add_mine_sound_to_timeline(
    context,
    sound_id: str,
    *,
    start: float | None = None,
    track_id: str | None = None,
) -> str:
    sound = next((item for item in list_mine_sounds() if item["id"] == sound_id), None)
    if sound is None:
        raise CreativeAssetError(f"Mine sound is no longer available: {sound_id}")
    root, document = _open_project(context)
    payload = Path(sound["path"]).read_bytes()
    relative = f"audio/sfx/mine/{sound['sha256']}.wav"
    target = _safe_project_target(root, relative)
    _write_once(target, payload)
    asset_id = "creative-" + sound_id
    _asset_record(
        document, root, asset_id=asset_id, path=target, media_type="audio",
        duration=sound["duration"],
        creative_asset={
            "kind": "user-sound", "id": sound_id, "name": sound["name"],
            "license": sound["license"], "sha256": sound["sha256"],
        },
    )
    timeline = _timeline(document)
    lane = _track(timeline, "audio", "Sound Effects", track_id)
    clip_start = timeline.duration if start is None else float(start)
    if not math.isfinite(clip_start) or clip_start < 0:
        raise CreativeAssetError("Sound placement time must be a non-negative finite number.")
    clip = TimelineClip(
        asset_id=asset_id, track_id=lane.track_id, start=clip_start,
        duration=float(sound["duration"]), kind="audio", volume=1.0,
        label=sound["name"],
        properties={"creative_asset_id": sound_id, "license": sound["license"]},
    )
    timeline.clips.append(clip)
    timeline.duration = max(timeline.duration, clip.end)
    _commit(context, root, document, timeline, "Add Mine Sound Effect")
    return clip.clip_id


def add_overlay_to_timeline(
    context,
    overlay_id: str,
    *,
    start: float | None = None,
    duration: float = 5.0,
    track_id: str | None = None,
) -> str:
    catalogue = build_catalogue()
    overlay = next((item for item in catalogue["overlays"] if item["id"] == overlay_id), None)
    if overlay is None:
        raise CreativeAssetError(f"Unknown overlay asset: {overlay_id}")
    root, document = _open_project(context)
    source = source_root() / overlay["source_path"]
    if not source.is_file() or source.is_symlink():
        raise CreativeAssetError(f"Overlay PNG is missing: {overlay_id}")
    payload = source.read_bytes()
    target = _safe_project_target(root, f"overlay-assets/{overlay_id}.png")
    _write_once(target, payload)
    asset_id = "creative-overlay-" + overlay_id
    _asset_record(
        document, root, asset_id=asset_id, path=target, media_type="image",
        width=int(overlay["width"]), height=int(overlay["height"]),
        creative_asset={
            "kind": "overlay", "id": overlay_id, "name": overlay["name"],
            "category": overlay["category"], "license": overlay["license"],
            "origin": overlay.get("origin", ""),
            "source_path": overlay["source_path"], "sha256": _sha256(payload),
        },
    )
    timeline = _timeline(document)
    lane = _overlay_track(timeline, track_id)
    clip_start = timeline.duration if start is None else float(start)
    clip_duration = float(duration)
    if not math.isfinite(clip_start) or clip_start < 0 or not math.isfinite(clip_duration) or clip_duration <= 0:
        raise CreativeAssetError("Overlay start and duration must be valid positive timeline values.")
    clip = TimelineClip(
        asset_id=asset_id, track_id=lane.track_id, start=clip_start,
        duration=clip_duration, kind="image", opacity=1.0,
        label=overlay["name"], properties={"creative_asset_id": overlay_id, "overlay": True},
    )
    timeline.clips.append(clip)
    timeline.duration = max(timeline.duration, clip.end)
    _commit(context, root, document, timeline, "Add PNG Overlay")
    return clip.clip_id


def add_font_to_project(context, family: str) -> list[str]:
    """Install a bundled family plus the source-defined script fallback stack."""
    catalogue = build_catalogue()
    font_rows = {item["family"]: item for item in catalogue["fonts"]}
    if family not in font_rows:
        raise CreativeAssetError(f"Unknown bundled font family: {family}")
    family_names = list(dict.fromkeys([family, *catalogue["font_fallback_families"]]))
    root, document = _open_project(context)
    source = source_root()
    all_asset_ids = []
    metadata = document.setdefault("metadata", {})
    creative = metadata.setdefault("creative_assets", {})
    installed = creative.setdefault("fonts", {})

    for family_name in family_names:
        font = font_rows.get(family_name)
        if font is None:
            raise CreativeAssetError(f"Required bundled fallback family is missing: {family_name}")
        family_asset_ids = []
        for face in font["files"]:
            source_path = source / face["path"]
            if not source_path.is_file() or source_path.is_symlink():
                raise CreativeAssetError(f"Bundled font file is missing: {face['file']}")
            payload = source_path.read_bytes()
            target = _safe_project_target(root, f"fonts/{face['file']}")
            _write_once(target, payload)
            asset_id = f'creative-font-{font["id"].replace(".", "-")}-{face["file"].replace(".", "-")}'
            _asset_record(
                document, root, asset_id=asset_id, path=target, media_type="font",
                creative_asset={
                    "kind": "font", "family": family_name, "file": face["file"],
                    "weight": face["weight"], "italic": face["italic"],
                    "license": font["license"], "license_path": font["license_path"],
                    "gpu_portable": True,
                    "role": "primary" if family_name == family else "script-fallback",
                    "sha256": _sha256(payload),
                },
            )
            family_asset_ids.append(asset_id)
            all_asset_ids.append(asset_id)

        license_source = source / font["license_path"]
        if not license_source.is_file() or license_source.is_symlink():
            raise CreativeAssetError(f"Font license notice is missing for {family_name}.")
        license_target = _safe_project_target(root, f"fonts/licenses/{font['license']}")
        _write_once(license_target, license_source.read_bytes())
        installed[family_name] = {
            "asset_ids": family_asset_ids,
            "files": [face["file"] for face in font["files"]],
            "license": font["license"],
            "license_path": f"fonts/licenses/{font['license']}",
            "gpu_portable": True,
            "role": "primary" if family_name == family else "script-fallback",
        }

    creative["font_fallback_stack"] = list(catalogue["font_fallback_families"])
    _commit(context, root, document, label="Install Bundled Fonts and Script Fallbacks")
    return all_asset_ids


def import_user_font_to_library(source_file: str | Path, family_name: str, license_note: str = "") -> dict[str, Any]:
    """Import a local TTF/OTF for local preview; custom fonts are not GPU-portable."""
    raw_source = Path(source_file).expanduser()
    if raw_source.is_symlink():
        raise CreativeAssetError("Symbolic-link font sources are not accepted.")
    source = raw_source.resolve(strict=True)
    if not source.is_file() or source.suffix.lower() not in {".ttf", ".otf"}:
        raise CreativeAssetError("Choose a regular TTF or OTF font file.")
    family = str(family_name).strip()
    if not family or len(family) > 128 or any(ord(char) < 32 or ord(char) == 127 for char in family):
        raise CreativeAssetError("Font family name must contain 1–128 printable characters.")
    catalogue = build_catalogue()
    reserved = {item["family"].casefold() for item in catalogue["fonts"]}
    reserved.update(str(name).casefold() for name in catalogue["font_aliases"])
    if family.casefold() in reserved:
        raise CreativeAssetError("This family name is reserved by a bundled font or alias; custom font names must be distinct.")
    note = str(license_note or "user-provided; license not verified").strip()
    if len(note) > 256:
        raise CreativeAssetError("Font license note must be 256 characters or fewer.")
    payload = source.read_bytes()
    if not payload or len(payload) > 50 * 1024 * 1024:
        raise CreativeAssetError("Font file must be non-empty and no larger than 50 MB.")
    digest = _sha256(payload)
    folder = application_data_dir() / "creative-assets" / "user-fonts"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{digest}{source.suffix.lower()}"
    _write_once(target, payload)
    record = {
        "id": "user-font-" + digest[:24],
        "family": family,
        "path": str(target),
        "filename": source.name,
        "extension": source.suffix.lower(),
        "size_bytes": len(payload),
        "sha256": digest,
        "license": note,
        "gpu_portable": False,
    }
    sidecar = folder / f"{digest}.json"
    _write_once(sidecar, json.dumps(record, ensure_ascii=False, indent=2).encode("utf-8"))
    return record


def list_user_fonts() -> list[dict[str, Any]]:
    folder = application_data_dir() / "creative-assets" / "user-fonts"
    if not folder.is_dir():
        return []
    result = []
    for sidecar in sorted(folder.glob("*.json")):
        if sidecar.is_symlink() or not sidecar.is_file():
            continue
        try:
            record = json.loads(sidecar.read_text(encoding="utf-8"))
            font_path = Path(record["path"])
            if (record.get("gpu_portable") is not False or not font_path.is_file()
                    or font_path.is_symlink() or _sha256(font_path.read_bytes()) != record.get("sha256")):
                continue
            result.append(record)
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            continue
    return result


def add_user_font_to_project(context, font_id: str) -> str:
    font = next((item for item in list_user_fonts() if item["id"] == font_id), None)
    if font is None:
        raise CreativeAssetError(f"User font is no longer available: {font_id}")
    catalogue = build_catalogue()
    add_font_to_project(context, catalogue["default_font_family"])
    root, document = _open_project(context)
    payload = Path(font["path"]).read_bytes()
    relative = f'fonts/user/{font["sha256"]}{font["extension"]}'
    target = _safe_project_target(root, relative)
    _write_once(target, payload)
    asset_id = "creative-" + font_id
    _asset_record(
        document, root, asset_id=asset_id, path=target, media_type="font",
        creative_asset={
            "kind": "user-font", "family": font["family"], "file": target.name,
            "weight": 400, "italic": False, "license": font["license"],
            "gpu_portable": False, "role": "user-installed",
            "sha256": font["sha256"],
        },
    )
    creative = document.setdefault("metadata", {}).setdefault("creative_assets", {})
    creative.setdefault("fonts", {})[font["family"]] = {
        "asset_ids": [asset_id], "files": [target.name],
        "license": font["license"], "gpu_portable": False, "role": "user-installed",
    }
    _commit(context, root, document, label="Install User Font")
    return asset_id


def apply_font_to_text_clips(context, family: str, clip_ids: list[str]) -> list[str]:
    if not clip_ids:
        raise CreativeAssetError("Select at least one text clip.")
    if any(item["family"] == family for item in build_catalogue()["fonts"]):
        add_font_to_project(context, family)
    else:
        user_font = next((item for item in list_user_fonts() if item["family"] == family), None)
        if user_font is None:
            raise CreativeAssetError(f"Font family is not installed in HyperFame: {family}")
        add_user_font_to_project(context, user_font["id"])
    root, document = _open_project(context)
    timeline = _timeline(document)
    wanted = set(clip_ids)
    applied = []
    for clip in timeline.clips:
        if clip.clip_id not in wanted:
            continue
        if clip.kind != "text":
            raise CreativeAssetError(f"Clip {clip.clip_id} is not a text clip.")
        properties = deepcopy(clip.properties or {})
        style = properties.get("text", {})
        if not isinstance(style, dict):
            raise CreativeAssetError(f"Text clip {clip.clip_id} has invalid TextStyle data.")
        style["fontFamily"] = family
        properties["text"] = style
        clip.properties = properties
        applied.append(clip.clip_id)
    if set(applied) != wanted:
        raise CreativeAssetError("Some selected IDs are not text clips.")
    _commit(context, root, document, timeline, "Apply Font to Text Clips")
    return applied


def add_text_preset_to_project(context, preset_id: str) -> str:
    catalogue = build_catalogue()
    preset = next((item for item in catalogue["text_presets"] if item["id"] == preset_id), None)
    if preset is None:
        raise CreativeAssetError(f"Unknown text preset: {preset_id}")
    root, document = _open_project(context)
    source = source_root() / preset["source_path"]
    if not source.is_file() or source.is_symlink():
        raise CreativeAssetError(f"Text preset definition is missing: {preset_id}")
    slug = "".join(character if character.isalnum() or character in "-_" else "-" for character in preset_id)
    relative = f"presets/text/{slug}.toml"
    target = _safe_project_target(root, relative)
    _write_once(target, source.read_bytes())
    metadata = document.setdefault("metadata", {})
    creative = metadata.setdefault("creative_assets", {})
    saved = creative.setdefault("text_presets", {})
    saved[preset_id] = {
        "name": preset["name"], "path": relative,
        "source_path": preset["source_path"], "license": "AGPL-3.0-or-later",
    }
    _commit(context, root, document, label="Import Text Preset")
    return relative


def _color_grade_ids(catalogue: dict[str, Any]) -> set[str]:
    return {item["id"] for item in catalogue["cinematic_luts"]} | {
        "concat.adjust",
    }


def _validate_adjust(params: dict[str, Any]) -> dict[str, float]:
    if not isinstance(params, dict) or len(params) > len(ADJUST_BOUNDS):
        raise CreativeAssetError("Color grading adjustment parameters must be an object with supported fields.")
    result: dict[str, float] = {}
    for name, value in params.items():
        bounds = ADJUST_BOUNDS.get(name)
        if bounds is None or type(value) not in (int, float) or not math.isfinite(float(value)):
            raise CreativeAssetError(f"Unsupported or invalid color grading parameter: {name}")
        number = float(value)
        if not bounds[0] <= number <= bounds[1]:
            raise CreativeAssetError(f"Color grading parameter {name} must be in {bounds}.")
        result[name] = number
    return result


def apply_color_grading_recipe(
    context,
    recipe: dict[str, Any],
    *,
    clip_ids: list[str] | None = None,
    include_images: bool = True,
    include_video: bool = True,
) -> list[str]:
    """Apply an explicit native Adjust + LUT recipe to image/video clips.

    The native effect chain is preserved. Existing manual concat.adjust stages
    are not overwritten; the preset-owned stages are tracked separately so
    clearing a preset does not erase manual grading.
    """
    if not isinstance(recipe, dict):
        raise CreativeAssetError("Color grading recipe must be an object.")
    if not include_images and not include_video:
        raise CreativeAssetError("Select Images, Video Clips, or both.")
    adjust = _validate_adjust(recipe.get("adjust", {}))
    lut_id = recipe.get("lut_id")
    lut_rows = {}
    if lut_id:
        catalogue = build_catalogue()
        lut_rows = {item["id"]: item for item in catalogue["cinematic_luts"]}
    stages: list[dict[str, Any]] = []
    if adjust:
        stages.append({"id": "concat.adjust", "params": adjust, "enabled": True})
    if lut_id:
        lut = lut_rows.get(lut_id)
        if lut is None:
            raise CreativeAssetError(f"Unknown cinematic LUT: {lut_id}")
        intensity = recipe.get("lut_intensity", 75.0)
        if type(intensity) not in (int, float) or not math.isfinite(float(intensity)) or not 0 <= float(intensity) <= 100:
            raise CreativeAssetError("LUT intensity must be between 0 and 100.")
        stages.append({"id": lut_id, "params": {"intensity": float(intensity)}, "enabled": True})
        source = source_root() / lut["source_path"]
        if not source.is_file() or source.is_symlink():
            raise CreativeAssetError(f"Cinematic LUT file is missing: {lut['file']}")
        payload = source.read_bytes()
        root, document = _open_project(context)
        lut_target = _safe_project_target(root, f"color-grading/luts/{lut['file']}")
        _write_once(lut_target, payload)
        _asset_record(
            document, root, asset_id="creative-" + lut_id.replace(".", "-"),
            path=lut_target, media_type="lut",
            creative_asset={
                "kind": "cinematic-lut", "id": lut_id, "name": lut["name"],
                "license": lut["license"], "sha256": _sha256(payload),
                "source_path": lut["source_path"],
            },
        )
    else:
        root, document = _open_project(context)
    if not stages:
        raise CreativeAssetError("A color grading recipe needs an Adjust stage, a LUT stage, or both.")

    order = recipe.get("order")
    if order is not None:
        expected = (["adjust"] if adjust else []) + (["lut"] if lut_id else [])
        if not isinstance(order, list) or set(order) != set(expected) or len(order) != len(expected):
            raise CreativeAssetError("Recipe order must contain each present stage exactly once.")
        stage_map = {"adjust": stages[0] if adjust else None, "lut": stages[-1] if lut_id else None}
        stages = [stage_map[key] for key in order]

    timeline = _timeline(document)
    wanted = set(clip_ids or [])
    applied = []
    for clip in timeline.clips:
        if wanted and clip.clip_id not in wanted:
            continue
        if clip.kind == "image" and not include_images:
            continue
        if clip.kind == "video" and not include_video:
            continue
        if clip.kind not in {"image", "video"}:
            continue
        properties = deepcopy(clip.properties or {})
        if not isinstance(properties, dict):
            raise CreativeAssetError(f"Clip {clip.clip_id} has invalid properties.")
        effects = properties.get("videoEffects", [])
        if not isinstance(effects, list):
            raise CreativeAssetError(f"Clip {clip.clip_id} has an invalid effect chain.")
        previous = properties.get("creative_color_grading", {})
        old_stages = previous.get("stages", []) if isinstance(previous, dict) else []
        effects = list(effects)
        for old in old_stages if isinstance(old_stages, list) else []:
            for index in range(len(effects) - 1, -1, -1):
                if effects[index] == old:
                    effects.pop(index)
                    break
        effects.extend(deepcopy(stages))
        properties["videoEffects"] = effects
        properties["creative_color_grading"] = {
            "recipe_id": str(recipe.get("id") or "custom"),
            "name": str(recipe.get("name") or "Custom Color Grade"),
            "stages": deepcopy(stages),
            "order": [stage["id"] for stage in stages],
        }
        clip.properties = properties
        applied.append(clip.clip_id)
    if wanted and len(applied) != len(wanted):
        missing = wanted - set(applied)
        raise CreativeAssetError("Some selected clips are not eligible image/video targets: " + ", ".join(sorted(missing)))
    if not applied:
        raise CreativeAssetError("No eligible image or video clips were selected.")
    _commit(context, root, document, timeline, "Apply Color Grading")
    return applied


def apply_named_color_grading_preset(
    context,
    preset_id: str,
    *,
    clip_ids: list[str] | None = None,
    include_images: bool = True,
    include_video: bool = True,
) -> list[str]:
    catalogue = build_catalogue()
    preset = next((item for item in catalogue["color_grading_presets"] if item["id"] == preset_id), None)
    if preset is None:
        raise CreativeAssetError(f"Unknown Color Grading Preset: {preset_id}")
    if not preset.get("recipe"):
        raise ColorGradingRecipeUnavailable(
            f"{preset['name']} is visible in the source UI, but its exact LUT/filter recipe "
            "was not present in the pinned source definitions. No values were guessed."
        )
    return apply_color_grading_recipe(
        context, preset["recipe"], clip_ids=clip_ids,
        include_images=include_images, include_video=include_video,
    )


def clear_color_grading(context, clip_ids: list[str] | None = None) -> list[str]:
    """Remove only preset-owned stages; preserve independent manual Adjust stages."""
    root, document = _open_project(context)
    timeline = _timeline(document)
    wanted = set(clip_ids or [])
    cleared = []
    for clip in timeline.clips:
        if wanted and clip.clip_id not in wanted:
            continue
        properties = deepcopy(clip.properties or {})
        if not isinstance(properties, dict):
            continue
        previous = properties.get("creative_color_grading")
        if not isinstance(previous, dict):
            continue
        effects = list(properties.get("videoEffects", []))
        for old in previous.get("stages", []):
            for index in range(len(effects) - 1, -1, -1):
                if effects[index] == old:
                    effects.pop(index)
                    break
        properties["videoEffects"] = effects
        properties.pop("creative_color_grading", None)
        clip.properties = properties
        cleared.append(clip.clip_id)
    if not cleared:
        return []
    _commit(context, root, document, timeline, "Clear Color Grading")
    return cleared


def apply_filter_look_layer(
    context,
    look_id: str,
    *,
    opacity: float = 1.0,
) -> str:
    """Apply one source filter look as a native full-duration layer effect."""
    catalogue = build_catalogue()
    look = next((item for item in catalogue["color_looks"] if item["id"] == look_id), None)
    if look is None:
        raise CreativeAssetError(f"Unknown source filter look: {look_id}")
    if type(opacity) not in (int, float) or not math.isfinite(float(opacity)) or not 0 <= float(opacity) <= 1:
        raise CreativeAssetError("Filter look layer opacity must be between 0 and 1.")
    root, document = _open_project(context)
    timeline = _timeline(document)
    duration = max(
        float(timeline.duration),
        max((clip.end for clip in timeline.clips), default=0.0),
    )
    if duration <= 0:
        raise CreativeAssetError("Add media to the timeline before applying a full-duration filter look.")
    creative = document.setdefault("metadata", {}).setdefault("creative_assets", {})
    if not isinstance(creative, dict):
        raise CreativeAssetError("Creative Assets project metadata is malformed.")
    owned = creative.setdefault("filter_look_layers", {})
    if not isinstance(owned, dict):
        raise CreativeAssetError("Creative Assets filter-look metadata is malformed.")

    existing = next(
        (clip for clip in timeline.clips if owned.get(clip.clip_id) == look_id),
        None,
    )
    if existing is not None:
        existing.duration = duration
        existing.opacity = float(opacity)
        existing.label = f"Look: {look['name']}"
        _commit(context, root, document, timeline, "Update Filter Look Layer")
        return existing.clip_id

    track = TimelineTrack(
        name=f"Filter Look — {look['name']}",
        kind="video",
        order=max((item.order for item in timeline.tracks), default=-1) + 1,
    )
    timeline.tracks.append(track)
    clip_id = str(uuid.uuid4())
    clip = TimelineClip(
        asset_id=f"creative-filter-look:{look_id}",
        track_id=track.track_id,
        start=0.0,
        duration=duration,
        kind="layer",
        clip_id=clip_id,
        volume=1.0,
        opacity=float(opacity),
        label=f"Look: {look['name']}",
        properties={"videoEffects": [{"id": look_id}]},
    )
    timeline.clips.append(clip)
    timeline.duration = duration
    owned[clip_id] = look_id
    _commit(context, root, document, timeline, "Add Filter Look Layer")
    return clip_id


def clear_filter_look_layers(context, clip_ids: list[str] | None = None) -> list[str]:
    """Remove only Creative Assets-owned look layers and their empty tracks."""
    root, document = _open_project(context)
    timeline = _timeline(document)
    creative = document.get("metadata", {}).get("creative_assets", {})
    if not isinstance(creative, dict):
        return []
    owned = creative.get("filter_look_layers", {})
    if not isinstance(owned, dict) or not owned:
        return []
    wanted = set(clip_ids or owned.keys())
    removed = []
    removed_track_ids = set()
    kept = []
    for clip in timeline.clips:
        if clip.clip_id in owned and clip.clip_id in wanted:
            removed.append(clip.clip_id)
            removed_track_ids.add(clip.track_id)
        else:
            kept.append(clip)
    if not removed:
        return []
    timeline.clips = kept
    for clip_id in removed:
        owned.pop(clip_id, None)
    active_track_ids = {clip.track_id for clip in timeline.clips}
    timeline.tracks = [
        track for track in timeline.tracks
        if track.track_id not in removed_track_ids
        or track.track_id in active_track_ids
        or not track.name.startswith("Filter Look — ")
    ]
    if not owned:
        creative.pop("filter_look_layers", None)
    _commit(context, root, document, timeline, "Clear Filter Look Layers")
    return removed


def write_asset_manifest(destination: str | Path | None = None) -> Path:
    """Write the SHA-256 inventory to AppData or an explicitly chosen file."""
    from .catalog import build_asset_manifest

    target = Path(destination).expanduser() if destination else (
        application_data_dir() / "creative-assets" / "asset-manifest.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(build_asset_manifest(), indent=2, ensure_ascii=False).encode("utf-8")
    fd, temporary = tempfile.mkstemp(prefix="asset-manifest-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return target


def preview_builtin_sound_path(sound_id: str) -> Path:
    """Return a local preview file without adding anything to a project timeline."""
    sound = next((item for item in build_catalogue()["sounds"] if item["id"] == sound_id), None)
    if sound is None:
        raise CreativeAssetError(f"Unknown built-in sound: {sound_id}")
    if sound["kind"] == "bundled":
        path = source_root() / sound["source_path"]
        if not path.is_file() or path.is_symlink():
            raise CreativeAssetError(f"Bundled sound is missing: {sound['name']}")
        return path
    folder = application_data_dir() / "creative-assets" / "preview"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (sound_id.replace(".", "-") + ".wav")
    payload = _builtin_sound_bytes(sound)
    descriptor, temporary = tempfile.mkstemp(prefix="sfx-preview-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return target
