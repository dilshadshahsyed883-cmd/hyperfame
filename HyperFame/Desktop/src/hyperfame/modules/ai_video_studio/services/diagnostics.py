from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]


def _module_ready(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _ffmpeg_path(name: str):
    found = shutil.which(name)
    if found:
        return found
    suffix = ".exe" if os.name == "nt" else ""
    roots = [
        Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "NFLClipExtractor" / "tools" / "ffmpeg",
        APP_DIR / "tools" / "ffmpeg",
    ]
    for root in roots:
        candidate = root / (name + suffix)
        if candidate.is_file():
            return str(candidate)
    return None


def get_engine_diagnostics(groq_key: str = "", parallel_workers: int = 3) -> list[dict]:
    scanner = (APP_DIR / "engines" / "project_scanner.py").is_file()
    ratio = _module_ready("PIL") and (APP_DIR / "engines" / "ratio_studio.py").is_file()
    edge = _module_ready("edge_tts")
    groq_requests = _module_ready("requests")
    ffmpeg, ffprobe = _ffmpeg_path("ffmpeg"), _ffmpeg_path("ffprobe")
    clip_engine = (APP_DIR / "engines" / "nfl_clip_extractor" / "engine.py").is_file()
    renderer = (APP_DIR / "engines" / "video_renderer.py").is_file()
    return [
        {"name": "Project Scanner", "ok": scanner, "status": "Module ready" if scanner else "Module missing", "detail": "Image scanner module found." if scanner else "Core scanner file is missing."},
        {"name": "Ratio Studio", "ok": ratio, "status": "Ready" if ratio else "Dependency missing", "detail": "Pillow and ratio engine detected." if ratio else "Install Pillow or restore ratio_studio.py."},
        {"name": "Edge TTS", "ok": edge, "status": "Ready" if edge else "Package missing", "detail": "edge-tts package detected; network/voice availability is checked when generating." if edge else "Install requirements to add edge-tts."},
        {"name": "Groq API", "ok": bool(groq_key and groq_requests), "status": "Key saved · not connection-tested" if groq_key and groq_requests else ("Key missing" if not groq_key else "requests missing"), "detail": "A saved key is not proof of a successful API connection. Run Groq Transcription to verify it."},
        {"name": "Parallel Workers", "ok": clip_engine, "status": f"{max(1, min(6, int(parallel_workers)))} clip workers configured" if clip_engine else "Worker engine missing", "detail": "Used by the clip extractor for parallel clip processing; other pipeline stages remain sequential."},
        {"name": "JSON Timeline Builder", "ok": renderer, "status": "Random media timeline" if renderer else "Integration incomplete", "detail": "Stage 07 creates a random visual timeline from images and short video clips; no scene plan or captions are required."},
        {"name": "FFmpeg Renderer", "ok": renderer and bool(ffmpeg and ffprobe), "status": "Ready" if renderer and ffmpeg and ffprobe else ("FFmpeg/FFprobe missing" if renderer else "Renderer module missing"), "detail": f"Renderer: {'found' if renderer else 'missing'} · FFmpeg: {'found' if ffmpeg else 'missing'} · FFprobe: {'found' if ffprobe else 'missing'}."},
    ]
