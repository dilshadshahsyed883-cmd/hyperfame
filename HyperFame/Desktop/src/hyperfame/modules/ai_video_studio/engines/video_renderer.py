from __future__ import annotations

import json
import shutil
import subprocess
import threading
from pathlib import Path

from hyperfame.core.storage import safe_storage_name, unique_storage_path
from hyperfame.core.cache import temporary_project_dir
from hyperfame.core.media_tools import hidden_subprocess_options

IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff'}


def _tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    suffix = '.exe' if __import__('os').name == 'nt' else ''
    roots = [
        Path(__import__('os').environ.get('LOCALAPPDATA', Path.home() / 'AppData' / 'Local')) / 'NFLClipExtractor' / 'tools' / 'ffmpeg',
        Path(__file__).resolve().parents[1] / 'tools' / 'ffmpeg',
    ]
    for root in roots:
        candidate = root / (name + suffix)
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError(f'{name} was not found. Install FFmpeg and add it to PATH, or run the app FFmpeg setup first.')



def check_render_capability(project_folder):
    """Check readiness for the renderer that will actually handle this project."""
    project = Path(project_folder).expanduser()
    if (project / "hyperfame.project.json").is_file():
        from .native_renderer import check_native_render_capability
        return check_native_render_capability(project)

    # Legacy AI Video Studio projects still use the original pipeline renderer.
    missing = []
    if not project.is_dir():
        return False, ["active project folder"]
    for relative in (Path("Narration") / "narration.mp3", Path("Analysis") / "transcript.json"):
        if not (project / relative).is_file():
            missing.append(relative.as_posix())
    media_extensions = IMAGE_EXTENSIONS | {".mp4", ".mov", ".mkv", ".webm"}
    media_roots = (
        project / "Ratio_Studio_Images",
        project / "Scanned_Images",
        project / "media_clips",
    )
    has_media = any(
        candidate.is_file() and candidate.suffix.lower() in media_extensions
        for root in media_roots if root.is_dir()
        for candidate in root.rglob("*")
    )
    if not has_media:
        missing.append("pipeline images or extracted video clips")
    return not missing, missing


def _run(command, cancel_event=None, progress=None, stage='Rendering'):
    # communicate(timeout=...) drains both pipes while FFmpeg runs. Waiting on
    # poll()/wait() first can deadlock when either pipe buffer fills.
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding='utf-8', errors='replace', **hidden_subprocess_options())
    while True:
        if cancel_event is not None and cancel_event.is_set():
            process.terminate()
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
            raise InterruptedError('Video rendering cancelled.')
        try:
            stdout, stderr = process.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            continue
    if process.returncode:
        raise RuntimeError(f'FFmpeg failed ({process.returncode}):\n{(stderr or stdout)[-5000:]}')
    if progress:
        progress({'stage': stage, 'status': 'command_completed'})


def _srt_time(seconds: float) -> str:
    ms = max(0, round(float(seconds) * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f'{hours:02}:{minutes:02}:{secs:02},{ms:03}'


def write_srt(transcript: dict, output: Path) -> int:
    rows = []
    for seg in transcript.get('segments', []):
        text = str(seg.get('text') or '').strip()
        if not text:
            continue
        start, end = float(seg.get('start', 0)), float(seg.get('end', 0))
        if end <= start:
            continue
        rows.append((start, end, text))
    if not rows:
        for word in transcript.get('words', []):
            text = str(word.get('word') or word.get('text') or '').strip()
            if text:
                rows.append((float(word.get('start', 0)), float(word.get('end', 0)), text))
    output.write_text(''.join(f'{i}\n{_srt_time(a)} --> {_srt_time(b)}\n{t}\n\n' for i, (a, b, t) in enumerate(rows, 1)), encoding='utf-8-sig')
    return len(rows)


def _resolution(config: dict):
    value = str(config.get('resolution', '1080p')).lower()
    if '2160' in value or '4k' in value:
        return 3840, 2160
    if '1440' in value or 'qhd' in value:
        return 2560, 1440
    return 1920, 1080


def _aspect(config: dict):
    value = str(config.get('aspect_ratio', '16:9')).lower()
    if '9:16' in value:
        return 1080, 1920
    if '1:1' in value:
        return 1080, 1080
    return _resolution(config)


def render_project_video(project_folder, output_file=None, burn_subtitles=False,
                         progress=None, cancel_event=None, fps=30, preset='veryfast', crf=20):
    """Stage 07: randomly arrange stills (2–5s) and short clips (<=3s), then add narration."""
    import random
    project = Path(project_folder).expanduser().resolve()
    if not project.is_dir():
        raise NotADirectoryError(f'Project folder not found: {project}')
    config_path = project / 'project.json'
    narration = project / 'Narration' / 'narration.mp3'
    transcript_path = project / 'Analysis' / 'transcript.json'
    for required in (narration, transcript_path):
        if not required.is_file():
            raise FileNotFoundError(f'Required production file is missing: {required}. Run the production pipeline first.')
    config = json.loads(config_path.read_text(encoding='utf-8')) if config_path.is_file() else {}
    transcript = json.loads(transcript_path.read_text(encoding='utf-8'))
    target_duration = float(transcript.get('duration') or 0)
    if target_duration <= 0:
        raise ValueError('Narration duration is missing or invalid in Analysis/transcript.json.')
    try:
        ffmpeg, ffprobe = _tool('ffmpeg'), _tool('ffprobe')
    except RuntimeError:
        if __import__('os').name == 'nt':
            from ..services.pipeline import _ensure_nfl_runtime
            _ensure_nfl_runtime()
        ffmpeg, ffprobe = _tool('ffmpeg'), _tool('ffprobe')
    width, height = _aspect(config)
    export_dir = project / 'Exports'
    export_dir.mkdir(parents=True, exist_ok=True)
    with temporary_project_dir(project, "render-legacy") as scratch:
        work_dir = Path(scratch)
        output = (
            Path(output_file).expanduser().resolve()
            if output_file
            else unique_storage_path(f"{safe_storage_name(project.name)}-ffmpeg.mp4")
        )
        output.parent.mkdir(parents=True, exist_ok=True)

        image_source = project / 'Ratio_Studio_Images'
        if not image_source.is_dir() or not any(p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS for p in image_source.rglob('*')):
            image_source = project / 'Scanned_Images'
        images = [p for p in image_source.rglob('*') if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS] if image_source.is_dir() else []
        clips_dir = project / 'media_clips'
        clips = [p for p in clips_dir.rglob('*') if p.is_file() and p.suffix.lower() in {'.mp4', '.mov', '.mkv', '.webm'}] if clips_dir.is_dir() else []
        if not images and not clips:
            raise FileNotFoundError('Stage 07 cannot render: no images or extracted video clips were found.')

        # Shuffle both pools, then choose randomly between available media types for each segment.
        random.shuffle(images)
        random.shuffle(clips)
        image_index = clip_index = 0
        segments, timeline_rows = [], []
        cursor = 0.0
        segment_index = 0
        while cursor < target_duration - 0.01:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError('Stage 07 rendering cancelled.')
            use_video = bool(clips) and (not images or random.random() < 0.5)
            if use_video:
                source = clips[clip_index % len(clips)]
                clip_index += 1
                duration = min(3.0, target_duration - cursor)
                media_type = 'video'
            else:
                source = images[image_index % len(images)]
                image_index += 1
                duration = min(random.uniform(2.0, 5.0), target_duration - cursor)
                media_type = 'image'
            segment_index += 1
            segment_file = work_dir / f'random_segment_{segment_index:04d}.mp4'
            scale = f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,fps={fps},format=yuv420p'
            command = [ffmpeg, '-y']
            if media_type == 'image':
                command += ['-loop', '1', '-framerate', str(fps), '-i', str(source)]
                vf = scale
            else:
                command += ['-stream_loop', '-1', '-i', str(source)]
                vf = f'trim=duration={duration:.3f},setpts=PTS-STARTPTS,{scale}'
            command += ['-t', f'{duration:.3f}', '-vf', vf, '-an', '-c:v', 'libx264', '-preset', preset,
                        '-crf', str(crf), '-r', str(fps), '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(segment_file)]
            _run(command, cancel_event, progress, f'Stage 07 · Rendering random segment {segment_index}')
            segments.append(segment_file)
            timeline_rows.append({'type': media_type, 'source': str(source), 'start': round(cursor, 3),
                                  'end': round(cursor + duration, 3), 'duration': round(duration, 3)})
            cursor += duration
            if progress:
                progress({'stage': 'Random media assembly', 'done': min(cursor, target_duration),
                          'total': target_duration, 'media_type': media_type, 'source': str(source)})

        concat_file = work_dir / 'concat.txt'
        concat_file.write_text(''.join("file '" + str(p.resolve()).replace("'", "'\\''") + "'\n" for p in segments), encoding='utf-8')
        silent_video = work_dir / 'video_only.mp4'
        _run([ffmpeg, '-y', '-f', 'concat', '-safe', '0', '-i', str(concat_file), '-c', 'copy', '-movflags', '+faststart', str(silent_video)], cancel_event, progress, 'Joining random media')

        timeline_file = export_dir / 'timeline.json'
        timeline_file.write_text(json.dumps({'schema_version': 1, 'resolution': f'{width}x{height}', 'fps': fps,
                                             'captions': False, 'tracks': timeline_rows}, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        # No subtitle file is generated or muxed. Preserve the H.264 video stream with stream-copy.
        mux = [ffmpeg, '-y', '-i', str(silent_video), '-i', str(narration), '-map', '0:v:0', '-map', '1:a:0',
               '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-shortest', '-movflags', '+faststart', str(output)]
        _run(mux, cancel_event, progress, 'Muxing narration and exporting final video')
        probe = subprocess.run([ffprobe, '-v', 'error', '-show_entries', 'format=duration,size', '-of', 'json', str(output)],
                               capture_output=True, text=True, encoding='utf-8', errors='replace', **hidden_subprocess_options())
        if probe.returncode != 0:
            raise RuntimeError(f'FFprobe failed ({probe.returncode}): {(probe.stderr or probe.stdout)[-4000:]}')
        metadata = json.loads(probe.stdout) if probe.stdout.strip() else {}
        result = {'output_file': str(output), 'timeline_file': str(timeline_file), 'scene_count': len(segments),
                  'resolution': f'{width}x{height}', 'fps': fps,
                  'duration_seconds': float(metadata.get('format', {}).get('duration') or 0),
                  'size_bytes': int(metadata.get('format', {}).get('size') or output.stat().st_size),
                  'captions': False, 'subtitles': False, 'video_stream_copy': True}
        manifest = export_dir / 'render_manifest.json'
        manifest.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        if progress:
            progress({'stage': 'Export complete', 'status': 'completed', **result})
        return result
