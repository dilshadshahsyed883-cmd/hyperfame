"""Headless operations over the official HyperFrames CLI and existing adapter."""
from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from hyperfame.integrations.hyperframes.adapter import HyperFramesAdapter
from .context import project_context, revision_for, resolve_path
from hyperfame.integrations.hyperframes.project_sync import (
    WORKSPACE_DIRECTORY, is_current_sync, sync_project,
    _normalize_nested_composition_source, _replace_impact_font_family,
)
from hyperfame.integrations.hyperframes.render_config import HyperFramesRenderConfig
from .jobs import JobManager


def _adapter(services: Any) -> HyperFramesAdapter:
    value = services.get("hyperframes_adapter") if isinstance(services, dict) else getattr(services, "hyperframes_adapter", None)
    if value is not None:
        return value
    feature = services.get("hyperframes_feature") if isinstance(services, dict) else getattr(services, "hyperframes_feature", None)
    if feature is not None and getattr(feature, "adapter", None) is not None:
        return feature.adapter
    settings = services.get("settings") if isinstance(services, dict) else getattr(services, "settings", None)
    configured = ""
    if settings is not None:
        try:
            configured = str(settings.get("hyperframes.cli_path", "") or "")
        except Exception:
            configured = ""
    return HyperFramesAdapter(configured)


def _project(path: str, services: Any = None) -> tuple[Path, dict[str, Any]]:
    root, project, _revision = project_context(path, services)
    return root, project


def _workspace(root: Path, services: Any = None) -> Path:
    return resolve_path(root / WORKSPACE_DIRECTORY, services, allow_missing=True)


def _cli(adapter: HyperFramesAdapter, cwd: Path, arguments: list[str], timeout: int = 300) -> dict[str, Any]:
    command = adapter.command(arguments)
    process_options: dict[str, Any] = {}
    if os.name == "nt":
        # The desktop app has no console of its own. Without CREATE_NO_WINDOW,
        # launching node.exe from a GUI process can flash/open a standalone
        # black console for every HyperFrames check, preview and status call.
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        process_options["startupinfo"] = startupinfo
        process_options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    result = subprocess.run(
        command,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        shell=False,
        env=adapter.process_environment(),
        **process_options,
    )
    stdout, stderr = result.stdout or "", result.stderr or ""
    payload: Any = None
    try:
        payload = json.loads(stdout.strip())
    except (ValueError, TypeError):
        payload = None
    return {
        "success": result.returncode == 0,
        "returnCode": result.returncode,
        "stdout": stdout[-16000:],
        "stderr": stderr[-16000:],
        "data": payload,
        "command": arguments[0] if arguments else None,
    }


def _require_ok(result: dict[str, Any], operation: str) -> dict[str, Any]:
    if not result["success"]:
        details = result.get("data") or result.get("stderr") or result.get("stdout")
        raise RuntimeError(f"HyperFrames {operation} failed: {details}")
    return result


def doctor(services: Any) -> dict[str, Any]:
    adapter = _adapter(services)
    result = _cli(adapter, Path.cwd(), ["doctor", "--json"], timeout=180)
    data = result.get("data")
    if data is None:
        return {"success": result["success"], "available": adapter.is_available(),
                "executable": adapter.executable(), "returnCode": result["returnCode"],
                "stdout": result["stdout"], "stderr": result["stderr"]}
    return {"success": True, "available": adapter.is_available(),
            "executable": adapter.executable(), "diagnostics": data,
            "renderReady": bool(data.get("renderReady", False)),
            "allChecksPassed": bool(data.get("ok", False))}


def synchronize(path: str, transparent_overlay: bool = True, services: Any = None) -> dict[str, Any]:
    root, project = _project(path, services)
    result = sync_project(root, project)
    composition = result.composition_file
    if transparent_overlay:
        source = composition.read_text(encoding="utf-8")
        source = source.replace("background: #000;", "background: transparent;")
        source = source.replace("background: #000 }}", "background: transparent }}")
        temporary = composition.with_suffix(composition.suffix + ".tmp")
        temporary.write_text(source, encoding="utf-8", newline="\n")
        os.replace(temporary, composition)
    return {
        "success": True,
        "projectRoot": str(root),
        "workspace": str(result.workspace),
        "composition": str(result.composition_file),
        "manifest": str(result.manifest_file),
        "copiedAssets": result.copied_assets,
        "clipCount": result.clip_count,
        "transparentOverlay": bool(transparent_overlay),
        "engine": "official HyperFrames",
    }


def context(path: str, services: Any = None) -> dict[str, Any]:
    root, project = _project(path, services)
    timeline = project.get("timeline") or {}
    assets = {str(item.get("asset_id")): item for item in project.get("assets", []) if isinstance(item, dict)}
    clips = []
    for clip in timeline.get("clips", []):
        if not isinstance(clip, dict):
            continue
        asset_id = str(clip.get("asset_id") or "")
        asset = assets.get(asset_id, {})
        clips.append({
            "clipId": clip.get("clip_id"),
            "assetId": asset_id,
            "trackId": clip.get("track_id"),
            "kind": clip.get("kind"),
            "start": clip.get("start"),
            "duration": clip.get("duration"),
            "sourceIn": clip.get("source_in"),
            "mediaPath": asset.get("path") or asset.get("relative_path"),
        })
    revision = revision_for(root, project, services)
    return {
        "projectRoot": str(root),
        "projectId": project.get("project_id"),
        "title": project.get("title"),
        "settings": project.get("settings"),
        "revision": revision,
        "tracks": timeline.get("tracks", []),
        "clips": clips,
        "sourceMediaCount": len(assets),
    }


def prepare_sources(path: str, expected_revision: str, source_clip_ids: list[str] | None = None,
                    services: Any = None) -> dict[str, Any]:
    root, project = _project(path, services)
    snapshot = context(path, services)
    if snapshot["revision"] != expected_revision:
        raise RuntimeError("Project revision changed; reread hyperframes_context before preparing sources.")
    workspace = _workspace(root, services)
    if not is_current_sync(workspace, project):
        synchronize(path, services=services)
    workspace.mkdir(parents=True, exist_ok=True)
    assets_dir = workspace / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    selected = set(source_clip_ids or [])
    all_clips = (project.get("timeline") or {}).get("clips", [])
    known_clip_ids = {str(row.get("clip_id")) for row in all_clips if isinstance(row, dict)}
    unknown = selected - known_clip_ids
    if unknown:
        raise ValueError("Unknown sourceClipIds: " + ", ".join(sorted(unknown)))
    selected_clips = [
        row for row in all_clips
        if isinstance(row, dict) and (not selected or row.get("clip_id") in selected)
    ]
    clip_asset_ids = {
        str(row.get("asset_id"))
        for row in selected_clips
        if row.get("asset_id")
    }
    skipped_non_media = [
        str(row.get("clip_id")) for row in selected_clips if not row.get("asset_id")
    ]
    assets = {str(item.get("asset_id")): item for item in project.get("assets", []) if isinstance(item, dict)}
    staged = []
    for asset_id in sorted(clip_asset_ids):
        asset = assets.get(asset_id)
        if not asset:
            raise ValueError(f"Timeline references missing asset {asset_id}.")
        raw = str(asset.get("path") or "").strip()
        source = Path(raw).expanduser() if raw else Path()
        if raw and not source.is_absolute():
            source = root / source
        if not source.is_file():
            relative = str(asset.get("relative_path") or "").strip()
            source = (root / relative) if relative else source
        source = resolve_path(source, services, allow_missing=False)
        if not source.is_file():
            raise FileNotFoundError(f"Source media is unavailable: {source}")
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", source.name).strip("._") or "media"
        safe_asset_id = re.sub(r"[^A-Za-z0-9_-]+", "", asset_id)[:12] or "asset"
        target = assets_dir / f"{safe_asset_id}-{safe_name}"
        storage = "existing"
        if (not target.is_file() or target.stat().st_size != source.stat().st_size
                or target.stat().st_mtime_ns != source.stat().st_mtime_ns):
            temporary = target.with_name(target.name + ".staging")
            temporary.unlink(missing_ok=True)
            try:
                os.link(source, temporary)
                storage = "hardlink"
            except OSError:
                shutil.copy2(source, temporary)
                storage = "copy"
            os.replace(temporary, target)
        staged.append({"assetId": asset_id, "source": str(source),
                       "workspacePath": target.relative_to(workspace).as_posix(), "storage": storage})
    return {"success": True, "revision": snapshot["revision"], "staged": staged,
            "sourceCount": len(staged), "skippedNonMediaClipIds": skipped_non_media,
            "originalsModified": False}


def catalog(services: Any, query: str | None = None, item_type: str | None = None,
            tag: str | None = None) -> dict[str, Any]:
    adapter = _adapter(services)
    args = ["catalog", "--json"]
    if query:
        args.extend(["--query", query])
    if item_type:
        args.extend(["--type", item_type])
    if tag:
        args.extend(["--tag", tag])
    result = _cli(adapter, Path.cwd(), args, timeout=180)
    if not result["success"]:
        return result
    return {"success": True, "catalog": result["data"] if result["data"] is not None else result["stdout"]}


def add(path: str, name: str, services: Any, no_clipboard: bool = True) -> dict[str, Any]:
    root, _project_doc = _project(path, services)
    workspace = _workspace(root, services)
    if not is_current_sync(workspace, _project_doc):
        synchronize(path, services=services)
    adapter = _adapter(services)
    args = ["add", name, "--dir", str(workspace), "--json"]
    if no_clipboard:
        args.append("--no-clipboard")
    return _cli(adapter, workspace, args, timeout=300)


def _atomic_write(path: Path, content: str, *, replace: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not replace:
        raise FileExistsError(f"Refusing to overwrite existing composition file: {path}")
    if path.exists() and replace:
        backup = path.with_suffix(path.suffix + ".bak")
        if not backup.exists():
            shutil.copy2(path, backup)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def compose(path: str, composition_id: str, source_html: str, *, css: str = "",
            javascript: str = "", start: float = 0.0, duration: float | None = None,
            replace_existing: bool = False, services: Any = None) -> dict[str, Any]:
    root, _project_doc = _project(path, services)
    workspace = _workspace(root, services)
    if not is_current_sync(workspace, _project_doc):
        synchronize(path, services=services)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", composition_id):
        raise ValueError("compositionId may contain only letters, numbers, underscores and hyphens.")
    if not isinstance(source_html, str) or "<template" not in source_html.lower():
        raise ValueError("Composition HTML must contain a template element.")
    if "</template>" not in source_html.lower():
        raise ValueError("Composition HTML template must have a closing </template> tag.")
    if not re.search(r'<div[^>]+id=["\']root["\'][^>]*data-composition-id=["\']' + re.escape(composition_id) + r'["\']', source_html, re.I):
        raise ValueError("The template must wrap div#root whose data-composition-id matches compositionId.")
    if start < 0 or (duration is not None and duration <= 0):
        raise ValueError("Composition start must be non-negative and duration must be positive.")
    folder = workspace / "compositions"
    html_path = folder / f"{composition_id}.html"
    index_path = workspace / "index.html"
    index = index_path.read_text(encoding="utf-8")
    existing_host = re.search(
        r'<div class="clip"[^>]*data-composition-id="' + re.escape(composition_id) + r'"[^>]*></div>',
        index, re.I,
    )
    if existing_host and not replace_existing:
        raise ValueError(f"Composition host {composition_id} already exists in index.html.")
    if not replace_existing:
        pending_files = [html_path]
        if javascript:
            pending_files.append(folder / f"{composition_id}.js")
        occupied = [str(item) for item in pending_files if item.exists()]
        if occupied:
            raise FileExistsError("Refusing to overwrite composition files: " + ", ".join(occupied))
    if "</body>" not in index.lower():
        raise ValueError("HyperFrames index.html has no closing body tag; refusing an unsafe mount.")
    # HyperFrames merges a nested template into its host. Inline CSS inside
    # the template so root selectors are rewritten by the compiler and cannot
    # silently stop matching after composition mounting.
    if css:
        inline_css = _replace_impact_font_family(css)
        source_html = re.sub(
            r"</template\s*>",
            lambda _match: "<style>\n" + inline_css + "\n</style>\n</template>",
            source_html, count=1, flags=re.I,
        )
    if javascript:
        source_html = re.sub(
            r"</template\s*>",
            f'<script src="./{composition_id}.js"></script></template>',
            source_html, count=1, flags=re.I,
        )
    if javascript:
        _atomic_write(folder / f"{composition_id}.js", javascript, replace=replace_existing)
    _atomic_write(html_path, source_html, replace=replace_existing)
    normalized_html = _normalize_nested_composition_source(html_path, workspace, composition_id)
    if normalized_html and normalized_html != html_path.read_text(encoding="utf-8"):
        _atomic_write(html_path, normalized_html, replace=True)

    host = (
        f'<div id="composition-{html.escape(composition_id, quote=True)}" class="clip" '
        f'data-composition-id="{html.escape(composition_id, quote=True)}" '
        f'data-composition-src="compositions/{composition_id}.html" '
        f'data-start="{float(start):.6f}"'
    )
    if duration is not None:
        host += f' data-duration="{float(duration):.6f}"'
    host += "></div>"
    if existing_host:
        index = index[:existing_host.start()] + host + index[existing_host.end():]
    else:
        match = re.search(r"</body\s*>", index, re.I)
        index = index[:match.start()] + host + "\n" + index[match.start():]
    _atomic_write(index_path, index, replace=True)
    return {"success": True, "compositionId": composition_id,
            "composition": str(html_path), "mountedIn": str(index_path),
            "hostAttribute": "data-composition-src", "backupCreatedForIndex": True}


def motion_assert(path: str, assertions: list[dict[str, Any]], replace_existing: bool = False,
                  duration: float | None = None, services: Any = None) -> dict[str, Any]:
    root, _project_doc = _project(path, services)
    workspace = _workspace(root, services)
    target = workspace / "index.motion.json"
    allowed = {"appearsBy", "before", "staysInFrame", "keepsMoving"}
    if not isinstance(assertions, list) or not assertions:
        raise ValueError("Provide at least one motion assertion.")
    if duration is not None and float(duration) <= 0:
        raise ValueError("Motion assertion duration must be positive.")
    for index, row in enumerate(assertions, 1):
        if not isinstance(row, dict) or row.get("kind") not in allowed:
            raise ValueError("Motion assertions must use kind: appearsBy, before, staysInFrame or keepsMoving.")
        kind = row["kind"]
        required = {
            "appearsBy": ("selector", "bySec"),
            "before": ("a", "b"),
            "staysInFrame": ("selector",),
            "keepsMoving": (),
        }[kind]
        if any(not row.get(key) for key in required):
            raise ValueError(f"Motion assertion {index} ({kind}) is missing required fields: {required}.")
        if kind == "appearsBy" and (not isinstance(row.get("bySec"), (int, float)) or row["bySec"] < 0):
            raise ValueError(f"Motion assertion {index} bySec must be a non-negative number.")
        if kind == "keepsMoving" and row.get("maxStaticSec") is not None and (
            not isinstance(row["maxStaticSec"], (int, float)) or row["maxStaticSec"] <= 0
        ):
            raise ValueError(f"Motion assertion {index} maxStaticSec must be positive.")
    if target.exists() and not replace_existing:
        raise FileExistsError("index.motion.json already exists; set replaceExisting:true to replace it.")
    payload = {"assertions": assertions}
    if duration is not None:
        payload["duration"] = float(duration)
    _atomic_write(target, json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                  replace=replace_existing)
    return {"success": True, "path": str(target), "assertionCount": len(assertions),
            "duration": duration}


def check(path: str, services: Any, *, at: list[float] | None = None,
          strict: bool = False, snapshots: bool = False) -> dict[str, Any]:
    root, _project_doc = _project(path, services)
    workspace = _workspace(root, services)
    if not is_current_sync(workspace, _project_doc):
        synchronize(path, services=services)
    adapter = _adapter(services)
    args = ["check", str(workspace), "--json"]
    if strict:
        args.append("--strict")
    if snapshots:
        args.append("--snapshots")
    if at:
        args.extend(["--at", ",".join(str(float(value)) for value in at)])
    result = _cli(adapter, workspace, args, timeout=900)
    return {"success": result["success"], "report": result["data"],
            "returnCode": result["returnCode"], "stdout": result["stdout"], "stderr": result["stderr"]}


def media_operation(path: str, services: Any, operation: str, args: dict[str, Any]) -> dict[str, Any]:
    root, _project_doc = _project(path, services)
    workspace = _workspace(root, services)
    if not is_current_sync(workspace, _project_doc):
        synchronize(path, services=services)
    adapter = _adapter(services)
    if operation == "audio":
        file = str(args.get("file") or "").strip()
        if not file:
            raise ValueError("audio operation requires file.")
        file = str(resolve_path(file, services, allow_missing=False))
        command = ["audio", file, "--json"]
    elif operation == "transcribe":
        file = str(args.get("file") or "").strip()
        if not file:
            raise ValueError("transcribe operation requires file.")
        file = str(resolve_path(file, services, allow_missing=False))
        command = ["transcribe", file, "--dir", str(workspace), "--json"]
        for key, flag in (("language", "--language"), ("model", "--model"), ("to", "--to"), ("output", "--output")):
            if args.get(key):
                value = str(args[key])
                if key == "output":
                    value = str(resolve_path(value, services, allow_missing=True))
                command.extend([flag, value])
    elif operation == "normalize-audio":
        command = ["normalize-audio"]
        for key, flag in (("reference", "--reference"), ("target", "--target")):
            if args.get(key):
                command.extend([flag, str(resolve_path(str(args[key]), services, allow_missing=False))])
        if args.get("write"):
            command.append("--write")
        command.append("--json")
    elif operation == "media-treatment":
        command = ["media-treatment", "--project", str(workspace), "--json"]
        permitted = {"--capabilities", "--capability", "--all", "--file", "--selector",
                     "--selector-index", "--grading", "--apply", "--analyze", "--clear", "--dry-run"}
        extra = args.get("arguments") or []
        if not isinstance(extra, list) or any(not isinstance(item, str) for item in extra):
            raise ValueError("media-treatment arguments must be a list of strings.")
        index = 0
        while index < len(extra):
            flag = extra[index]
            if flag not in permitted:
                raise ValueError(f"Unsupported media-treatment flag: {flag}")
            command.append(flag)
            if flag in {"--capability", "--file", "--selector", "--selector-index", "--grading"}:
                index += 1
                if index >= len(extra):
                    raise ValueError(f"Missing value for {flag}")
                value = extra[index]
                if flag == "--file":
                    value = str(resolve_path(value, services, allow_missing=False))
                command.append(value)
            index += 1
    else:
        raise ValueError("Unsupported HyperFrames media operation.")
    return _cli(adapter, workspace, command, timeout=900)


def media_audit(path: str, services: Any = None) -> dict[str, Any]:
    root, project = _project(path, services)
    timeline = project.get("timeline") or {}
    assets = {str(item.get("asset_id")): item for item in project.get("assets", []) if isinstance(item, dict)}
    used = []
    counts: dict[str, int] = {}
    orphaned = []
    for clip in timeline.get("clips", []):
        asset_id = str(clip.get("asset_id") or "")
        counts[asset_id] = counts.get(asset_id, 0) + 1
        if asset_id not in assets:
            orphaned.append({"clipId": clip.get("clip_id"), "assetId": asset_id})
        else:
            used.append(asset_id)
    duplicate_paths: dict[str, list[str]] = {}
    for asset_id, asset in assets.items():
        raw = str(asset.get("path") or asset.get("relative_path") or "")
        if raw:
            duplicate_paths.setdefault(str(Path(raw).expanduser()).casefold(), []).append(asset_id)
    duplicates = [ids for ids in duplicate_paths.values() if len(ids) > 1]
    unused = sorted(set(assets) - set(used))
    ratios = []
    for asset_id, asset in assets.items():
        width, height = asset.get("width"), asset.get("height")
        if isinstance(width, (int, float)) and isinstance(height, (int, float)) and height:
            ratios.append({"assetId": asset_id, "width": width, "height": height,
                           "aspectRatio": round(float(width) / float(height), 5)})
    return {"projectRoot": str(root), "assetCount": len(assets), "clipCount": len(timeline.get("clips", [])),
            "usageCount": counts, "unusedAssets": unused, "duplicateSourcePaths": duplicates,
            "orphanedClipReferences": orphaned, "sourceDimensions": ratios,
            "frameSubjectInspected": False}


def _render_output_valid(path: Path, output_format: str) -> bool:
    if output_format == "png-sequence":
        return path.is_dir() and any(item.is_file() and item.suffix.lower() == ".png" for item in path.iterdir())
    if output_format == "hls":
        return path.is_dir() and any(item.is_file() and item.suffix.lower() == ".m3u8" for item in path.iterdir())
    return path.is_file() and path.stat().st_size > 0


def render(path: str, output: str, services: Any, jobs: JobManager,
           options: dict[str, Any]) -> dict[str, Any]:
    root, project_doc = _project(path, services)
    workspace = _workspace(root, services)
    if not is_current_sync(workspace, project_doc):
        synchronize(path, services=services)
    output_path = resolve_path(output, services, allow_missing=True)
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing render output: {output_path}")
    config = HyperFramesRenderConfig(
        format=str(options.get("format") or "mp4"),
        fps=float(options["fps"]) if options.get("fps") is not None else None,
        quality=str(options.get("quality") or "looks"),
        workers=int(options["workers"]) if options.get("workers") is not None else None,
        no_browser_gpu=bool(options.get("noBrowserGpu", False)),
    )
    config.validate()
    report = check(path, services)
    if not report.get("success"):
        raise RuntimeError(f"HyperFrames quality check command failed before rendering: {report}")
    if report.get("report") is not None and report["report"].get("ok") is False:
        raise RuntimeError(f"HyperFrames quality checks failed; fix findings before rendering: {report['report']}")
    adapter = _adapter(services)
    command = adapter.command(config.to_arguments(output_path))
    result = jobs.start_process(
        "hyperframes_render",
        command,
        cwd=str(workspace),
        env=adapter.process_environment(),
        timeout=None,
        verify=lambda code, _stdout, _stderr: code == 0 and _render_output_valid(output_path, config.format),
    )
    if result.get("jobId"):
        job = jobs.get(result["jobId"])
        if job:
            with job.lock:
                job.progress.update({"output": str(output_path), "outputFormat": config.format,
                                     "project": str(root), "projectRevision": revision_for(root, project_doc, services),
                                     "phase": "render", "verified": False})
    return {**result, "output": str(output_path), "project": str(root),
            "note": "A started process is not complete until render_status verifies the output file."}


def render_status(job_id: str, jobs: JobManager) -> dict[str, Any]:
    result = jobs.status(job_id)
    if result.get("success") is False:
        return result
    progress = result.get("progress") or {}
    output = progress.get("output")
    if result.get("state") == "completed":
        output_path = Path(output) if output else None
        output_format = str(progress.get("outputFormat") or "mp4")
        verified = bool(output_path and _render_output_valid(output_path, output_format))
        result["verified"] = verified
        if not verified:
            result["state"] = "failed"
            result["error"] = "Render process ended successfully but output artifact is missing or empty."
        elif output_path.is_file():
            result["outputBytes"] = output_path.stat().st_size
        else:
            result["outputFiles"] = sum(1 for item in output_path.rglob("*") if item.is_file())
    return result


def render_cancel(job_id: str, jobs: JobManager) -> dict[str, Any]:
    job = jobs.get(job_id)
    result = jobs.cancel(job_id)
    if job is not None and result.get("state") == "cancelled":
        output = (job.progress or {}).get("output")
        if output:
            target = Path(output)
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
    return result


def preview_start(path: str, services: Any, *, open_browser: bool = False,
                  port: int | None = None) -> dict[str, Any]:
    root, _project_doc = _project(path, services)
    workspace = _workspace(root, services)
    if not is_current_sync(workspace, _project_doc):
        synchronize(path, services=services)
    adapter = _adapter(services)
    args = ["preview", "--background", "--json", "--open" if open_browser else "--no-open"]
    if port is not None:
        if not 1024 <= int(port) <= 65535:
            raise ValueError("Preview port must be between 1024 and 65535.")
        args.extend(["--port", str(int(port))])
    result = _cli(adapter, workspace, args, timeout=180)
    if not result["success"] or (isinstance(result.get("data"), dict) and result["data"].get("ok") is False):
        raise RuntimeError(f"HyperFrames preview failed to start: {result['stderr'] or result['stdout'] or result.get('data')}")
    return {"success": True, "project": str(root), "session": result["data"] or result["stdout"],
            "browserOpened": bool(open_browser), "mode": "local-background-preview"}


def preview_status(path: str, services: Any) -> dict[str, Any]:
    root, _project_doc = _project(path, services)
    workspace = _workspace(root, services)
    adapter = _adapter(services)
    return _cli(adapter, workspace, ["preview", "--status", "--json"], timeout=60)


def preview_stop(path: str, services: Any) -> dict[str, Any]:
    root, _project_doc = _project(path, services)
    workspace = _workspace(root, services)
    adapter = _adapter(services)
    return _cli(adapter, workspace, ["preview", "--stop", "--json"], timeout=60)


def _project_revision(root: Path) -> str:
    import hashlib
    document_path = root / "hyperfame.project.json"
    return hashlib.sha256(document_path.read_bytes()).hexdigest() if document_path.is_file() else ""
