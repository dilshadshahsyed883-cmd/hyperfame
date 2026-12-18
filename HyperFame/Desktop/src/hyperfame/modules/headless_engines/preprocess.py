"""Project-bound preprocessing jobs using the same native engines as the desktop."""
from __future__ import annotations
from pathlib import Path
import json
import re
import sys
import uuid

from .context import project_context


OPERATIONS = {
    "inventory": {"perceptual"},
    "image_search": {"keyword", "count"},
    "image_finish": {"mode"},
    "edge_tts": {"script", "voice", "rate", "pitch", "volume", "default_gap_ms", "parallel_sections"},
    "edge_transcribe": {"language", "model"},
    "supporting_clips": {"source", "ranges", "scene_index", "cut_mode", "include_audio", "parallel"},
    "b_roll": {"source", "ranges", "keyword"},
    "youtube_download": {"url", "mode", "quality", "container", "playlist", "audio_format", "subtitles"},
}


def _source(root, value):
    if not isinstance(value, str) or not value:
        raise ValueError("A project-local source path is required.")
    path = root / value
    if path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file():
        raise ValueError("Source must be a regular file inside the project.")
    return path.resolve()


def _ranges(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 1000:
        raise ValueError("Provide 1–1000 [start_ms,end_ms] ranges.")
    if any(not isinstance(pair, list) or len(pair) != 2 or
           any(type(n) is not int for n in pair) or not 0 <= pair[0] < pair[1] <= 86_400_000 for pair in value):
        raise ValueError("Ranges must contain increasing integer millisecond positions.")
    return value


def _image_backend():
    backend = Path(__file__).resolve().parents[4] / "apps" / "ImageDownloader"
    if not backend.is_dir():
        raise RuntimeError("Image Downloader backend unavailable.")
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))


def start(args, services, runtime):
    operation = args["operation"]
    options = dict(args.get("options") or {})
    if operation not in OPERATIONS or set(options) - OPERATIONS[operation]:
        raise ValueError("Unsupported preprocessing operation or option.")
    root, document, revision = project_context(args["path"], services)
    root = Path(root).resolve()
    if args.get("expectedRevision") != revision:
        raise ValueError("Project revision changed; read the project again.")
    if operation != "inventory" and args.get("confirm") is not True:
        raise PermissionError("Preprocessing writes require confirm:true.")
    if operation in {"image_search", "youtube_download"} and args.get("authorizedMedia") is not True:
        raise PermissionError("Confirm that the requested media is authorized for use.")
    if operation in {"edge_tts", "edge_transcribe"} and args.get("confirmUpload") is not True:
        raise PermissionError("Sending script/audio to the configured provider requires confirmUpload:true.")
    if operation in {"supporting_clips", "b_roll"}:
        source = _source(root, options.pop("source", None))
        ranges = _ranges(options.pop("ranges", None))
    # Serialize jobs writing the same project from this headless process.
    with runtime.preprocess_lock:
        existing = runtime.current_preprocess.get(str(root))
        if existing and runtime.jobs.status(existing).get("state") in {"queued", "running", "cancelling"}:
            raise ValueError("A preprocessing job is already running for this project.")

        def work(cancel, update):
            def progress(event):
                update(**event)
            if operation == "inventory":
                from hyperfame.core.preprocess_inventory import inventory_report
                return inventory_report(root, document, cancel_event=cancel, progress=progress,
                                        perceptual=options.get("perceptual", True))
            if operation == "edge_tts":
                from hyperfame.modules.ai_video_studio.services.section_narration import generate_sectioned_narration
                return generate_sectioned_narration(root, cancel_event=cancel, progress=progress, **options)
            if operation == "edge_transcribe":
                from hyperfame.modules.ai_video_studio.services.section_narration import transcribe_sectioned_narration
                from hyperfame.modules.ai_video_studio.services.secure_settings import load_groq_key
                return transcribe_sectioned_narration(root, api_key=load_groq_key(), cancel_event=cancel, progress=progress, **options)
            if operation == "youtube_download":
                from hyperfame.modules.youtube_downloader import DownloadOptions, YouTubeDownloadJob
                url = options.pop("url")
                job = YouTubeDownloadJob(url, DownloadOptions(output_dir=str(root), **options), cancel_event=cancel)
                return job.run(progress=progress)
            if operation == "supporting_clips":
                from hyperfame.modules.supporting_clips_extractor import build_local_manual_scan, extract_supporting_clips
                scan = build_local_manual_scan(source, ranges, cancel_event=cancel)
                return extract_supporting_clips(source, scan, root, project_name=root.name,
                                                cancel_event=cancel, progress=progress, **options)
            if operation == "b_roll":
                from hyperfame.modules.b_roll_extractor import extract_segment
                from hyperfame.modules.supporting_clips_extractor.engine import probe_video
                info = probe_video(source, cancel_event=cancel)
                if any(end > info["duration_ms"] for _, end in ranges):
                    raise ValueError("Range exceeds source duration.")
                outputs = []
                for first, last in ranges:
                    outputs.append(str(extract_segment(source, root, start_ms=first, duration_ms=last-first,
                                                       cancel_event=cancel, progress=progress, **options)))
                return {"outputs": outputs, "completed": len(outputs)}
            _image_backend()
            if operation == "image_finish":
                from project_tools import finish_image, project_images
                mode = options.get("mode", "finish")
                if mode not in {"finish", "collect", "convert"}:
                    raise ValueError("Unsupported image finishing mode.")
                outputs = []
                for path in project_images(root):
                    if cancel.is_set():
                        break
                    output = finish_image(path, root, mode)
                    if output:
                        outputs.append(str(output))
                    progress({"stage": "finish", "done": len(outputs)})
                return {"outputs": outputs}
            if operation == "image_search":
                import crawler
                import downloader
                keyword = options.get("keyword")
                count = options.get("count", 10)
                if not isinstance(keyword, str) or not keyword.strip() or len(keyword) > 200 or type(count) is not int or not 1 <= count <= 100:
                    raise ValueError("Enter a search keyword and count from 1–100.")
                quality = downloader.ImageQuality(root)
                paths = []
                prefix = re.sub(r"[^A-Za-z0-9._-]", "_", keyword)[:48] or "image"
                for page, batch in enumerate(crawler.iter_bing_image_batches(keyword, safe_mode=True, max_pages=20, cancel_event=cancel)):
                    if cancel.is_set() or len(paths) >= count:
                        break
                    downloader.download_images(batch, str(root), file_prefix=f"{prefix}_{page}", target=count-len(paths),
                                               saved_paths=paths, cancel_event=cancel, quality=quality)
                    progress({"stage": "download", "done": len(paths), "total": count})
                report = root / f"image-sources-{uuid.uuid4().hex}.json"
                with report.open("x", encoding="utf-8") as stream:
                    json.dump(quality.sources, stream, indent=2)
                return {"outputs": paths, "requested": count, "sourceReport": str(report),
                        "status": "completed" if len(paths)==count else "partial"}
            raise ValueError("Unknown preprocessing operation")
        result = runtime.jobs.start_callable("preprocess:" + operation, work)
        runtime.current_preprocess[str(root)] = result["jobId"]
        runtime.preprocess_jobs[result["jobId"]] = str(root)
        return result


def status(args, services, runtime, cancel=False):
    root, _, _ = project_context(args["path"], services)
    job_id = args["jobId"]
    if runtime.preprocess_jobs.get(job_id) != str(Path(root).resolve()):
        raise ValueError("Unknown preprocessing job for this project.")
    return runtime.jobs.cancel(job_id, wait_seconds=0.1) if cancel else runtime.jobs.status(job_id)
