"""Synchronize the native HyperFame timeline into an official HyperFrames project."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
from typing import Any

from hyperfame.core.project import save_project
from hyperfame.core.timeline import TimelineDocument

PINNED_UPSTREAM_REVISION = "3a8ff7f672d9ccc7424709f274f2520235af7ee9"
SYNC_SCHEMA_VERSION = 2
WORKSPACE_DIRECTORY = Path(".hyperfame") / "hyperframes"


class HyperFramesSyncError(RuntimeError):
    """Raised when native project data cannot be synchronized safely."""


@dataclass(frozen=True)
class HyperFramesSyncResult:
    workspace: Path
    composition_file: Path
    manifest_file: Path
    copied_assets: int
    clip_count: int


def _project_fingerprint(project: dict[str, Any]) -> str:
    """Fingerprint native project inputs while excluding sync metadata and save timestamps."""
    payload = dict(project)
    payload.pop("modified_at", None)
    metadata = payload.get("metadata", {})
    if isinstance(metadata, dict):
        metadata = dict(metadata)
        metadata.pop("hyperframes", None)
        payload["metadata"] = metadata
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

def is_current_sync(workspace: str | Path, project_document: dict[str, Any]) -> bool:
    """Return true only when the generated official workspace matches this native project."""
    manifest_path = Path(workspace).expanduser().resolve() / "hyperfame-sync.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (
        manifest.get("schema_version") == SYNC_SCHEMA_VERSION
        and manifest.get("native_project_sha256") == _project_fingerprint(project_document)
    )

def _safe_filename(value: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return name or "media"


def _atomic_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(value, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def _asset_source(asset: dict[str, Any], project_root: Path) -> Path:
    raw = str(asset.get("path") or "").strip()
    source = Path(raw).expanduser() if raw else Path()
    if raw and source.is_file():
        return source.resolve()
    relative = str(asset.get("relative_path") or "").strip()
    if relative:
        candidate = (project_root / relative).resolve()
        if candidate.is_file():
            return candidate
    raise HyperFramesSyncError(
        f"Media source is unavailable for asset {asset.get('asset_id') or asset.get('filename')!r}. "
        "Rescan the media folder and update the native project."
    )


def _copy_asset(asset: dict[str, Any], project_root: Path, assets_dir: Path) -> tuple[str, bool]:
    source = _asset_source(asset, project_root)
    asset_id = str(asset.get("asset_id") or "")
    identity = asset_id[:12] if asset_id else hashlib.sha1(str(source).encode()).hexdigest()[:12]
    target_name = f"{identity}-{_safe_filename(source.name)}"
    target = assets_dir / target_name
    copied = False
    if not target.is_file() or (
        target.stat().st_size != source.stat().st_size
        or target.stat().st_mtime_ns != source.stat().st_mtime_ns
    ):
        temporary = target.with_name(target.name + ".copying")
        try:
            shutil.copy2(source, temporary)
            os.replace(temporary, target)
            copied = True
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise HyperFramesSyncError(f"Unable to stage media asset {source}: {exc}") from exc
    return f"assets/{target_name}", copied


def _clip_motion_rows(clip: Any) -> dict[str, list[dict[str, Any]]]:
    """Read renderer-neutral keyframes and native Concat bulk-animation rows."""
    properties = clip.properties if isinstance(clip.properties, dict) else {}
    raw = properties.get("keyframes")
    if not raw:
        native = properties.get("concat_native_clip", {})
        raw = native.get("keys") if isinstance(native, dict) else None
    aliases = {
        "scale": ("scale_x", "scale_y"),
        "scaleX": ("scale_x",),
        "scaleY": ("scale_y",),
        "offsetX": ("position_x",),
        "offsetY": ("position_y",),
        "x": ("position_x",),
        "y": ("position_y",),
        "scale_x": ("scale_x",),
        "scale_y": ("scale_y",),
        "position_x": ("position_x",),
        "position_y": ("position_y",),
        "rotation": ("rotation",),
        "opacity": ("opacity",),
    }
    ease_map = {
        (0.0, 0.0, 1.0, 1.0): "linear",
        (0.42, 0.0, 1.0, 1.0): "ease-in",
        (0.0, 0.0, 0.58, 1.0): "ease-out",
        (0.42, 0.0, 0.58, 1.0): "ease-in-out",
    }
    rows: list[tuple[str | None, Any]] = []
    if isinstance(raw, dict):
        for property_name, values in raw.items():
            if isinstance(values, list):
                rows.extend((str(property_name), item) for item in values)
    elif isinstance(raw, list):
        rows.extend((None, item) for item in raw)
    result: dict[str, list[dict[str, Any]]] = {}
    duration = max(float(clip.duration), 1e-9)
    for mapped_property, item in rows:
        if not isinstance(item, dict):
            continue
        property_name = str(item.get("property") or mapped_property or "")
        targets = aliases.get(property_name, ())
        if not targets:
            continue
        try:
            at = float(item["at"]) if "at" in item else float(item["time"]) / duration
            value = float(item["value"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (0.0 <= at <= 1.0 and abs(value) < float("inf")):
            continue
        interpolation = item.get("interpolation")
        if interpolation not in {"linear", "hold", "ease-in", "ease-out", "ease-in-out"}:
            try:
                ease = tuple(round(float(part), 6) for part in item.get("ease", []))
            except (TypeError, ValueError):
                ease = ()
            interpolation = ease_map.get(ease, "linear")
        for target in targets:
            result.setdefault(target, []).append({
                "at": at, "value": value, "interpolation": interpolation,
            })
    for values in result.values():
        values.sort(key=lambda row: row["at"])
    return result


def _motion_value(rows: list[dict[str, Any]], at: float, default: float) -> float:
    if not rows:
        return default
    if at <= rows[0]["at"]:
        return float(rows[0]["value"])
    if at >= rows[-1]["at"]:
        return float(rows[-1]["value"])
    for left, right in zip(rows, rows[1:]):
        if left["at"] <= at <= right["at"]:
            if left["interpolation"] == "hold":
                return float(left["value"])
            span = right["at"] - left["at"]
            progress = (at - left["at"]) / span if span > 0 else 1.0
            ease = left["interpolation"]
            if ease == "ease-in":
                progress = progress * progress
            elif ease == "ease-out":
                progress = 1.0 - (1.0 - progress) ** 2
            elif ease == "ease-in-out":
                progress = progress * progress * (3.0 - 2.0 * progress)
            return float(left["value"]) + (float(right["value"]) - float(left["value"])) * progress
    return float(rows[-1]["value"])


def _motion_timing(rows: dict[str, list[dict[str, Any]]], at: float) -> str:
    for values in rows.values():
        for left, right in zip(values, values[1:]):
            if left["at"] <= at < right["at"]:
                return {
                    "linear": "linear",
                    "hold": "steps(1,end)",
                    "ease-in": "cubic-bezier(0.42,0,1,1)",
                    "ease-out": "cubic-bezier(0,0,0.58,1)",
                    "ease-in-out": "cubic-bezier(0.42,0,0.58,1)",
                }[left["interpolation"]]
    return "linear"


def _clip_motion_css(clip: Any) -> tuple[str, str]:
    """Compile native clip keyframes to deterministic HyperFrames CSS animations."""
    if clip.kind not in {"image", "video"}:
        return "", ""
    rows = _clip_motion_rows(clip)
    transform_rows = {
        key: rows[key] for key in ("scale_x", "scale_y", "position_x", "position_y", "rotation")
        if rows.get(key)
    }
    opacity_rows = rows.get("opacity", [])
    if not transform_rows and not opacity_rows:
        return "", ""

    properties = clip.properties if isinstance(clip.properties, dict) else {}
    transform = properties.get("transform", {})
    if not isinstance(transform, dict):
        transform = {}
    native = properties.get("concat_native_clip", {})
    if not isinstance(native, dict):
        native = {}
    base = {
        "scale_x": float(properties.get("scaleX", properties.get("scale", transform.get("scale", native.get("scale", 1.0))))),
        "scale_y": float(properties.get("scaleY", properties.get("scale", transform.get("scale", native.get("scale", 1.0))))),
        "position_x": float(properties.get("offsetX", transform.get("x", native.get("offsetX", 0.0)))),
        "position_y": float(properties.get("offsetY", transform.get("y", native.get("offsetY", 0.0)))),
        "rotation": float(properties.get("rotation", transform.get("rotation", native.get("rotation", 0.0)))),
    }
    identity = hashlib.sha1(str(clip.clip_id).encode("utf-8")).hexdigest()[:12]
    animation_names = []
    animation_durations = []
    animation_timings = []
    animation_fills = []
    animation_iterations = []
    css = []

    if transform_rows:
        name = f"hf-motion-{identity}-transform"
        times = sorted({row["at"] for values in transform_rows.values() for row in values})
        if len(times) == 1:
            times.append(1.0)
        declarations = []
        for at in times:
            value = {
                key: _motion_value(transform_rows.get(key, []), at, base[key])
                for key in base
            }
            transform_value = (
                f"translate({value['position_x'] * 100:.6f}%,{value['position_y'] * 100:.6f}%) "
                f"scale({max(0.05, min(8.0, value['scale_x'])):.6f},{max(0.05, min(8.0, value['scale_y'])):.6f}) "
                f"rotate({value['rotation']:.6f}deg)"
            )
            timing = _motion_timing(transform_rows, at)
            declarations.append(
                f"{at * 100:.6f}%{{transform:{transform_value};animation-timing-function:{timing};}}"
            )
        css.append(f"@keyframes {name}{{{''.join(declarations)}}}")
        animation_names.append(name)
        animation_durations.append(f"{float(clip.duration):.6f}s")
        animation_timings.append("linear")
        animation_fills.append("both")
        animation_iterations.append("1")

    if opacity_rows:
        name = f"hf-motion-{identity}-opacity"
        times = sorted({row["at"] for row in opacity_rows})
        if len(times) == 1:
            times.append(1.0)
        declarations = []
        for at in times:
            value = _motion_value(opacity_rows, at, float(clip.opacity))
            timing = _motion_timing({"opacity": opacity_rows}, at)
            declarations.append(
                f"{at * 100:.6f}%{{opacity:{max(0.0, min(1.0, value)):.6f};"
                f"animation-timing-function:{timing};}}"
            )
        css.append(f"@keyframes {name}{{{''.join(declarations)}}}")
        animation_names.append(name)
        animation_durations.append(f"{float(clip.duration):.6f}s")
        animation_timings.append("linear")
        animation_fills.append("both")
        animation_iterations.append("1")

    inline = (
        f"animation-name:{','.join(animation_names)};"
        f"animation-duration:{','.join(animation_durations)};"
        f"animation-timing-function:{','.join(animation_timings)};"
        f"animation-fill-mode:{','.join(animation_fills)};"
        f"animation-iteration-count:{','.join(animation_iterations)};"
    )
    return "".join(css), inline


def _clip_markup(clip: Any, track_index: int, track: Any, asset_map: dict[str, dict[str, Any]],
                 copied_paths: dict[str, str], motion_style: str = "") -> str:
    native_clip_id = str(clip.clip_id)
    dom_clip_id = "clip-" + (re.sub(r"[^A-Za-z0-9_-]+", "-", native_clip_id).strip("-") or "item")
    common = (
        f'id="{html.escape(dom_clip_id, quote=True)}" '
        f'data-native-clip-id="{html.escape(native_clip_id, quote=True)}" '
        f'data-start="{clip.start:.6f}" data-duration="{clip.duration:.6f}" '
        f'data-track-index="{track_index}"'
    )
    style = f"z-index:{track_index};opacity:{clip.opacity:.4f};{motion_style}"
    if clip.kind == "text" or (clip.kind == "overlay" and "text" in clip.properties):
        text_value = str(clip.properties.get("text") or clip.label or "")
        text_style = style + "display:flex;align-items:center;justify-content:center;"
        font_size = clip.properties.get("font_size")
        if isinstance(font_size, (int, float)) and 8 <= float(font_size) <= 300:
            text_style += f"font-size:{float(font_size):.1f}px;"
        color = str(clip.properties.get("color") or "#ffffff")
        if re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
            text_style += f"color:{color};"
        return (
            f'<div class="clip" {common} style="{text_style}">'
            f'{html.escape(text_value)}</div>'
        )

    asset = asset_map.get(clip.asset_id)
    if asset is None:
        raise HyperFramesSyncError(
            f"Timeline clip {clip.clip_id} references missing asset {clip.asset_id}."
        )
    src = copied_paths.get(clip.asset_id)
    if not src:
        raise HyperFramesSyncError(f"No staged media path for asset {clip.asset_id}.")
    safe_src = html.escape(src, quote=True)
    common += f' data-media-start="{clip.source_in:.6f}"'
    common += f' data-playback-rate="{clip.playback_rate:.6f}"'
    common += f' data-volume="{clip.volume:.4f}"'
    if clip.kind == "image" or asset.get("media_type") == "image":
        return (
            f'<img class="clip" {common} src="{safe_src}" '
            f'alt="{html.escape(clip.label or asset.get("filename") or "Image", quote=True)}" '
            f'style="{style}object-fit:cover;" />'
        )
    if clip.kind == "audio" or asset.get("media_type") == "audio":
        muted = " muted" if track.muted or clip.volume == 0 else ""
        return f'<audio {common} src="{safe_src}"{muted}></audio>'
    if clip.kind == "video" or asset.get("media_type") == "video":
        has_audio = bool(asset.get("has_audio")) and not track.muted and clip.volume > 0
        audio_attribute = ' data-has-audio="true"' if has_audio else " muted"
        return (
            f'<video {common} src="{safe_src}" playsinline preload="auto"'
            f'{audio_attribute} style="{style}object-fit:cover;"></video>'
        )
    raise HyperFramesSyncError(
        f"Unsupported HyperFrames media kind {clip.kind!r} on clip {clip.clip_id}."
    )


def _composition_html(project: dict[str, Any], timeline: TimelineDocument,
                      asset_map: dict[str, dict[str, Any]], copied_paths: dict[str, str]) -> str:
    settings = project.get("settings", {})
    width = int(settings.get("width", 1920))
    height = int(settings.get("height", 1080))
    fps = float(settings.get("fps", timeline.fps))
    duration = max(timeline.duration, max((clip.end for clip in timeline.clips), default=0.0))
    track_indexes = {track.track_id: index for index, track in enumerate(
        sorted(timeline.tracks, key=lambda item: (item.order, item.track_id))
    )}
    tracks = {track.track_id: track for track in timeline.tracks}
    body = []
    motion_styles = []
    for clip in sorted(timeline.clips, key=lambda item: (item.start, track_indexes[item.track_id])):
        track = tracks[clip.track_id]
        if not track.visible:
            continue
        motion_css, motion_style = _clip_motion_css(clip)
        if motion_css:
            motion_styles.append(motion_css)
        body.append(_clip_markup(
            clip, track_indexes[clip.track_id], track, asset_map, copied_paths, motion_style
        ))
    title = html.escape(str(project.get("title") or "HyperFame Project"))
    composition_id = "hyperfame-" + str(project.get("project_id") or "project")[:12]
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{title}</title>
  <style>
    html, body {{ margin: 0; width: 100%; height: 100%; overflow: hidden; background: #000; }}
    #main {{ position: relative; width: 100%; height: 100%; overflow: hidden; background: #000; }}
    .clip {{ position: absolute; inset: 0; width: 100%; height: 100%; }}
    img.clip, video.clip {{ object-fit: cover; }}
    audio {{ display: none; }}
    {"".join(motion_styles)}
  </style>
</head>
<body>
  <div id="main" data-composition-id="{html.escape(composition_id, quote=True)}"
       data-start="0" data-duration="{duration:.6f}" data-width="{width}"
       data-height="{height}" data-fps="{fps:.6f}" data-no-timeline>
    {"".join(body)}
  </div>
</body>
</html>
"""


def sync_project(project_root: str | Path, project_document: dict[str, Any]) -> HyperFramesSyncResult:
    """Generate an editable HyperFrames HTML composition from the native timeline.

    Source media is copied into a private engine workspace; originals and the
    renderer-neutral native timeline are never rewritten by this conversion.
    """
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise HyperFramesSyncError(f"Native project folder does not exist: {root}")
    timeline = TimelineDocument.from_dict(project_document.get("timeline", {}))
    assets = project_document.get("assets", [])
    if not isinstance(assets, list):
        raise HyperFramesSyncError("Native project assets must be a list.")
    asset_map = {
        str(item.get("asset_id")): item
        for item in assets if isinstance(item, dict) and item.get("asset_id")
    }
    workspace = root / WORKSPACE_DIRECTORY
    try:
        workspace.resolve().relative_to(root)
    except (OSError, ValueError) as exc:
        raise HyperFramesSyncError("HyperFrames workspace must remain inside the active project folder.") from exc
    assets_dir = workspace / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    try:
        assets_dir.resolve().relative_to(workspace.resolve())
    except (OSError, ValueError) as exc:
        raise HyperFramesSyncError("HyperFrames asset workspace must remain inside its project workspace.") from exc

    referenced_ids = {
        clip.asset_id for clip in timeline.clips
        if clip.kind != "text" and not (clip.kind == "overlay" and "text" in clip.properties)
    }
    copied_paths: dict[str, str] = {}
    copied_count = 0
    manifest_assets = []
    for asset_id in sorted(referenced_ids):
        asset = asset_map.get(asset_id)
        if asset is None:
            raise HyperFramesSyncError(f"Timeline references unknown media asset: {asset_id}")
        relative_path, copied = _copy_asset(asset, root, assets_dir)
        copied_paths[asset_id] = relative_path
        copied_count += int(copied)
        source = _asset_source(asset, root)
        manifest_assets.append({
            "asset_id": asset_id,
            "source": str(source),
            "render_path": relative_path,
            "size_bytes": source.stat().st_size,
            "modified_ns": source.stat().st_mtime_ns,
        })

    composition = _composition_html(project_document, timeline, asset_map, copied_paths)
    composition_file = workspace / "index.html"
    manifest_file = workspace / "hyperfame-sync.json"
    _atomic_text(composition_file, composition)
    manifest = {
        "schema_version": SYNC_SCHEMA_VERSION,
        "project_id": project_document.get("project_id"),
        "upstream": "https://github.com/heygen-com/hyperframes",
        "upstream_revision": PINNED_UPSTREAM_REVISION,
        "synced_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "native_timeline_version": timeline.version,
        "native_project_sha256": _project_fingerprint(project_document),
        "timeline_fps": timeline.fps,
        "timeline_duration": timeline.duration,
        "composition": "index.html",
        "assets": manifest_assets,
    }
    _atomic_text(manifest_file, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

    metadata = project_document.setdefault("metadata", {})
    if not isinstance(metadata, dict):
        metadata = {}
        project_document["metadata"] = metadata
    metadata["hyperframes"] = {
        "workspace": WORKSPACE_DIRECTORY.as_posix(),
        "composition": (WORKSPACE_DIRECTORY / "index.html").as_posix(),
        "manifest": (WORKSPACE_DIRECTORY / "hyperfame-sync.json").as_posix(),
        "upstream_revision": PINNED_UPSTREAM_REVISION,
        "synced_at": manifest["synced_at"],
    }
    save_project(root, project_document)
    return HyperFramesSyncResult(
        workspace=workspace,
        composition_file=composition_file,
        manifest_file=manifest_file,
        copied_assets=copied_count,
        clip_count=len(timeline.clips),
    )
