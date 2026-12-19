"""Loopback-only, project-scoped HTTP preview server for native compositions and rendered output.

Official HyperFrames previews are served by the official HyperFrames CLI, never by
this native preview server. Native media is served by opaque asset IDs, not paths.
"""

from __future__ import annotations

import hashlib
import json
import math
import mimetypes
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from hyperfame.core.cache import project_cache_dir, app_cache_dir
from hyperfame.core.settings import application_data_dir  # compatibility for older integrations
from hyperfame.core.keyframes import normalize_keyframes
from hyperfame.core.timeline import TimelineDocument


def _asset_file(root: Path, asset: dict[str, Any]) -> Path | None:
    """Resolve the first existing asset location, preferring the canonical path.

    Older MCP imports could store a project-relative display path while keeping
    the actual source in an absolute ``path``/``original_path`` field. Try each
    recorded location so those projects remain previewable after the importer
    switches to portable project-local copies.
    """
    root = root.resolve()
    seen: set[str] = set()
    for key in ("path", "relative_path", "original_path"):
        raw = str(asset.get(key) or "").strip()
        if not raw:
            continue
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        identity = str(resolved).casefold()
        if identity in seen:
            continue
        seen.add(identity)
        if resolved.is_file():
            return resolved
    return None


# Conversion is deliberately lazy: ordinary assets and supported HyperFrames
# videos keep their original playback path. HTTP workers do the encoding, not Qt.
_PROXY_LOCK = threading.Lock()


def _browser_video_proxy(source: Path, cache_root: Path) -> Path:
    """Create an atomic, reusable VP9/Opus preview without modifying the source."""
    source = source.resolve(strict=True)
    info = source.stat()
    key = hashlib.sha256(
        f"hf-webm-v2:{source}:{info.st_size}:{info.st_mtime_ns}".encode("utf-8")
    ).hexdigest()
    output = cache_root / f"hf-proxy-{key}.webm"
    with _PROXY_LOCK:
        try:
            existing = output.lstat()
        except FileNotFoundError:
            pass
        else:
            if stat.S_ISREG(existing.st_mode) and not getattr(existing, "st_file_attributes", 0) & 0x400 and existing.st_size:
                return output
            raise ValueError("Invalid preview proxy cache file.")
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("FFmpeg is required to prepare the HyperFrames preview.")
        # A temporary file in the same cache directory guarantees an atomic publish.
        with tempfile.TemporaryDirectory(prefix="hf-proxy-", dir=cache_root) as folder:
            temporary = Path(folder) / "preview.webm"
            command = [
                ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                # FFmpeg's native VP9 decoder discards the WebM alpha plane.
                *(["-c:v", "libvpx-vp9"] if source.suffix.lower() == ".webm" else []),
                "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?",
                "-vf", "scale=w='min(1280,iw)':h='min(1280,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
                "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0",
                "-crf", "30", "-deadline", "realtime", "-cpu-used", "6",
                "-threads", "2", "-row-mt", "1", "-c:a", "libopus",
                str(temporary),
            ]
            subprocess.run(command, capture_output=True, check=True, timeout=1800,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if not temporary.is_file() or not temporary.stat().st_size:
                raise RuntimeError("HyperFrames preview conversion produced no output.")
            current = source.stat()
            if (info.st_size, info.st_mtime_ns) != (current.st_size, current.st_mtime_ns):
                raise RuntimeError("HyperFrames video changed during preview conversion.")
            temporary.replace(output)
        return output


def _preview_keyframes(
    properties: dict[str, Any], duration: float, clip_start: float = 0.0,
) -> list[dict[str, Any]]:
    """Normalize native MCP keys and legacy absolute-time timeline keyframes.

    Headless bulk edits store per-property rows with normalized ``at`` values;
    older timeline JSON stores flat ``time`` values on the project playhead.
    Convert those absolute times into the clip-local clock used by the player.
    """
    native = properties.get("concat_native_clip")
    native_keys = isinstance(native, dict) and "keys" in native
    raw = native.get("keys") if native_keys else properties.get("keys")
    if raw is None and not native_keys:
        raw = properties.get("keyframes")

    aliases = {
        "scale": ("scale_x", "scale_y"),
        "zoom": ("scale_x", "scale_y"),
        "scaleX": ("scale_x",),
        "scaleY": ("scale_y",),
        "scale_x": ("scale_x",),
        "scale_y": ("scale_y",),
        "positionX": ("position_x",),
        "positionY": ("position_y",),
        "offsetX": ("position_x",),
        "offsetY": ("position_y",),
        "x": ("position_x",),
        "y": ("position_y",),
        "position_x": ("position_x",),
        "position_y": ("position_y",),
        "rotation": ("rotation",),
        "opacity": ("opacity",),
        "volume": ("volume",),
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
                rows.extend((str(property_name), value) for value in values)
    elif isinstance(raw, list):
        rows.extend((None, value) for value in raw)
    else:
        return []

    normalized: list[dict[str, Any]] = []
    for mapped_property, item in rows:
        if not isinstance(item, dict):
            continue
        property_name = str(item.get("property") or mapped_property or "")
        targets = aliases.get(property_name, ())
        if not targets:
            continue
        try:
            if "time" in item:
                at = float(item["time"]) - max(0.0, float(clip_start))
            elif "at" in item:
                at = float(item["at"]) * max(0.0, float(duration))
            else:
                continue
            value = float(item.get("value"))
            if not math.isfinite(at) or not math.isfinite(value):
                continue
            if "time" in item:
                # Keep the last pre-clip value as the clip's initial state.
                at = max(0.0, at)
        except (TypeError, ValueError):
            continue
        interpolation = item.get("interpolation")
        if interpolation not in {"linear", "hold", "ease-in", "ease-out", "ease-in-out"}:
            ease = item.get("ease")
            try:
                ease_key = tuple(round(float(part), 6) for part in ease)
            except (TypeError, ValueError):
                ease_key = ()
            interpolation = {"in": "ease-in", "out": "ease-out", "inOut": "ease-in-out"}.get(ease, "linear") if isinstance(ease, str) else ease_map.get(ease_key, "linear")
        for target in targets:
            normalized.append({
                "time": at,
                "property": target,
                "value": value,
                "interpolation": interpolation,
                "nativeEase": item.get("ease") if "at" in item else None,
                "destinationEase": "at" in item,
            })
    # Multiple legacy keyframes before a clip all collapse to local time zero.
    # Keep the last value for each property/time pair so the clip starts from the
    # most recent pre-roll state instead of whichever row happened to come first.
    deduplicated: dict[tuple[str, float], dict[str, Any]] = {}
    for frame in normalized:
        key = (str(frame["property"]), round(float(frame["time"]), 6))
        deduplicated[key] = frame
    try:
        result = normalize_keyframes(list(deduplicated.values()))
        for frame in result:
            original = deduplicated[(frame["property"], frame["time"])]
            if original["destinationEase"]:
                frame["destinationEase"] = True
                curve = original["nativeEase"]
                if isinstance(curve, (list, tuple)) and len(curve) == 4 and all(
                    isinstance(v, (int, float)) and math.isfinite(v) for v in curve
                ):
                    frame["nativeEase"] = curve
        return result
    except ValueError:
        return []


def _native_preview_html(
    document: dict[str, Any], asset_urls: dict[str, str],
    start_seconds: float | None = None, end_seconds: float | None = None,
    proxy_urls: dict[str, str] | None = None,
) -> str:
    """Build a browser-playable composition from the active project's scene data."""
    timeline_data = document.get("timeline", {})
    try:
        timeline = TimelineDocument.from_dict(timeline_data if isinstance(timeline_data, dict) else {})
    except (TypeError, ValueError) as exc:
        message = json.dumps(str(exc))
        return (
            "<!doctype html><meta charset='utf-8'><title>Preview unavailable</title>"
            "<style>body{background:#10131b;color:#e8ecf2;font:16px Segoe UI;padding:32px}</style>"
            f"<h2>Preview unavailable</h2><p>Project scene data is invalid: {message}</p>"
        )

    tracks = {item.track_id: item for item in timeline.tracks}
    project_settings = document.get("settings", {})
    if not isinstance(project_settings, dict):
        project_settings = {}
    try:
        canvas_width = max(1, min(8192, int(project_settings.get("width", 1920))))
        canvas_height = max(1, min(8192, int(project_settings.get("height", 1080))))
    except (TypeError, ValueError):
        canvas_width, canvas_height = 1920, 1080
    canvas_background = str(project_settings.get("background_color") or project_settings.get("background") or "#000000")
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", canvas_background):
        canvas_background = "#000000"
    asset_by_id = {
        str(asset.get("asset_id")): asset
        for asset in document.get("assets", [])
        if isinstance(asset, dict) and asset.get("asset_id")
    }
    visual_clips = sorted(
        (clip for clip in timeline.clips if clip.kind in {"video", "image"}),
        key=lambda item: (
            item.start,
            tracks.get(item.track_id).order if item.track_id in tracks else 0,
            item.clip_id,
        ),
    )
    clip_numbers = {clip.clip_id: index + 1 for index, clip in enumerate(visual_clips)}
    creative_metadata = document.get("metadata", {}).get("creative_assets", {})
    fallback_stack = creative_metadata.get("font_fallback_stack", []) if isinstance(creative_metadata, dict) else []
    if not isinstance(fallback_stack, list):
        fallback_stack = []
    scenes = []
    missing = []
    approximations = set()
    for clip in sorted(timeline.clips, key=lambda item: (item.start, tracks.get(item.track_id).order if item.track_id in tracks else 0)):
        asset_info = asset_by_id.get(clip.asset_id, {})
        properties = clip.properties if isinstance(clip.properties, dict) else {}
        render_kind = clip.kind
        if render_kind in {"overlay", "layer"}:
            media_type = str(asset_info.get("media_type") or "")
            if media_type in {"video", "image", "audio"}:
                render_kind = media_type
            elif properties.get("text") or properties.get("content"):
                render_kind = "text"
        asset_url = asset_urls.get(clip.asset_id)
        if render_kind in {"video", "image", "audio"} and not asset_url:
            missing.append(clip.label or asset_info.get("filename") or clip.asset_id)
            continue
        track = tracks.get(clip.track_id)
        keyframes = _preview_keyframes(properties, float(clip.duration), float(clip.start))
        transform = properties.get("transform", {})
        if not isinstance(transform, dict):
            transform = {}
        native_clip = properties.get("concat_native_clip", {})
        if not isinstance(native_clip, dict):
            native_clip = {}
        def native_value(name, default=None):
            return native_clip.get(name, properties.get(name, default))

        scale = native_value("scale", transform.get("scale", 1.0))
        base_properties = {
            "offsetX": native_value("offsetX", transform.get("x", 0.0)),
            "offsetY": native_value("offsetY", transform.get("y", 0.0)),
            "rotation": native_value("rotation", transform.get("rotation", 0.0)),
            "scale": scale,
            "scaleX": scale if native_clip else properties.get("scaleX", transform.get("scaleX", scale)),
            "scaleY": scale if native_clip else properties.get("scaleY", transform.get("scaleY", scale)),
            "stretchX": native_value("stretchX", 1.0),
            "stretchY": native_value("stretchY", 1.0),
        }
        base_properties = {
            key: value for key, value in base_properties.items()
            if isinstance(value, (str, int, float)) and not isinstance(value, bool)
        }
        crop = native_value("crop")
        if not isinstance(crop, dict):
            crop = None
        background = native_value("background")
        if isinstance(background, dict) and background.get("kind") not in {"none", "color"}:
            approximations.add("Canvas " + str(background.get("kind")))
        for field, label in (
            ("mask", "masks"), ("canvasViewportV1", "canvas viewport"),
            ("speedCurve", "variable speed"), ("motion", "motion presets"),
            ("shape", "shapes"), ("animationClock", "compound animation"),
        ):
            if native_value(field):
                approximations.add(label)
        if native_value("transition") or properties.get("transition"):
            approximations.add("transitions")
        if native_value("blend", "normal") != "normal":
            approximations.add("blend modes")
        if render_kind not in {"image", "video", "audio", "text"}:
            approximations.add("generated layers / shapes")
        native_text = native_value("text")
        text_style = dict(native_text) if isinstance(native_text, dict) else {}
        legacy_style = properties.get("style", {})
        if isinstance(legacy_style, dict):
            # Preserve the full C Builder style contract for the browser preview,
            # while translating older compact keys into the shared TextStyle shape.
            for key, value in legacy_style.items():
                if value is not None and key not in text_style:
                    text_style[key] = value
            aliases = {
                "fontFamily": legacy_style.get("font"),
                "fontSizePx": legacy_style.get("size"),
                "color": legacy_style.get("color"),
                "outlineColor": legacy_style.get("outline"),
                "strokeColor": legacy_style.get("outline"),
                "position": legacy_style.get("position"),
            }
            for key, value in aliases.items():
                if value is not None and key not in text_style:
                    text_style[key] = value
        if text_style:
            text_style["fontStack"] = [str(name) for name in fallback_stack if isinstance(name, str)]
        if text_style and text_style.get("fontFamily"):
            try:
                from hyperfame.modules.creative_assets.catalog import resolve_gpu_font_family
                resolved_family = resolve_gpu_font_family(text_style["fontFamily"])
                if resolved_family:
                    text_style["fontFamily"] = resolved_family
            except Exception:
                pass
        text_value = (text_style.get("content", "") if isinstance(native_text, dict) else native_text) or properties.get("content") or clip.label
        if not text_style:
            text_style = None
        # GPU sources are always aspect-fitted before placement.
        fit_mode = "contain"
        try:
            blur_value = max(0.0, min(50.0, float(properties.get("blur", 0) or 0)))
        except (TypeError, ValueError):
            blur_value = 0.0
        video_effects = native_value("videoEffects", native_value("effects", [])) or []
        if video_effects:
            approximations.add("GPU effects (browser approximation)")
        if isinstance(video_effects, list):
            for effect in video_effects:
                if not isinstance(effect, dict) or "blur" not in str(effect.get("id") or effect.get("name") or "").lower():
                    continue
                parameters = effect.get("parameters") or effect.get("params") or effect.get("values") or {}
                candidates = [
                    effect.get("value"), effect.get("amount"), effect.get("radius"),
                    parameters.get("value") if isinstance(parameters, dict) else None,
                    parameters.get("amount") if isinstance(parameters, dict) else None,
                    parameters.get("radius") if isinstance(parameters, dict) else None,
                    parameters.get("blur") if isinstance(parameters, dict) else None,
                ]
                for candidate in candidates:
                    try:
                        blur_value = max(blur_value, max(0.0, min(50.0, float(candidate))))
                        break
                    except (TypeError, ValueError):
                        continue
        scenes.append({
            "id": clip.clip_id,
            "asset_id": clip.asset_id,
            "asset_name": str(asset_info.get("filename") or asset_info.get("name") or clip.label or "Media"),
            "clip_number": clip_numbers.get(clip.clip_id),
            "kind": render_kind,
            "start": float(clip.start),
            "duration": float(clip.duration),
            "source_in": float(clip.source_in),
            "rate": float(clip.playback_rate),
            "volume": float(clip.volume),
            "opacity": float(clip.opacity),
            "label": str(clip.label or ""),
            "text": str(text_value or clip.label or ""),
            "url": asset_url,
            "proxyUrl": (proxy_urls or {}).get(clip.asset_id) if properties.get("hyperframes_segment") else None,
            "visible": bool(track.visible) if track else True,
            "muted": bool(track.muted) if track else False,
            "order": int(track.order) if track else 0,
            "properties": {
                **base_properties,
                **{
                    key: properties[key] for key in (
                        "background", "fontSize", "fontFamily", "color", "textAlign"
                    ) if key in properties and isinstance(properties[key], (str, int, float))
                },
                "textStyle": text_style,
                "fitMode": fit_mode,
                "crop": crop,
                "flipH": bool(native_value("flipH", False)),
                "flipV": bool(native_value("flipV", False)),
                "blend": native_value("blend", "normal"),
                "canvasBackground": background if isinstance(background, dict) else None,
                "blur": blur_value,
                "filter": str(properties.get("filter") or ""),
                "backgroundColor": str(properties.get("background_color") or ""),
                "transition": str(properties.get("transition") or ""),
                "transitionDuration": properties.get("transition_duration", 0.35),
                "videoEffects": video_effects,
                "role": str(properties.get("role") or ""),
                "keyframes": keyframes,
            },
        })
    font_faces = []
    for asset in document.get("assets", []):
        if not isinstance(asset, dict) or asset.get("media_type") != "font":
            continue
        asset_id = asset.get("asset_id")
        url = asset_urls.get(asset_id) if isinstance(asset_id, str) else None
        creative = asset.get("creative_asset", {})
        if not url or not isinstance(creative, dict):
            continue
        family = re.sub(r"[^a-zA-Z0-9 _-]", "", str(creative.get("family") or "")).strip()
        if not family:
            continue
        extension = str(asset.get("extension") or Path(str(asset.get("filename") or "")).suffix).lower()
        font_format = "opentype" if extension == ".otf" else "truetype"
        weight = int(creative.get("weight", 400))
        style = "italic" if creative.get("italic") else "normal"
        font_faces.append(
            f"@font-face{{font-family:'{family}';src:url('{url}') format('{font_format}');"
            f"font-weight:{weight};font-style:{style};font-display:swap}}"
        )

    color_grade_pending = any(
        isinstance(clip.properties, dict)
        and any(
            isinstance(effect, dict)
            and (effect.get("id") in {"concat.adjust", "concat.curves"} or str(effect.get("id", "")).startswith("concat.lut-") or str(effect.get("id", "")).startswith("concat.look."))
            for effect in (clip.properties.get("videoEffects", []) or [])
        )
        for clip in timeline.clips
    )
    unsupported_transitions = sorted({
        str(clip.properties.get("transition"))
        for clip in timeline.clips
        if isinstance(clip.properties, dict)
        and str(clip.properties.get("transition") or "").lower() in {"push", "wipe"}
    })
    duration = max(
        float(timeline.duration),
        max((item["start"] + item["duration"] for item in scenes), default=0.0),
    )
    start = 0.0 if start_seconds is None else float(start_seconds)
    end = duration if end_seconds is None else float(end_seconds)
    if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start or end > duration:
        raise ValueError("Preview range must satisfy 0 <= start <= end <= timeline duration.")
    scenes = [
        item for item in scenes
        if item["start"] < end and item["start"] + item["duration"] > start
    ]
    payload = json.dumps(
        {"title": str(document.get("title") or "Untitled Project"), "duration": duration,
         "start": start, "end": end,
         "fps": float(timeline.fps), "scenes": scenes, "missing": missing,
         "canvas": {"width": canvas_width, "height": canvas_height, "background": canvas_background},
         "colorGradePending": color_grade_pending,
         "unsupportedTransitions": unsupported_transitions,
         "approximations": sorted(approximations)},
        ensure_ascii=False, allow_nan=False,
    ).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")

    html = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>HyperFame Preview</title>
<style>
*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;background:#0c0f16;color:#e9eaf2;font:14px Segoe UI,Arial}
body{display:flex;flex-direction:column}.stage-wrap{flex:1;min-height:0;display:grid;place-items:center;padding:16px}
#stage{position:relative;width:min(100%,calc((100vh - 100px)*16/9));aspect-ratio:16/9;background:#050608;overflow:hidden;outline:1px solid #30384a;border-radius:8px;container-type:size}
.layer{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}.layer[hidden]{display:none}.picture-window{position:absolute;inset:0;overflow:hidden}.picture-source{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}.picture-backing{position:absolute;inset:0}.picture-backing[hidden]{display:none}
.layer-text{position:absolute;left:50%;top:50%;display:block;width:max-content;height:auto;text-align:center;padding:0;font-weight:700;white-space:pre-wrap;max-width:88%;transform:translate(-50%,-50%)}
/*HYPERFAME_FONT_FACES*/
#empty[hidden]{display:none}#empty{position:absolute;inset:0;display:grid;place-items:center;text-align:center;color:#9ba4b8;padding:30px}
.controls{display:none}
button{background:#282f40;color:#f4f5fa;border:1px solid #424c62;border-radius:7px;padding:8px 14px;cursor:pointer}
button:hover{background:#39435a}input[type=range]{flex:1;min-width:60px;accent-color:#8b72ff}
#clock{font-variant-numeric:tabular-nums;color:#c4c9d6;min-width:100px;text-align:right}
#status{display:block;min-height:28px;padding:6px 16px;color:#b8c1d4;background:#151a25;border-top:1px solid #30384a;font-size:12px;line-height:1.4;white-space:normal}
</style></head><body>
<div class="stage-wrap"><div id="stage"><div id="empty">Preparing project preview…</div></div></div>
<div class="controls"><button id="play">Play</button><input id="seek" type="range" min="0" max="1000" value="0"><span id="clock">00:00 / 00:00</span></div>
<div id="status">Native composition preview · basic media layering; advanced effects may differ from final render.</div>
<script id="composition-data" type="application/json">""" + payload + """</script>
<script>
(() => {
 const data=JSON.parse(document.getElementById('composition-data').textContent);
 const stage=document.getElementById('stage'), empty=document.getElementById('empty');
 const playButton=document.getElementById('play'), seek=document.getElementById('seek'), clock=document.getElementById('clock');
 const duration=Math.max(0,data.duration||0); const rawStart=Number(data.start), rawEnd=Number(data.end); const rangeStart=Math.max(0,Math.min(duration,Number.isFinite(rawStart)?rawStart:0)); const rangeEnd=Math.max(rangeStart,Math.min(duration,Number.isFinite(rawEnd)?rawEnd:duration)); const rangeDuration=rangeEnd-rangeStart; let current=rangeStart, playing=false, last=0, raf=0;
 const media=[];
 const mediaErrors=new Map();
 const canvas=data.canvas||{width:1920,height:1080,background:'#050608'};
 const canvasWidth=Math.max(1,Number(canvas.width)||1920),canvasHeight=Math.max(1,Number(canvas.height)||1080);
 stage.style.aspectRatio=canvasWidth+' / '+canvasHeight;
 const wrap=stage.parentElement;
 function resizeStage(){
   const css=getComputedStyle(wrap);
   const w=wrap.clientWidth-parseFloat(css.paddingLeft)-parseFloat(css.paddingRight);
   const h=wrap.clientHeight-parseFloat(css.paddingTop)-parseFloat(css.paddingBottom);
   if(w<=0||h<=0)return;
   const scale=Math.min(w/canvasWidth,h/canvasHeight);
   stage.style.width=(canvasWidth*scale)+'px';
   stage.style.height=(canvasHeight*scale)+'px';
 }
 new ResizeObserver(resizeStage).observe(wrap);resizeStage();
 stage.style.background=String(canvas.background||'#050608');
 const fmt=n=>{n=Math.max(0,Math.floor(n||0));return String(Math.floor(n/60)).padStart(2,'0')+':'+String(n%60).padStart(2,'0')};
 const safeNumber=(v,fallback=0)=>Number.isFinite(Number(v))?Number(v):fallback;
 function cubicEase(p,curve){
   const [x1,y1,x2,y2]=curve;
   const axis=(t,a,b)=>3*(1-t)*(1-t)*t*a+3*(1-t)*t*t*b+t*t*t;
   let lo=0,hi=1;
   for(let i=0;i<24;i++){const mid=(lo+hi)/2;if(axis(mid,Math.max(0,Math.min(1,x1)),Math.max(0,Math.min(1,x2)))<p)lo=mid;else hi=mid;}
   return axis((lo+hi)/2,y1,y2);
 }
 function animatedValue(scene,propertyName,localTime,fallback){
   const frames=(scene.properties?.keyframes||[]).filter(k=>k.property===propertyName).sort((a,b)=>a.time-b.time);
   if(!frames.length)return fallback;
   if(localTime<=frames[0].time)return safeNumber(frames[0].value,fallback);
   if(localTime>=frames[frames.length-1].time)return safeNumber(frames[frames.length-1].value,fallback);
   for(let i=0;i<frames.length-1;i++){
     const left=frames[i],right=frames[i+1];
     if(localTime>=left.time&&localTime<=right.time){
       if(localTime===right.time)return safeNumber(right.value,fallback);
       const easing=right.destinationEase?right:left;
       if(easing.interpolation==='hold')return safeNumber(left.value,fallback);
       const span=right.time-left.time;if(span<=0)return safeNumber(right.value,fallback);
       let p=(localTime-left.time)/span;
       const curves={'ease-in':[.42,0,1,1],'ease-out':[0,0,.58,1],'ease-in-out':[.42,0,.58,1]};
       if(easing.destinationEase){const curve=easing.nativeEase||curves[easing.interpolation];if(curve)p=cubicEase(p,curve);}
       else if(easing.interpolation==='ease-in')p=p*p;
       else if(easing.interpolation==='ease-out')p=1-(1-p)*(1-p);
       else if(easing.interpolation==='ease-in-out')p=p*p*(3-2*p);
       const a=safeNumber(left.value,fallback),b=safeNumber(right.value,fallback);
       return a+(b-a)*p;
     }
   }
   return safeNumber(frames[frames.length-1].value,fallback);
 }
 function fitPicture(item){
   const {scene,el,holder}=item,p=scene.properties||{};
   if(!holder)return;
   const w=el.naturalWidth||el.videoWidth,h=el.naturalHeight||el.videoHeight;
   if(!w||!h)return;
   const c=p.crop||{},fraction=v=>Math.max(0,Math.min(.9,safeNumber(v)));
   const x0=Math.min(w-1,Math.round(w*fraction(c.left))),y0=Math.min(h-1,Math.round(h*fraction(c.top)));
   const x1=Math.min(w,Math.max(x0+1,Math.round(w*(1-fraction(c.right))))),y1=Math.min(h,Math.max(y0+1,Math.round(h*(1-fraction(c.bottom)))));
   const cw=x1-x0,ch=y1-y0,k=Math.min(canvasWidth/cw,canvasHeight/ch);
   const fw=Math.max(1,Math.round(cw*k)),fh=Math.max(1,Math.round(ch*k));
   const left=Math.floor((canvasWidth-fw)/2),top=Math.floor((canvasHeight-fh)/2);
   Object.assign(holder.style,{inset:'auto',left:((p.flipH?canvasWidth-fw-left:left)/canvasWidth*100)+'%',top:((p.flipV?canvasHeight-fh-top:top)/canvasHeight*100)+'%',width:(fw/canvasWidth*100)+'%',height:(fh/canvasHeight*100)+'%',transform:'scale('+(p.flipH?-1:1)+','+(p.flipV?-1:1)+')'});
   Object.assign(el.style,{inset:'auto',left:(-x0/cw*100)+'%',top:(-y0/ch*100)+'%',width:(w/cw*100)+'%',height:(h/ch*100)+'%',objectFit:'fill'});
 }
 function makeScene(scene){
   let el;
   if(scene.kind==='video'){el=document.createElement('video');el.playsInline=true;el.preload='metadata';el.src=scene.url;el.playbackRate=Math.max(.1,Math.min(8,safeNumber(scene.rate,1)));el.volume=Math.max(0,Math.min(1,scene.volume));el.muted=!!scene.muted||Number(scene.volume)<=0;}
   else if(scene.kind==='audio'){el=document.createElement('audio');el.preload='metadata';el.src=scene.url;el.playbackRate=Math.max(.1,Math.min(8,safeNumber(scene.rate,1)));el.volume=Math.max(0,Math.min(1,scene.volume));el.muted=!!scene.muted||Number(scene.volume)<=0;}
   else if(scene.kind==='image'){el=document.createElement('img');el.src=scene.url;el.alt=scene.label;el.className='layer';}
   else {
     el=document.createElement('div');el.className='layer layer-text';
     const style=scene.properties?.textStyle||{};
     const words=Array.isArray(style.karaokeWords)?style.karaokeWords:[];
     if(style.karaoke&&words.length){
       words.forEach((word,index)=>{
         if(index)el.appendChild(document.createTextNode(' '));
         const span=document.createElement('span');
         span.className='caption-word';span.textContent=String(word.text||'');
         span.dataset.start=String(safeNumber(word.startMs));span.dataset.end=String(safeNumber(word.endMs));
         el.appendChild(span);
       });
     }else{el.textContent=scene.text||scene.label||'';}
   }
   const picture=scene.kind==='image'||scene.kind==='video';
   const surface=picture?document.createElement('div'):el;
   let holder=null,backing=null;
   if(picture){
     surface.className='layer';holder=document.createElement('div');holder.className='picture-window';
     el.className='picture-source';holder.appendChild(el);surface.appendChild(holder);
   }else if(scene.kind!=='audio')el.classList.add('layer');
   surface.hidden=true;
   if(picture)el.hidden=false;
   if(scene.kind==='audio')el.style.display='none';
   const p=scene.properties||{};
   const style=p.textStyle||{};
   const x=safeNumber(p.offsetX),y=safeNumber(p.offsetY),scale=safeNumber(p.scale,1),rotation=safeNumber(p.rotation);
   surface.style.zIndex=String(scene.order||0);
   if(scene.kind!=='audio'){
     const clipOpacity=Math.max(0,Math.min(1,safeNumber(scene.opacity,1)));
     el.style.opacity=String(clipOpacity);
     if(scene.kind==='text'&&p.textStyle){
       const textOpacity=Math.max(0,Math.min(1,safeNumber(style.opacity,1)));
       el.style.opacity=String(clipOpacity*textOpacity);
       const family=String(style.fontFamily||'Hanken Grotesk').replace(/[^a-zA-Z0-9 _-]/g,'');
       const stack=[family,...(Array.isArray(style.fontStack)?style.fontStack:[])]
         .map(name=>String(name).replace(/[^a-zA-Z0-9 _-]/g,''))
         .filter((name,index,all)=>name&&all.indexOf(name)===index);
       el.style.fontFamily=stack.map(name=>'"'+name+'"').join(', ')+', sans-serif';
       el.style.direction='auto';el.style.unicodeBidi='plaintext';
       el.style.fontSize=style.fontSizePx
         ?(Math.max(8,Math.min(300,safeNumber(style.fontSizePx,48)))/canvasHeight*100)+'cqh'
         :Math.max(.5,Math.min(100,safeNumber(style.fontSize,.05)*100))+'cqh';
       el.style.fontWeight=String(Math.max(100,Math.min(900,safeNumber(style.fontWeight,600))));
       el.style.fontStyle=style.italic?'italic':'normal';
       el.style.color=String(style.color||'#ffffff');
       el.style.textAlign=['left','center','right'].includes(style.align)?style.align:'center';
       el.style.lineHeight=String(Math.max(.5,Math.min(3,safeNumber(style.lineHeight,1.2))));
       el.style.letterSpacing=(safeNumber(style.tracking)*100)+'cqh';
       el.style.wordSpacing=(safeNumber(style.wordSpacing)*100)+'cqh';
       const maxWidth=safeNumber(style.maxWidth,0);
       el.style.maxWidth=maxWidth>0?(Math.min(1,maxWidth)*100)+'%':'none';
       if(style.background){
         const bg=String(style.background),match=/^#([0-9a-fA-F]{6})$/.exec(bg);
         if(match){
           const hex=match[1],alpha=Math.max(0,Math.min(1,safeNumber(style.backgroundOpacity,1)));
           const red=parseInt(hex.slice(0,2),16),green=parseInt(hex.slice(2,4),16),blue=parseInt(hex.slice(4,6),16);
           el.style.background='rgba('+red+','+green+','+blue+','+alpha+')';
         }else el.style.background=bg;
       }
       if(style.backgroundRadius)el.style.borderRadius=(safeNumber(style.backgroundRadius)*100)+'cqh';
       if(style.backgroundPaddingX||style.backgroundPaddingY)
         el.style.padding=(safeNumber(style.backgroundPaddingY)*100)+'cqh '+(safeNumber(style.backgroundPaddingX)*100)+'cqh';
       if(style.strokeWidth)el.style.webkitTextStroke=(safeNumber(style.strokeWidth)*100)+'cqh '+String(style.strokeColor||'#000000');
       else if(style.outlineColor)el.style.webkitTextStroke='1px '+String(style.outlineColor);
       if(style.shadow)el.style.textShadow='0 0 .45em rgba(0,0,0,.85)';
       if(style.maxHeight)el.style.maxHeight=(safeNumber(style.maxHeight)*100)+'%';
     }else if(scene.kind==='text'||scene.kind==='overlay'){
       if(p.color)el.style.color=String(p.color);
       if(p.background)el.style.background=String(p.background);
       if(p.fontSize)el.style.fontSize=Math.max(8,Math.min(160,safeNumber(p.fontSize,36)))+'px';
       if(p.fontFamily)el.style.fontFamily=String(p.fontFamily).replace(/[^a-zA-Z0-9 ,_-]/g,'');
       if(p.textAlign)el.style.textAlign=['left','center','right'].includes(p.textAlign)?p.textAlign:'center';
     }
     if(scene.kind==='image'||scene.kind==='video'){
       el.style.objectFit='contain';
       const bg=p.canvasBackground;
       if(bg?.kind==='color'&&/^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(bg.color||'')){
         backing=document.createElement('div');backing.className='picture-backing';backing.hidden=true;
         backing.style.backgroundColor=bg.color.slice(0,7);backing.style.zIndex=String(scene.order||0);stage.appendChild(backing);
       }
       if(['multiply','screen','overlay','darken','lighten','difference','exclusion','hard-light','soft-light','color-dodge','color-burn'].includes(p.blend))surface.style.mixBlendMode=p.blend;
       const blur=Math.max(0,Math.min(50,safeNumber(p.blur,0)));
       const filter=String(p.filter||'').trim();
       const safeFilter=/^[a-zA-Z0-9.%(),\\s-]+$/.test(filter)?filter:'';
       el.style.filter=[blur>0?'blur('+(blur/canvasHeight*100)+'cqh)':'',safeFilter].filter(Boolean).join(' ');
       if(p.backgroundColor&&/^#[0-9a-fA-F]{6}$/.test(p.backgroundColor))el.style.backgroundColor=p.backgroundColor;
     }
     stage.appendChild(surface);
   }
   if(scene.kind==='audio')document.body.appendChild(el);
   const item={scene,el,surface,holder,backing,playPending:false,playFailed:false,proxyAttempted:false,proxyPreparing:false};
   if(picture){
     const loaded=()=>{item.proxyPreparing=false;item.playPending=false;item.playFailed=false;fitPicture(item);clearMediaError(scene);update(current);};
     el.addEventListener(scene.kind==='image'?'load':'loadedmetadata',loaded);
     if(scene.kind==='image'){el.addEventListener('error',()=>reportMediaError(scene,'failed to load image.'));fitPicture(item);}
   }
   if(scene.kind==='audio'||scene.kind==='video'){
     el.addEventListener('error',()=>{if(!prepareProxy(item))reportMediaError(scene,'failed to load the media file. Check that the source exists and uses a supported format.');});
     el.addEventListener('loadedmetadata',()=>clearMediaError(scene));
   }
   return item;
 }
 for(const scene of data.scenes||[])media.push(makeScene(scene));
 const visualCount=media.filter(item=>['video','image','text','overlay'].includes(item.scene.kind)).length;
 if(visualCount){empty.hidden=true;}else{
   empty.textContent=(data.missing&&data.missing.length)
    ?'Media is missing. Check the asset paths in the active project.'
    :'No visual scenes are available yet. Add media or text in Timeline Planner.';
 }
 const notices=[];
 if(data.missing&&data.missing.length)notices.push('Missing media: '+data.missing.join(', '));
 if(data.colorGradePending)notices.push('Some Adjust/LUT colour effects are not reproduced by the native preview; use the HyperFrames/GPU render for final effect parity.');
 if(data.approximations&&data.approximations.length)notices.push('Render-only / approximate: '+data.approximations.join(', '));
 if(data.unsupportedTransitions&&data.unsupportedTransitions.length)notices.push('Preview does not yet reproduce these transitions: '+data.unsupportedTransitions.join(', '));
 const statusElement=document.getElementById('status');
 function refreshStatus(){
   const messages=[...notices,...Array.from(mediaErrors.values())];
   statusElement.textContent=messages.length?messages.join('  •  '):'Native composition preview · '+canvasWidth+' × '+canvasHeight;
 }
 function reportMediaError(scene,message){
   const label=String(scene.asset_name||scene.label||scene.kind||'Media');
   mediaErrors.set(scene.id,String(scene.kind||'Media')+' "'+label+'": '+String(message));
   refreshStatus();
 }
 function clearMediaError(scene){
   if(mediaErrors.delete(scene.id))refreshStatus();
 }
 function prepareProxy(item){
   if(!item.scene.proxyUrl)return false;
   if(item.proxyPreparing)return true;
   if(item.proxyAttempted)return false;
   item.proxyAttempted=true;item.proxyPreparing=true;item.playFailed=false;
   reportMediaError(item.scene,'Preparing compatible HyperFrames preview…');
   // Wait for the atomic cached file before Chromium requests byte ranges.
   fetch(item.scene.proxyUrl,{method:'HEAD'}).then(response=>{
     if(!response.ok)throw new Error('Preview conversion failed (HTTP '+response.status+').');
     item.proxyPreparing=false;item.playPending=false;item.playFailed=false;
     item.el.src=item.scene.proxyUrl;item.el.load();
   }).catch(error=>{
     item.proxyPreparing=false;item.playFailed=true;
     reportMediaError(item.scene,'Could not prepare compatible preview. '+error.message);
   });
   return true;
 }
 function requestMediaPlay(item){
   if(item.proxyPreparing||item.playPending||item.playFailed||!item.el.paused)return;
   item.playPending=true;
   let result;
   try{result=item.el.play();}
   catch(error){
     item.playPending=false;item.playFailed=true;
     if(error?.name==='NotSupportedError'&&prepareProxy(item))return;
     const reason=error&&error.name==='NotAllowedError'?'playback was blocked by Chromium autoplay policy.':(error&&error.message?error.message:'media playback failed.');
     reportMediaError(item.scene,reason);return;
   }
   if(result&&typeof result.then==='function'){
     result.then(()=>{item.playPending=false;clearMediaError(item.scene);}).catch(error=>{
       item.playPending=false;item.playFailed=true;
       if(item.proxyPreparing||(error?.name==='NotSupportedError'&&prepareProxy(item)))return;
       const reason=error&&error.name==='NotAllowedError'?'playback was blocked by Chromium autoplay policy.':(error&&error.message?error.message:'media playback failed.');
       reportMediaError(item.scene,reason);
     });
   }else item.playPending=false;
 }
 refreshStatus();
 let selectedClip=null;
 function update(t){
   current=Math.max(rangeStart,Math.min(rangeEnd,t));
   const frameTime=current===rangeEnd&&rangeDuration>0?Math.max(rangeStart,rangeEnd-1/Math.max(1,data.fps||30)):current;
   seek.value=rangeDuration?String(Math.round((current-rangeStart)/rangeDuration*1000)):'0';
   clock.textContent=fmt(current)+' / '+fmt(duration);
   const activeVisual=media.filter(item=>{
     const s=item.scene;
     return (s.kind==='video'||s.kind==='image')&&s.visible&&frameTime>=s.start&&frameTime<s.start+s.duration;
   }).sort((a,b)=>(a.scene.order-b.scene.order)||(a.scene.start-b.scene.start));
   const selected=activeVisual.length?activeVisual[activeVisual.length-1].scene:null;
   selectedClip=selected?{
     id:selected.id, assetId:selected.asset_id, number:selected.clip_number,
     label:selected.label||('Clip '+String(selected.clip_number||'')),
     assetName:selected.asset_name||selected.label||'Media', kind:selected.kind
   }:null;
   for(const item of media){
     const s=item.scene,e=item.el,surface=item.surface,active=s.visible&&frameTime>=s.start&&frameTime<s.start+s.duration;
     const localTime=Math.max(0,frameTime-s.start);
     if(s.kind==='audio'){
       if(active){
         const target=s.source_in+localTime*s.rate;
         if(e.readyState>=1&&Math.abs((e.currentTime||0)-target)>(playing ? .35 : .001))e.currentTime=target;
         e.playbackRate=Math.max(.1,Math.min(8,safeNumber(s.rate,1)));
         e.muted=!!s.muted;
         e.volume=Math.max(0,Math.min(1,animatedValue(s,'volume',localTime,s.volume)));
         if(playing&&!e.muted)requestMediaPlay(item);
         else if((!playing||e.muted)&&!e.paused)e.pause();
       }else if(!e.paused)e.pause();
       continue;
     }
     surface.hidden=!active;
     if(item.backing)item.backing.hidden=!active;
     const p=s.properties||{};
     const x=animatedValue(s,'position_x',localTime,safeNumber(p.offsetX));
     const y=animatedValue(s,'position_y',localTime,safeNumber(p.offsetY));
     const sx=animatedValue(s,'scale_x',localTime,safeNumber(p.scaleX,safeNumber(p.scale,1)))*safeNumber(p.stretchX,1);
     const sy=animatedValue(s,'scale_y',localTime,safeNumber(p.scaleY,safeNumber(p.scale,1)))*safeNumber(p.stretchY,1);
     const rotation=animatedValue(s,'rotation',localTime,safeNumber(p.rotation));
     const opacity=animatedValue(s,'opacity',localTime,s.opacity);
     if(s.kind==='text'&&p.textStyle){
       e.style.left='calc(50% + '+(x*100)+'cqw)';
       if(p.textStyle.position==='top'){
         e.style.top='calc(12% + '+(y*100)+'cqh)';e.style.bottom='auto';
         e.style.transform='translate(-50%,0) scale('+Math.max(.05,Math.min(8,sx))+','+Math.max(.05,Math.min(8,sy))+') rotate('+rotation+'deg)';
       }else if(p.textStyle.position==='bottom'){
         e.style.top='auto';e.style.bottom='calc(10% - '+(y*100)+'cqh)';
         e.style.transform='translate(-50%,0) scale('+Math.max(.05,Math.min(8,sx))+','+Math.max(.05,Math.min(8,sy))+') rotate('+rotation+'deg)';
       }else{
         e.style.top='calc(50% + '+(y*100)+'cqh)';e.style.bottom='auto';
         e.style.transform='translate(-50%,-50%) scale('+Math.max(.05,Math.min(8,sx))+','+Math.max(.05,Math.min(8,sy))+') rotate('+rotation+'deg)';
       }
       if(p.textStyle.karaoke){
         const timeMs=localTime*1000;
         for(const word of e.querySelectorAll('.caption-word')){
           const active=timeMs>=safeNumber(word.dataset.start)&&timeMs<safeNumber(word.dataset.end);
           word.style.color=active?String(p.textStyle.karaokeColor||p.textStyle.color||'#ffffff'):String(p.textStyle.color||'#ffffff');
           word.style.background=active?String(p.textStyle.karaokeBackground||'transparent'):'transparent';
           word.style.borderRadius='0.16em';word.style.padding=active?'0 .12em':'0';
         }
       }
     }else{
       surface.style.transform='translate('+x*100+'%,'+y*100+'%) rotate('+rotation+'deg) scale('+sx+','+sy+')';
     }
     let renderedOpacity=Math.max(0,Math.min(1,opacity));
     const transition=String(p.transition||'').toLowerCase();
     const transitionDuration=Math.min(Math.max(0,safeNumber(p.transitionDuration,.35)),s.duration/2);
     if(transitionDuration>0&&(transition==='cross-fade'||transition==='fade-black')){
       const fadeIn=Math.max(0,Math.min(1,(current-s.start)/transitionDuration));
       const fadeOut=Math.max(0,Math.min(1,(s.start+s.duration-current)/transitionDuration));
       renderedOpacity*=Math.min(fadeIn,fadeOut);
     }
     if(s.kind==='text'&&p.textStyle)renderedOpacity*=Math.max(0,Math.min(1,safeNumber(p.textStyle.opacity,1)));
     surface.style.opacity=String(renderedOpacity);
     if(s.kind==='video'){
       e.playbackRate=Math.max(.1,Math.min(8,safeNumber(s.rate,1)));
       e.muted=!!s.muted;
       e.volume=Math.max(0,Math.min(1,animatedValue(s,'volume',localTime,s.volume)));
       if(active){
         const target=s.source_in+localTime*s.rate;
         if(e.readyState>=1&&Math.abs((e.currentTime||0)-target)>(playing ? .2 : .001))e.currentTime=target;
         if(playing)requestMediaPlay(item);
         else if(!e.paused)e.pause();
       }else if(!e.paused)e.pause();
     }
   }
 }
 function frame(now){if(!playing)return;if(last)current+=(now-last)/1000;last=now;if(current>=rangeEnd){current=rangeEnd;playing=false;playButton.textContent='Play';last=0;}update(current);if(playing)raf=requestAnimationFrame(frame);}
 function setPlaying(value){
   const next=!!value&&rangeDuration>0;
   if(next&&!playing)for(const item of media)item.playFailed=false;
   playing=next;
   if(playing){last=0;playButton.textContent='Pause';update(current);raf=requestAnimationFrame(frame);}
   else{cancelAnimationFrame(raf);last=0;playButton.textContent='Play';update(current);}
 }
 playButton.addEventListener('click',()=>setPlaying(!playing));
 seek.addEventListener('input',()=>{setPlaying(false);update(rangeStart+rangeDuration*(Number(seek.value)/1000));});
 window.hyperfamePreview={play:()=>setPlaying(true),pause:()=>setPlaying(false),seek:t=>{setPlaying(false);update(rangeStart+(Number(t)||0));},state:()=>({current,duration,start:rangeStart,end:rangeEnd,playing,selectedClip,mediaErrors:Array.from(mediaErrors.values())})};
 update(rangeStart);
})();
</script></body></html>"""
    return html.replace("/*HYPERFAME_FONT_FACES*/", "".join(font_faces))


def _rendered_output_html(asset_url: str) -> str:
    """Build a truthful player for the latest FFmpeg-produced project video."""
    source = json.dumps(asset_url).replace("<", "\\\\u003c")
    return """<!doctype html><html lang='en'><head><meta charset='utf-8'>
    <meta name='viewport' content='width=device-width,initial-scale=1'><title>HyperFame Render Preview</title>
    <style>html,body{margin:0;width:100%;height:100%;background:#0c0f16;color:#e9eaf2;font:14px Segoe UI,Arial}
    body{display:grid;place-items:center;padding:20px;box-sizing:border-box}#stage{width:min(100%,1200px);}
    video{display:block;width:100%;max-height:calc(100vh - 40px);background:#000;border:1px solid #30384a;border-radius:8px}</style>
    </head><body><div id='stage'><video controls playsinline preload='metadata'></video></div>
    <script>document.querySelector('video').src=""" + source + """;</script></body></html>"""


class _LoopbackHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class PreviewServer:
    """Serve one project's preview on an ephemeral loopback-only HTTP endpoint."""

    def __init__(self) -> None:
        self._server: _LoopbackHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._token = ""
        self._html_path: Path | None = None
        self._assets: dict[str, Path] = {}
        self._cache_dir: Path | None = None
        self.mode = "unavailable"

    @property
    def url(self) -> str:
        if self._server is None:
            return ""
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/p/{self._token}/index.html"

    @property
    def port(self) -> int | None:
        return self._server.server_address[1] if self._server else None

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}" if self.port else ""

    @property
    def token_prefix(self) -> str:
        return f"/p/{self._token}/" if self._token else ""

    def start(
        self, project_root: str | Path, document: dict[str, Any], *,
        start_seconds: float | None = None, end_seconds: float | None = None,
        force_native: bool = False,
    ) -> str:
        self.stop()
        root = Path(project_root).expanduser().resolve(strict=True)
        self._token = secrets.token_urlsafe(24)
        try:
            cache_root = project_cache_dir(root, "browser")
        except (OSError, ValueError):
            cache_root = app_cache_dir("browser")
        self._cache_dir = Path(tempfile.mkdtemp(prefix="session-", dir=cache_root))
        self._html_path = self._cache_dir / "index.html"
        self._assets = {}
        for item in document.get("assets", []):
            if not isinstance(item, dict):
                continue
            asset_id = item.get("asset_id")
            if isinstance(asset_id, str) and asset_id and asset_id not in self._assets:
                resolved = _asset_file(root, item)
                if resolved:
                    self._assets[asset_id] = resolved

        timeline = document.get("timeline", {})
        has_scenes = bool(timeline.get("clips")) if isinstance(timeline, dict) else False
        proxy_assets = {
            clip.get("asset_id"): self._assets[clip["asset_id"]]
            for clip in timeline.get("clips", [])
            if isinstance(clip, dict) and clip.get("kind") == "video"
            and isinstance(clip.get("properties"), dict)
            and clip["properties"].get("hyperframes_segment")
            and clip.get("asset_id") in self._assets
        } if isinstance(timeline, dict) else {}
        rendered_output = None
        if not force_native and not has_scenes:
            for candidate in (
                root / "Exports" / ".preview_pending.mp4",
                root / "Exports" / "final_video.mp4",
                root / "Exports" / ".pipeline_preview_pending.mp4",
                root / "exports" / ".preview_pending.mp4",
                root / "exports" / "final_video.mp4",
                root / "exports" / ".pipeline_preview_pending.mp4",
            ):
                if candidate.is_file():
                    try:
                        resolved_output = candidate.resolve(strict=True)
                        resolved_output.relative_to(root)
                    except (OSError, ValueError):
                        continue
                    rendered_output = resolved_output
                    break
        if rendered_output is not None:
            self._assets["rendered-output"] = rendered_output
            self.mode = "rendered-output"
            html = _rendered_output_html(f"/p/{self._token}/assets/rendered-output")
        else:
            self.mode = "native"
            html = _native_preview_html(
                document,
                {asset_id: f"/p/{self._token}/assets/{asset_id}" for asset_id in self._assets},
                start_seconds=start_seconds,
                end_seconds=end_seconds,
                proxy_urls={asset_id: f"/p/{self._token}/preview-proxy/{asset_id}"
                            for asset_id in proxy_assets},
            )
        self._html_path.write_text(html, encoding="utf-8")
        owner = self
        session_token = self._token

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _format: str, *_args) -> None:
                return

            def _respond_file(self, path: Path, *, verified_proxy: bool = False) -> None:
                try:
                    resolved = path.resolve(strict=True)
                    if verified_proxy:
                        if resolved != path or resolved.parent != cache_root.resolve():
                            self.send_error(404)
                            return
                    elif owner._html_path is not None and resolved != owner._html_path.resolve():
                        if resolved not in owner._assets.values():
                            self.send_error(404)
                            return
                except (OSError, ValueError):
                    self.send_error(404)
                    return
                size = resolved.stat().st_size
                start, end, status = 0, max(0, size - 1), 200
                range_header = self.headers.get("Range")
                if range_header:
                    try:
                        unit, value = range_header.split("=", 1)
                        if unit != "bytes" or "," in value:
                            raise ValueError
                        left, right = value.split("-", 1)
                        if left:
                            start = int(left)
                            end = int(right) if right else size - 1
                        else:
                            length = int(right)
                            start = max(0, size - length)
                        if start < 0 or start >= size or end < start:
                            raise ValueError
                        end = min(end, size - 1)
                        status = 206
                    except (ValueError, TypeError):
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                length = end - start + 1 if size else 0
                self.send_response(status)
                self.send_header("Content-Type", "video/webm" if verified_proxy else mimetypes.guess_type(resolved.name)[0] or "application/octet-stream")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'self' data: blob:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; img-src 'self' data: blob:; connect-src 'self'")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                if self.command == "HEAD" or not length:
                    return
                with resolved.open("rb") as stream:
                    stream.seek(start)
                    remaining = length
                    while remaining:
                        block = stream.read(min(1024 * 1024, remaining))
                        if not block:
                            break
                        self.wfile.write(block)
                        remaining -= len(block)

            def _dispatch(self) -> None:
                parsed = urlsplit(self.path)
                prefix = f"/p/{session_token}/"
                if owner._token != session_token or not parsed.path.startswith(prefix):
                    self.send_error(404)
                    return
                relative = parsed.path[len(prefix):]
                if relative == "index.html" and owner._html_path is not None:
                    self._respond_file(owner._html_path)
                    return
                if relative.startswith("preview-proxy/"):
                    asset_id = unquote(relative[len("preview-proxy/"):])
                    source = proxy_assets.get(asset_id)
                    if source is None or owner._token != session_token:
                        self.send_error(404)
                        return
                    try:
                        proxy = _browser_video_proxy(source, cache_root)
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                        self.send_error(503, "HyperFrames preview conversion failed")
                        return
                    if owner._token != session_token:
                        self.send_error(404)
                        return
                    self._respond_file(proxy, verified_proxy=True)
                    return
                if relative.startswith("assets/"):
                    asset_id = unquote(relative[len("assets/"):])
                    path = owner._assets.get(asset_id)
                    if path is not None:
                        self._respond_file(path)
                        return
                self.send_error(404)

            def do_GET(self) -> None:
                self._dispatch()

            def do_HEAD(self) -> None:
                self._dispatch()

        self._server = _LoopbackHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, name="hyperfame-preview", daemon=True)
        self._thread.start()
        return self.url
    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        if self._cache_dir is not None:
            shutil.rmtree(self._cache_dir, ignore_errors=True)
            self._cache_dir = None
        self._html_path = None
        self._assets = {}
        self._token = ""
        self.mode = "unavailable"
