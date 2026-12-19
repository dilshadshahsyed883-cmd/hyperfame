"""Native FFmpeg renderer for HyperFame's project/timeline document.

The project timeline is the sole composition source. This renderer does not
depend on Scene Builder, HyperFrames, or the legacy random-media pipeline.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from hyperfame.core.keyframes import normalize_keyframes
from hyperfame.core.project import load_project
from hyperfame.core.cache import temporary_project_dir
from hyperfame.core.timeline import TimelineDocument
from .text_overlay import render_text_overlay


def _hidden_process_kwargs() -> dict[str, int]:
    """Prevent Windows console windows for background FFmpeg/FFprobe processes."""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    suffix = ".exe" if __import__("os").name == "nt" else ""
    roots = [
        Path(__import__("os").environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        / "NFLClipExtractor" / "tools" / "ffmpeg",
        Path(__file__).resolve().parents[1] / "tools" / "ffmpeg",
    ]
    for root in roots:
        candidate = root / (name + suffix)
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError(f"{name} was not found. Install FFmpeg and add it to PATH.")


def _filter_complex_file_option(ffmpeg: str) -> str:
    """Choose the filtergraph-from-file syntax supported by this FFmpeg build.

    FFmpeg 8+ uses -/filter_complex. Older releases use the deprecated
    -filter_complex_script spelling.
    """
    try:
        version = subprocess.run(
            [ffmpeg, "-hide_banner", "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
            **_hidden_process_kwargs(),
        )
        match = re.search(
            r"ffmpeg version\s+(?:n)?(\d+)\.",
            (version.stdout or "") + "\n" + (version.stderr or ""),
            re.IGNORECASE,
        )
        if match and int(match.group(1)) >= 8:
            return "-/filter_complex"
    except (OSError, subprocess.SubprocessError):
        pass
    return "-filter_complex_script"


def _asset_path(root: Path, asset: dict[str, Any]) -> Path:
    for key in ("path", "relative_path", "original_path"):
        raw = str(asset.get(key) or "").strip()
        if not raw:
            continue
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            candidate = candidate.resolve(strict=True)
        except OSError:
            continue
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        f"Media asset is missing: {asset.get('filename') or asset.get('asset_id')}"
    )


def _cuda_only_adjustments(timeline: TimelineDocument) -> list[str]:
    """Never silently drop native GPU effects in the legacy FFmpeg renderer."""
    unsupported = []
    for clip in timeline.clips:
        native = clip.properties.get("concat_native_clip", {})
        if isinstance(native, dict):
            fields = [k for k in ("videoEffects", "transitionIn", "canvasViewportV1", "background") if native.get(k)]
            if fields:
                unsupported.append(f"{clip.label or clip.clip_id}: {', '.join(fields)} requires the GPU Worker")
    return unsupported


def check_native_render_capability(project_folder: str | Path) -> tuple[bool, list[str]]:
    """Check the exact inputs used by the native HyperFame timeline renderer.

    Native projects render from their saved timeline and project-owned assets.
    They do not require the legacy narration/transcript/random-media pipeline.
    """
    project = Path(project_folder).expanduser()
    if not project.is_dir():
        return False, ["active HyperFame project folder"]

    try:
        root, document = load_project(project)
        timeline = TimelineDocument.from_dict(document.get("timeline", {}))
    except (OSError, TypeError, ValueError) as exc:
        return False, [f"valid HyperFame project and timeline ({exc})"]

    missing: list[str] = _cuda_only_adjustments(timeline)
    if not timeline.clips:
        missing.append("timeline clips")
    duration = max(
        timeline.duration,
        max((clip.end for clip in timeline.clips), default=0.0),
    )
    if duration <= 0:
        missing.append("renderable timeline duration")

    assets = {
        str(row.get("asset_id")): row
        for row in document.get("assets", [])
        if isinstance(row, dict) and row.get("asset_id")
    }
    for clip in timeline.clips:
        properties = clip.properties if isinstance(clip.properties, dict) else {}
        is_text = clip.kind in {"text", "overlay", "layer"} and bool(
            properties.get("text") or properties.get("content")
        )
        if is_text:
            continue
        asset = assets.get(clip.asset_id)
        label = clip.label or clip.clip_id
        if asset is None:
            missing.append(f"{label}: missing timeline media asset")
            continue
        try:
            _asset_path(root, asset)
        except (OSError, ValueError) as exc:
            missing.append(f"{label}: {exc}")

    for tool_name in ("ffmpeg", "ffprobe"):
        try:
            _tool(tool_name)
        except RuntimeError as exc:
            missing.append(str(exc))

    return not missing, missing


def _font_file_for_style(
    root: Path, assets: dict[str, dict[str, Any]], family: str,
    weight: float, italic: bool,
) -> Path | None:
    """Resolve the closest project-owned font face for native FFmpeg output."""
    if not family:
        return None
    candidates = []
    for asset in assets.values():
        if not isinstance(asset, dict) or str(asset.get("media_type") or "").lower() != "font":
            continue
        metadata = asset.get("creative_asset", {})
        if not isinstance(metadata, dict) or str(metadata.get("family") or "").casefold() != family.casefold():
            continue
        try:
            path = _asset_path(root, asset)
        except (OSError, FileNotFoundError, ValueError):
            continue
        face_weight = _number(metadata.get("weight"), 400.0)
        face_italic = bool(metadata.get("italic", False))
        score = abs(face_weight - weight) + (1000.0 if face_italic != italic else 0.0)
        candidates.append((score, path))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def _number(value: Any, fallback: float = 0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else fallback
    except (TypeError, ValueError):
        return fallback


def _frames(
    properties: dict[str, Any], duration: float = 0.0, clip_start: float = 0.0
) -> list[dict[str, Any]]:
    """Normalize keyframes using the same local-time rules as native preview."""
    raw = properties.get("keys")
    if raw is None:
        raw = properties.get("keyframes")
    if raw is None:
        native = properties.get("concat_native_clip", {})
        raw = native.get("keys") if isinstance(native, dict) else None
    if isinstance(raw, dict):
        flattened = []
        for prop, rows in raw.items():
            if isinstance(rows, list):
                flattened.extend(
                    {**row, "property": row.get("property", prop)}
                    for row in rows if isinstance(row, dict)
                )
        raw = flattened
    if not isinstance(raw, list):
        return []

    aliases = {
        "x": ("position_x",), "offsetX": ("position_x",), "positionX": ("position_x",),
        "position_x": ("position_x",),
        "y": ("position_y",), "offsetY": ("position_y",), "positionY": ("position_y",),
        "position_y": ("position_y",),
        "scale": ("scale_x", "scale_y"), "zoom": ("scale_x", "scale_y"),
        "scaleX": ("scale_x",), "scaleY": ("scale_y",),
        "scale_x": ("scale_x",), "scale_y": ("scale_y",),
        "rotation": ("rotation",), "opacity": ("opacity",), "volume": ("volume",),
    }
    ease_map = {
        (0.0, 0.0, 1.0, 1.0): "linear",
        (0.42, 0.0, 1.0, 1.0): "ease-in",
        (0.0, 0.0, 0.58, 1.0): "ease-out",
        (0.42, 0.0, 0.58, 1.0): "ease-in-out",
    }
    normalized = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        prop = str(row.get("property") or "")
        targets = aliases.get(prop, (prop,))
        try:
            if "time" in row:
                at = _number(row["time"]) - max(0.0, clip_start)
                at = max(0.0, at)
            elif "at" in row:
                at = _number(row["at"]) * max(0.0, duration)
            else:
                continue
            value = float(row.get("value"))
            if not math.isfinite(at) or not math.isfinite(value):
                continue
        except (TypeError, ValueError):
            continue
        interpolation = row.get("interpolation")
        if interpolation not in {"linear", "hold", "ease-in", "ease-out", "ease-in-out"}:
            try:
                ease = tuple(round(float(part), 6) for part in row.get("ease", []))
            except (TypeError, ValueError):
                ease = ()
            interpolation = ease_map.get(ease, "linear")
        for target in targets:
            normalized.append({
                "time": at, "property": target, "value": value,
                "interpolation": interpolation,
            })
    deduplicated = {}
    for frame in normalized:
        key = (frame["property"], round(float(frame["time"]), 6))
        deduplicated[key] = frame
    try:
        return normalize_keyframes(list(deduplicated.values()))
    except ValueError:
        return []

def _ff_expr(value: str) -> str:
    """Escape FFmpeg expression commas once for filtergraph option parsing."""
    # Commas separate filters unless escaped; keep this idempotent because
    # keyframe expressions may already contain escaped commas.
    return re.sub(r"(?<!\\),", r"\,", value)


def _key_expression(
    frames: list[dict[str, Any]], prop: str, local_time: str, default: float
) -> str:
    rows = [row for row in frames if row["property"] == prop]
    if not rows:
        return f"{default:.8f}"
    result = f"{float(rows[-1]['value']):.8f}"
    for left, right in reversed(list(zip(rows, rows[1:]))):
        a = float(left["value"])
        b = float(right["value"])
        span = float(right["time"]) - float(left["time"])
        if span <= 0:
            segment = f"{b:.8f}"
        else:
            progress = f"(({local_time}-{float(left['time']):.8f})/{span:.8f})"
            easing = left.get("interpolation", "linear")
            if easing == "hold":
                segment = f"{a:.8f}"
            else:
                if easing == "ease-in":
                    progress = f"({progress})*({progress})"
                elif easing == "ease-out":
                    progress = f"1-(1-({progress}))*(1-({progress}))"
                elif easing == "ease-in-out":
                    progress = f"({progress})*({progress})*(3-2*({progress}))"
                segment = f"({a:.8f}+({b-a:.8f})*({progress}))"
        result = f"if(lt({local_time},{float(right['time']):.8f}),{segment},{result})"
    return f"if(lt({local_time},{float(rows[0]['time']):.8f}),{float(rows[0]['value']):.8f},{result})"


def _is_constant_expression(expression: str) -> bool:
    try:
        return math.isfinite(float(expression))
    except (ValueError, TypeError):
        return False


def _transform_filters(scale_w: str, scale_h: str, rotation: str, *, animated_scale: bool) -> str:
    evaluation = "frame" if animated_scale else "init"
    chain = f"scale=w='{scale_w}':h='{scale_h}':eval={evaluation},"
    # Identity rotation adds a per-frame full-canvas filter with no visual benefit.
    if not (_is_constant_expression(rotation) and float(rotation) == 0.0):
        chain += f"rotate=angle='{rotation}*PI/180':ow=rotw(iw):oh=roth(ih):c=none,"
    return chain + "format=rgba"


def _probe_has_audio(ffprobe: str, path: Path) -> bool:
    result = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        **_hidden_process_kwargs(),
    )
    return result.returncode == 0 and bool(result.stdout.strip())


def _safe_color(value: Any, default: str = "white") -> str:
    color = str(value or default).strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        return color
    if re.fullmatch(r"[A-Za-z]{1,24}", color):
        return color
    return default


def _filter_path(path: Path) -> str:
    # FFmpeg filter syntax uses ':' and '\' as separators even inside paths.
    return str(path.resolve()).replace("\\", r"\\").replace(":", r"\:").replace("'", r"\'")


def _write_text_file(work: Path, clip_id: str, text: str) -> Path:
    path = work / f"text_{re.sub(r'[^a-zA-Z0-9_-]', '_', clip_id)}.txt"
    path.write_text(text, encoding="utf-8")
    return path


def render_native_project(
    project_folder: str | Path,
    *,
    output_file: str | Path | None = None,
    progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_event=None,
    preset: str = "veryfast",
    crf: int = 18,
) -> dict[str, Any]:
    """Render the active HyperFame timeline to MP4 with native keyframe evaluation."""
    root, document = load_project(project_folder)
    timeline = TimelineDocument.from_dict(document.get("timeline", {}))
    unsupported = _cuda_only_adjustments(timeline)
    if unsupported:
        raise ValueError("Use GPU Worker for native adjustments: " + "; ".join(unsupported))
    if not timeline.clips:
        raise ValueError("The native timeline is empty. Add media or text clips before rendering.")

    settings = document.get("settings", {})
    width = max(2, min(8192, int(settings.get("width", 1920))))
    height = max(2, min(8192, int(settings.get("height", 1080))))
    width -= width % 2
    height -= height % 2
    fps = max(1.0, min(240.0, _number(timeline.fps, _number(settings.get("fps"), 30.0))))
    duration = max(timeline.duration, max((clip.end for clip in timeline.clips), default=0.0))
    if duration <= 0:
        raise ValueError("The native timeline has no renderable duration.")

    ffmpeg, ffprobe = _tool("ffmpeg"), _tool("ffprobe")
    export_dir = root / "Exports"
    with temporary_project_dir(root, "render-native") as scratch:
        work = Path(scratch)
        output = Path(output_file).expanduser().resolve() if output_file else (
            export_dir / f"{re.sub(r'[^a-zA-Z0-9_-]+', '-', root.name).strip('-') or 'hyperfame'}-native.mp4"
        )
        output.parent.mkdir(parents=True, exist_ok=True)

        assets = {
            str(row.get("asset_id")): row
            for row in document.get("assets", [])
            if isinstance(row, dict) and row.get("asset_id")
        }
        tracks = {track.track_id: track for track in timeline.tracks}
        clips = sorted(
            timeline.clips,
            key=lambda item: (
                tracks.get(item.track_id).order if item.track_id in tracks else 0,
                item.start, item.clip_id,
            ),
        )
        resolved: dict[str, Path] = {}
        for clip in clips:
            if clip.kind in {"text", "overlay", "layer"} and (
                clip.properties.get("text") or clip.properties.get("content")
            ):
                continue
            asset = assets.get(clip.asset_id)
            if asset is None:
                raise ValueError(f"Clip {clip.label or clip.clip_id} references missing asset {clip.asset_id}.")
            resolved[clip.clip_id] = _asset_path(root, asset)

        # Text is rasterized to a transparent full-canvas layer with Qt. This gives
        # native FFmpeg the same wrapped lines, rounded backing, font face and
        # alignment as the editor without relying on optional FFmpeg drawtext features.
        text_overlays: dict[str, Path] = {}
        for clip in clips:
            props = clip.properties if isinstance(clip.properties, dict) else {}
            if clip.kind not in {"text", "overlay", "layer"} or not (
                props.get("text") or props.get("content")
            ):
                continue
            native_text = props.get("text")
            style = dict(props.get("textStyle", {})) if isinstance(props.get("textStyle"), dict) else {}
            if isinstance(props.get("style"), dict):
                style.update(props["style"])
            if isinstance(native_text, dict):
                style.update(native_text)
            style.setdefault("fontFamily", style.get("font", "Sans"))
            if "fontSizePx" not in style:
                raw_size = _number(style.get("size", style.get("fontSize", 48.0)), 48.0)
                if 0 < raw_size <= 1:
                    style["fontSizePx"] = raw_size * height
                elif raw_size > 1:
                    style["fontSizePx"] = raw_size
            if "fontSizePx" not in style and "size" not in style and "fontSize" not in style:
                style["fontSizePx"] = 48
            text_value = (
                native_text.get("content", "") if isinstance(native_text, dict)
                else native_text
            ) or props.get("content") or clip.label
            family = str(style.get("fontFamily") or style.get("font") or "Sans")
            font_file = str(style.get("fontFile") or style.get("fontfile") or "")
            resolved_font = Path(font_file) if font_file else _font_file_for_style(
                root, assets, family,
                max(100.0, min(900.0, _number(style.get("fontWeight"), 600.0))),
                bool(style.get("italic", False)),
            )
            overlay_path = work / (
                f"text_overlay_{re.sub(r'[^a-zA-Z0-9_-]', '_', clip.clip_id)}.png"
            )
            text_overlays[clip.clip_id] = render_text_overlay(
                overlay_path, str(text_value), style, width, height,
                font_file=resolved_font,
            )

        background = _safe_color(
            settings.get("background_color") or settings.get("background"), "black"
        )
        inputs: list[str] = [
            "-f", "lavfi", "-t", f"{duration:.6f}",
            "-i", f"color=c={background}:s={width}x{height}:r={fps:g}:d={duration:.6f}",
        ]
        input_index: dict[str, int] = {}
        audio_sources: list[tuple[int, Any, bool]] = []
        audio_probe_cache: dict[Path, bool] = {}
        next_input = 1
        for clip in clips:
            if clip.clip_id not in resolved:
                continue
            path = resolved[clip.clip_id]
            asset = assets.get(clip.asset_id, {})
            media_type = str(asset.get("media_type") or clip.kind)
            if media_type == "image" or clip.kind == "image":
                # Decode each still image only once; the filter loop supplies timeline frames.
                inputs += ["-framerate", f"{fps:g}", "-i", str(path)]
            else:
                # The default VP9 decoder ignores WebM's separately stored alpha.
                if clip.properties.get("hyperframes_segment") and path.suffix.lower() == ".webm":
                    inputs += ["-c:v", "libvpx-vp9"]
                inputs += ["-i", str(path)]
            input_index[clip.clip_id] = next_input
            if media_type == "video" and path not in audio_probe_cache:
                audio_probe_cache[path] = _probe_has_audio(ffprobe, path)
            has_audio = media_type == "audio" or (
                media_type == "video" and audio_probe_cache[path]
            )
            track = tracks.get(clip.track_id)
            if has_audio and not (track and track.muted):
                audio_sources.append((next_input, clip, media_type == "video"))
            next_input += 1

        text_input_index: dict[str, int] = {}
        for clip in clips:
            overlay_path = text_overlays.get(clip.clip_id)
            if overlay_path is None:
                continue
            inputs += [
                "-framerate", f"{fps:g}", "-i", str(overlay_path),
            ]
            text_input_index[clip.clip_id] = next_input
            next_input += 1

        graph: list[str] = [f"[0:v]format=rgba[base0]"]
        base_label = "base0"
        unsupported: list[str] = []
        visual_clips = [
            clip for clip in clips
            if (
                bool(clip.properties.get("text") or clip.properties.get("content"))
                or (
                    clip.kind in {"video", "image", "overlay", "layer"}
                    and clip.clip_id in input_index
                    and str(assets.get(clip.asset_id, {}).get("media_type") or "") in {"video", "image"}
                )
            )
            and not (tracks.get(clip.track_id) and not tracks[clip.track_id].visible)
        ]
        for index, clip in enumerate(visual_clips, 1):
            props = clip.properties if isinstance(clip.properties, dict) else {}
            track = tracks.get(clip.track_id)
            start, end = float(clip.start), float(clip.end)
            frames = _frames(props, float(clip.duration), start)
            local = f"(t-{start:.8f})"
            transform = props.get("transform", {})
            if not isinstance(transform, dict):
                transform = {}
            sx = _ff_expr(_key_expression(frames, "scale_x", local, _number(props.get("scaleX", props.get("scale", 1.0)), 1.0)))
            sy = _ff_expr(_key_expression(frames, "scale_y", local, _number(props.get("scaleY", props.get("scale", 1.0)), 1.0)))
            px = _ff_expr(_key_expression(frames, "position_x", local, _number(props.get("offsetX", transform.get("x", 0.0)))))
            py = _ff_expr(_key_expression(frames, "position_y", local, _number(props.get("offsetY", transform.get("y", 0.0)))))
            rotation = _ff_expr(_key_expression(frames, "rotation", local, _number(props.get("rotation", transform.get("rotation", 0.0)))))
            animated_scale = not (_is_constant_expression(sx) and _is_constant_expression(sy))
            opacity = _key_expression(frames, "opacity", local, float(clip.opacity))
            alpha_opacity = _key_expression(
                frames, "opacity", f"(T-{start:.8f})", float(clip.opacity)
            )
            transition = str(props.get("transition") or "").lower()
            transition_duration = min(max(0.0, _number(props.get("transition_duration", 0.35))), clip.duration / 2)
            if transition in {"cross-fade", "fade-black"} and transition_duration > 0:
                fade = (
                    f"if(lt(t,{start+transition_duration:.8f}),"
                    f"max(0,min(1,(t-{start:.8f})/{transition_duration:.8f})),"
                    f"if(gt(t,{end-transition_duration:.8f}),"
                    f"max(0,min(1,({end:.8f}-t)/{transition_duration:.8f})),1))"
                )
                opacity = f"({opacity})*({fade})"
                alpha_opacity = f"({alpha_opacity})*(if(lt(T,{start+transition_duration:.8f}),max(0,min(1,(T-{start:.8f})/{transition_duration:.8f})),if(gt(T,{end-transition_duration:.8f}),max(0,min(1,({end:.8f}-T)/{transition_duration:.8f})),1)))"
            elif transition in {"push", "wipe"}:
                unsupported.append(f"{clip.label or clip.clip_id}: {transition} rendered as a cut")

            if clip.clip_id in text_input_index:
                input_no = text_input_index[clip.clip_id]
                text_props = clip.properties if isinstance(clip.properties, dict) else {}
                text_native = text_props.get("text")
                text_style = dict(text_props.get("textStyle", {})) if isinstance(text_props.get("textStyle"), dict) else {}
                if isinstance(text_props.get("style"), dict):
                    text_style.update(text_props["style"])
                if isinstance(text_native, dict):
                    text_style.update(text_native)
                text_style_opacity = max(0.0, min(1.0, _number(text_style.get("opacity"), 1.0)))
                text_scale_x = _ff_expr(f"{width}*min(8,max(0.05,{sx}))")
                text_scale_y = _ff_expr(f"{height}*min(8,max(0.05,{sy}))")
                text_alpha = _ff_expr(
                    f"alpha(X,Y)*max(0,min(1,{alpha_opacity}))*{text_style_opacity:.6f}"
                )
                text_chain = (
                    f"[{input_no}:v]loop=loop=-1:size=1:start=0,trim=duration={clip.duration:.8f},"
                    f"setpts=PTS-STARTPTS+{start:.8f}/TB,"
                    + _transform_filters(text_scale_x, text_scale_y, rotation, animated_scale=animated_scale)
                )
                if text_style_opacity < 0.999999:
                    text_chain += f",colorchannelmixer=aa={text_style_opacity:.6f}"
                text_chain += f"[vclip{index}]"
                graph.append(text_chain)
                x_expr = f"({width}-overlay_w)/2+({px})*overlay_w"
                y_expr = f"({height}-overlay_h)/2+({py})*overlay_h"
                enable_expr = _ff_expr(f"between(t,{start:.8f},{end:.8f})")
                graph.append(
                    f"[{base_label}][vclip{index}]overlay="
                    f"x='{x_expr}':y='{y_expr}':"
                    f"eof_action=pass:shortest=0:"
                    f"enable='{enable_expr}'[base{index}]"
                )
                base_label = f"base{index}"
                continue

            input_no = input_index[clip.clip_id]
            asset_type = str(assets.get(clip.asset_id, {}).get("media_type") or clip.kind)
            is_still = asset_type == "image" or clip.kind == "image"
            source_in = 0.0 if is_still else max(0.0, float(clip.source_in))
            effective_rate = 1.0 if is_still else max(0.1, min(8.0, float(clip.playback_rate)))
            source_duration = float(clip.duration) if is_still else float(clip.duration) * effective_rate
            alpha_expr = _ff_expr(f"alpha(X,Y)*max(0,min(1,{alpha_opacity}))")
            still_loop = "loop=loop=-1:size=1:start=0," if is_still else ""
            chain = (
                f"[{input_no}:v]{still_loop}trim=start={source_in:.8f}:duration={source_duration:.8f},"
                f"setpts=(PTS-STARTPTS)/{effective_rate:.8f}+{start:.8f}/TB,"
            )
            fit = str(props.get("fit_mode") or props.get("fitMode") or "cover").lower()
            ratio = f"({width}/{height})"
            if fit == "stretch":
                base_w, base_h = str(width), str(height)
            elif fit == "contain":
                base_w = f"if(gte(iw/ih,{ratio}),{width},{height}*iw/ih)"
                base_h = f"if(gte(iw/ih,{ratio}),{width}*ih/iw,{height})"
            else:
                base_w = f"if(gte(iw/ih,{ratio}),{height}*iw/ih,{width})"
                base_h = f"if(gte(iw/ih,{ratio}),{height},{width}*ih/iw)"
            scale_w_expr = _ff_expr(f"{base_w}*min(8,max(0.05,{sx}))")
            scale_h_expr = _ff_expr(f"{base_h}*min(8,max(0.05,{sy}))")
            chain += _transform_filters(scale_w_expr, scale_h_expr, rotation, animated_scale=animated_scale)
            # Skip per-pixel geq when opacity is constant; retain it for keyframes/fades.
            try:
                static_opacity = float(alpha_opacity)
            except (TypeError, ValueError):
                static_opacity = None
            if static_opacity is not None:
                static_opacity = max(0.0, min(1.0, static_opacity))
                if static_opacity < 0.999999:
                    chain += f",colorchannelmixer=aa={static_opacity:.6f}"
            else:
                chain += (
                    f",geq=r='{_ff_expr('r(X,Y)')}':g='{_ff_expr('g(X,Y)')}':"
                    f"b='{_ff_expr('b(X,Y)')}':a='{alpha_expr}'"
                )
            blur = max(0.0, min(50.0, _number(props.get("blur", 0))))
            if blur:
                chain += f",gblur=sigma={blur:.4f}"
            filter_value = str(props.get("filter") or "").strip()
            if filter_value and re.fullmatch(r"[a-zA-Z0-9_=.,%() +-]{1,240}", filter_value):
                chain += f",{filter_value}"
            chain += f"[vclip{index}]"
            graph.append(chain)
            x_expr = f"({width}-overlay_w)/2+({px})*overlay_w"
            y_expr = f"({height}-overlay_h)/2+({py})*overlay_h"
            enable_expr = _ff_expr(f"between(t,{start:.8f},{end:.8f})")
            graph.append(
                f"[{base_label}][vclip{index}]overlay="
                f"x='{x_expr}':y='{y_expr}':"
                f"eof_action=pass:shortest=0:"
                f"enable='{enable_expr}'[base{index}]"
            )
            base_label = f"base{index}"

        graph.append(f"[{base_label}]format=yuv420p[vout]")

        audio_labels: list[str] = []
        for audio_index, (input_no, clip, is_video) in enumerate(audio_sources, 1):
            props = clip.properties if isinstance(clip.properties, dict) else {}
            frames = _frames(props, float(clip.duration), float(clip.start))
            local = "t"
            volume = _ff_expr(_key_expression(frames, "volume", local, float(clip.volume)))
            effective_rate = max(0.1, min(8.0, float(clip.playback_rate)))
            source_duration = float(clip.duration) * effective_rate
            volume_expr = _ff_expr(f"max(0,min(1,{volume}))")
            graph.append(
                f"[{input_no}:a]atrim=start={float(clip.source_in):.8f}:duration={source_duration:.8f},"
                f"asetpts=(PTS-STARTPTS)/{effective_rate:.8f},"
                f"volume='{volume_expr}':eval=frame,"
                f"adelay={round(float(clip.start)*1000)}:all=1[a{audio_index}]"
            )
            audio_labels.append(f"[a{audio_index}]")
        if audio_labels:
            joined = "".join(audio_labels)
            graph.append(
                f"{joined}amix=inputs={len(audio_labels)}:duration=longest:dropout_transition=0:normalize=0,"
                f"atrim=duration={duration:.8f},asetpts=PTS-STARTPTS[aout]"
            )

        graph_file = work / "native_filter_complex.txt"
        graph_file.write_text(";\n".join(graph), encoding="utf-8")
        command = [
            ffmpeg, "-y", *inputs,
            _filter_complex_file_option(ffmpeg), str(graph_file),
            "-map", "[vout]",
        ]
        if audio_labels:
            command += ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
        else:
            command += ["-an"]
        command += [
            "-t", f"{duration:.8f}", "-r", f"{fps:g}",
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", str(output),
        ]

        if progress:
            progress({"stage": "Native FFmpeg · Preparing timeline", "done": 0, "total": 1})
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as error_log:
            process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=error_log,
                text=True, encoding="utf-8", errors="replace",
                **_hidden_process_kwargs(),
            )
            try:
                assert process.stdout is not None
                started_at = time.monotonic()
                progress_block: dict[str, str] = {}
                for line in process.stdout:
                    if cancel_event is not None and cancel_event.is_set():
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                        raise InterruptedError("Native FFmpeg render cancelled.")
                    key, _, value = line.strip().partition("=")
                    if not key:
                        continue
                    progress_block[key] = value.strip()
                    # Consume a complete FFmpeg progress block so all metrics are
                    # from the same sample, not one update out of sync.
                    if key != "progress":
                        continue
                    elapsed = max(0.0, time.monotonic() - started_at)
                    time_value = progress_block.get("out_time_us") or progress_block.get("out_time_ms")
                    done = min(duration, max(0.0, _number(time_value, 0.0) / 1_000_000))
                    try:
                        frame = max(0, int(progress_block.get("frame", "0")))
                    except (TypeError, ValueError):
                        frame = 0
                    reported_fps = _number(progress_block.get("fps"), 0.0)
                    fps_value = reported_fps if reported_fps > 0 else (
                        frame / elapsed if frame > 0 and elapsed > 0 else None
                    )
                    speed_text = progress_block.get("speed", "")
                    average_speed = done / elapsed if elapsed > 0 and done > 0 else 0.0
                    # Early speed samples are dominated by filtergraph startup.
                    # Wait for meaningful media output before presenting an ETA.
                    eta_threshold = max(2.0, duration * 0.02)
                    remaining = (
                        max(0.0, duration - done) / average_speed
                        if elapsed >= 15.0 and done >= eta_threshold and average_speed > 0
                        else None
                    )
                    if progress:
                        progress({
                            "stage": ("Native FFmpeg · Finalizing MP4" if value.strip() == "end"
                                      else "Native FFmpeg · Encoding"),
                            "done": done,
                            "total": duration,
                            "fps": fps_value,
                            "speed": speed_text,
                            "frame": frame,
                            "elapsed_seconds": elapsed,
                            "remaining_seconds": remaining,
                        })
                    progress_block.clear()
                return_code = process.wait()
            except Exception:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                raise
            encoding_seconds = max(0.0, time.monotonic() - started_at)
            error_log.seek(0)
            stderr_text = error_log.read()
        if return_code != 0:
            raise RuntimeError(
                f"Native FFmpeg render failed ({return_code}):\n{stderr_text[-8000:]}"
            )
        if not output.is_file() or output.stat().st_size <= 0:
            raise RuntimeError("FFmpeg reported success but did not create a valid output file.")

        if progress:
            progress({"stage": "Native FFmpeg · Verifying output", "done": duration,
                      "total": duration, "remaining_seconds": None})

        probe = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration,size",
             "-of", "json", str(output)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            **_hidden_process_kwargs(),
        )
        if probe.returncode != 0:
            raise RuntimeError(f"FFprobe could not verify the rendered MP4: {probe.stderr[-4000:]}")
        metadata = json.loads(probe.stdout or "{}").get("format", {})
        result = {
            "output_file": str(output),
            "duration_seconds": _number(metadata.get("duration"), duration),
            "size_bytes": int(_number(metadata.get("size"), output.stat().st_size)),
            "resolution": f"{width}x{height}",
            "fps": fps,
            "scene_count": len(visual_clips),
            "audio_tracks": len(audio_sources),
            "renderer": "native-ffmpeg",
            "encoder": "libx264",
            "encoder_preset": preset,
            "encoding_seconds": encoding_seconds,
            "keyframes": "native-interpolation",
            "warnings": unsupported,
        }
        manifest = output.parent / "render_manifest.json"
        manifest.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if progress:
            # Output frame rate is not measured encoder throughput; preserve the last live FPS.
            progress({"stage": "Native FFmpeg · Complete", "done": duration, "total": duration,
                      "output_fps": fps, **{key: value for key, value in result.items() if key != "fps"}})
        return result
