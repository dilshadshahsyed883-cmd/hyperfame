"""Dispatch for the 47 headless engine MCP tools.

HyperFrames, narration, GPU packaging and PowerShell reuse existing HyperFame
modules. Native Concat export/preview calls are delegated to the shared headless
backend supplied by the MCP foundation / C Builder integration.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
import threading
from typing import Any

from .context import project_context, revision_for, resolve_path, save_project_context
from .catalog import NATIVE_EXPORT_PREVIEW_TOOL_NAMES
from . import hyperframes
from .captions import create_captions
from .jobs import JobManager
from . import narration


class HeadlessEnginesError(RuntimeError):
    """A requested headless operation cannot safely be completed."""


class _Runtime:
    def __init__(self) -> None:
        self.jobs = JobManager()
        self.current_narration: dict[str, str] = {}
        self.current_gpu: dict[str, str] = {}
        self.current_preprocess: dict[str,str] = {}
        self.preprocess_jobs: dict[str,str] = {}
        self.preprocess_lock = threading.RLock()
        self.preview_sessions: dict[str, dict[str, Any]] = {}


def _get(services: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(services, dict) and name in services:
            return services[name]
        value = getattr(services, name, None)
        if value is not None:
            return value
    return default



def _last_json_line(output: str) -> dict[str, Any]:
    for line in reversed((output or "").splitlines()):
        try:
            value = json.loads(line.strip())
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            return value
    return {}


def _runtime(services: Any) -> _Runtime:
    if isinstance(services, dict):
        state = services.get("_headless_engines_runtime")
        if state is None:
            state = _Runtime()
            services["_headless_engines_runtime"] = state
        return state
    state = getattr(services, "_headless_engines_runtime", None)
    if state is None:
        state = _Runtime()
        setattr(services, "_headless_engines_runtime", state)
    return state



def shutdown_runtime(services: Any, *, wait_seconds: float = 8.0) -> dict[str, Any]:
    """Stop only preview sessions and jobs created by this MCP server instance."""
    runtime = _get(services, "_headless_engines_runtime")
    if runtime is None:
        return {"success": True, "stoppedJobs": 0, "stoppedPreviews": 0, "pendingJobs": []}

    stopped_previews = 0
    logger = _get(services, "logger")
    for project_path in list(runtime.preview_sessions):
        try:
            hyperframes.preview_stop(project_path, services)
            stopped_previews += 1
        except Exception:
            if logger is not None:
                logger.exception("Failed to stop MCP-owned HyperFrames preview for %s.", project_path)
        finally:
            runtime.preview_sessions.pop(project_path, None)

    jobs_result = runtime.jobs.shutdown(wait_seconds=wait_seconds)
    if logger is not None:
        logger.info(
            "Headless MCP shutdown: stopped_previews=%d stopped_jobs=%d pending_jobs=%d",
            stopped_previews,
            jobs_result.get("stoppedJobs", 0),
            len(jobs_result.get("pendingJobs", [])),
        )
    return {**jobs_result, "stoppedPreviews": stopped_previews}

def _project(path: str, services: Any = None):
    root, project, _revision = project_context(path, services)
    return root, project


def _revision(root: Path, project: dict[str, Any], services: Any = None) -> str:
    return revision_for(root, project, services)


def _authorize(services: Any, name: str, arguments: dict[str, Any]) -> None:
    authorize = _get(services, "authorize", "authorize_tool")
    if callable(authorize):
        result = authorize(name, arguments)
        if result is False or (isinstance(result, dict) and result.get("authorized") is False):
            raise PermissionError(f"Authorization denied for {name}.")


def _backend(services: Any) -> Any:
    value = _get(services, "headless_backend", "concat_backend", "native_backend",
                 "export_preview_backend", "renderer")
    if value is None:
        providers = _get(services, "providers", default={})
        if isinstance(providers, dict):
            if set(NATIVE_EXPORT_PREVIEW_TOOL_NAMES).issubset(providers):
                value = {name: providers[name] for name in NATIVE_EXPORT_PREVIEW_TOOL_NAMES}
            else:
                value = providers.get("export_preview") or providers.get("headless_export_preview")
    if value is None:
        raise HeadlessEnginesError(
            "The native export/preview provider is not configured. Inject a backend "
            "advertising all 11 export/preview capabilities through services.providers "
            "or services.headless_backend; no fallback renderer is created."
        )
    return value


def _backend_call(services: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    backend = _backend(services)
    if isinstance(backend, dict) and backend.get(name) is not None:
        provider = backend[name]
        if callable(provider):
            result = provider(arguments)
        else:
            method = next((getattr(provider, item, None) for item in ("call", "invoke", "execute", "run")
                           if callable(getattr(provider, item, None))), None)
            if method is None:
                raise HeadlessEnginesError(f"Native provider for {name} has no callable interface.")
            result = method(arguments)
        return result if isinstance(result, dict) else {"result": result}
    for method_name in ("call_tool", "invoke", "execute_tool", "call"):
        method = getattr(backend, method_name, None)
        if callable(method):
            result = method(name, arguments)
            return result if isinstance(result, dict) else {"result": result}
    method = getattr(backend, name, None)
    if callable(method):
        result = method(arguments)
        return result if isinstance(result, dict) else {"result": result}
    if callable(backend):
        result = backend(name, arguments)
        return result if isinstance(result, dict) else {"result": result}
    raise HeadlessEnginesError(f"Native backend does not implement tool {name}.")


def _verify_output_status(result: dict[str, Any]) -> dict[str, Any]:
    state = str(result.get("state") or result.get("status") or "").lower()
    if state not in {"done", "completed", "success", "succeeded"} and not (
        not state and result.get("success") is True
    ):
        return result
    if result.get("verified") is True or result.get("outputVerified") is True:
        result["verified"] = True
        return result
    output = result.get("output") or result.get("outputPath") or result.get("output_path") or result.get("file") or result.get("file_path")
    if output:
        target = Path(str(output)).expanduser()
        if target.is_file() and target.stat().st_size > 0:
            result["verified"] = True
            result["outputBytes"] = target.stat().st_size
            return result
    result["verified"] = False
    result["state"] = "verifying"
    result["verificationNote"] = "Backend reports completion, but no non-empty output artifact has been verified."
    return result


def _preview_status_verified(result: dict[str, Any]) -> dict[str, Any]:
    state = str(result.get("state") or result.get("status") or "").lower()
    if state not in {"done", "completed", "success", "succeeded", "complete"} and not (
        not state and result.get("success") is True
    ):
        return result
    if result.get("verified") is True:
        return result
    content = result.get("content") or []
    image_count = sum(
        1 for block in content
        if isinstance(block, dict) and block.get("type") == "image"
    )
    selected = int(result.get("selectedCount") or result.get("totalFrames") or 0)
    completed = int(
        result.get("selectedCompletedCount")
        or result.get("completedCount")
        or 0
    )
    failed = int(result.get("selectedFailedCount") or result.get("failedCount") or 0)
    complete = result.get("complete") is True or result.get("batchComplete") is True
    if selected > 0 and completed >= selected and failed == 0:
        result["verified"] = True
        result["verifiedFrameCount"] = completed
        return result
    if image_count and (complete or (selected > 0 and image_count >= selected)):
        result["verified"] = True
        result["verifiedFrameCount"] = image_count
        return result
    frames = result.get("frames") or result.get("results") or result.get("framePaths") or result.get("paths") or []
    if frames and isinstance(frames, list):
        paths = []
        for frame in frames:
            if isinstance(frame, str):
                paths.append(Path(frame).expanduser())
            elif isinstance(frame, dict):
                value = (frame.get("path") or frame.get("file") or frame.get("framePath")
                         or frame.get("frame_path") or frame.get("imagePath") or frame.get("file_path"))
                if value:
                    paths.append(Path(str(value)).expanduser())
        if paths and all(path.is_file() and path.stat().st_size > 0 for path in paths):
            result["verified"] = True
            result["verifiedFrameCount"] = len(paths)
            return result
    result["verified"] = False
    result["state"] = "verifying"
    result["verificationNote"] = "Preview job completion is not confirmed until its frame artifacts are available."
    return result


def _powershell_execute(args: dict[str, Any], services: Any, runtime: _Runtime) -> dict[str, Any]:
    if args.get("confirm") is not True:
        raise PermissionError("powershell_execute requires explicit confirm:true.")
    _authorize(services, "powershell_execute", args)
    command = str(args.get("command") or "")
    if not command.strip():
        raise ValueError("PowerShell command cannot be empty.")
    timeout = int(args.get("timeoutSeconds", 45))
    if not 1 <= timeout <= 300:
        raise ValueError("timeoutSeconds must be between 1 and 300.")
    from hyperfame.modules.ai_video_studio.powershell_mcp import server as powershell_server
    executable = powershell_server.POWERSHELL
    if not executable or (os.name != "nt" and not __import__("shutil").which(executable)):
        raise RuntimeError("The existing PowerShell MCP runtime is available only when PowerShell is installed.")
    powershell_server._audit("powershell_execute", {"command_characters": len(command), "timeout": timeout})
    wrapped = "$ErrorActionPreference = 'Stop';\n" + command
    result = runtime.jobs.start_process(
        "powershell_execute",
        [executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", wrapped],
        cwd=str(Path.home()),
        timeout=float(timeout),
    )
    return {**result, "timeoutSeconds": timeout, "audit": "existing PowerShell MCP audit log"}


def _gpu_prepare(args: dict[str, Any], services: Any, runtime: _Runtime) -> dict[str, Any]:
    root, project = _project(str(args["path"]), services)
    if args.get("confirm") is not True:
        raise PermissionError("Explicit confirm:true is required before preparing a GPU package.")
    current = _revision(root, project, services)
    if args.get("expectedRevision") != current:
        raise RuntimeError("Project revision changed; reread the project before preparing its GPU ZIP.")
    save_project_context(args["path"], root, project, services)
    root, project = _project(str(args["path"]), services)
    try:
        destination = resolve_path(root.parent / f"{root.name}.zip", services, allow_missing=True)
    except Exception:
        destination = resolve_path(root / ".hyperfame" / "gpu-packages" / f"{root.name}.zip",
                                  services, allow_missing=True)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"GPU package already exists: {destination}")
    desktop_root = Path(__file__).resolve().parents[4]
    command = [
        sys.executable, "-m", "hyperfame.modules.headless_engines.gpu_zip_worker",
        "--project", str(root), "--output", str(destination),
    ]

    def verify(code: int, stdout: str, _stderr: str) -> bool:
        result = _last_json_line(stdout)
        output = Path(str(result.get("path") or destination)).expanduser()
        return code == 0 and result.get("round_trip_verified") is True and output.is_file() and output.stat().st_size > 0

    worker_env = os.environ.copy()
    source_root = desktop_root / "src"
    if source_root.is_dir():
        worker_env["PYTHONPATH"] = os.pathsep.join(
            item for item in (str(source_root), worker_env.get("PYTHONPATH", "")) if item
        )
    job = runtime.jobs.start_process(
        "gpu_zip_prepare", command, cwd=str(desktop_root), env=worker_env, timeout=1800,
        verify=verify,
        progress={"output": str(destination), "project": str(root),
                  "phase": "package", "archiveFormat": "Scene Builder GPU Worker ZIP v1"},
    )
    runtime.current_gpu[str(root)] = job["jobId"]
    return {**job, "output": str(destination), "archiveFormat": "Scene Builder GPU Worker ZIP v1",
            "remoteRenderStarted": False}


def _narration_transcribe(args: dict[str, Any], runtime: _Runtime, services: Any) -> dict[str, Any]:
    root, project = _project(str(args["path"]), services)
    clip_id = str(args["sourceClipId"])
    cached = narration._existing(root, clip_id, _get(services, "workspace"))
    if cached:
        return {"success": True, "state": "completed", "sourceClipId": clip_id,
                "reused": True, "transcriptPath": str(cached[0]),
                "cueCount": len(cached[1]["segments"]), "wordCount": len(cached[1]["words"])}
    if args.get("confirmUpload") is not True:
        return {"success": True, "state": "needs_upload_confirmation",
                "sourceClipId": clip_id, "reused": False}
    def work(cancel_event, progress):
        progress(sourceClipId=clip_id, phase="transcribing")
        return narration.transcribe_clip(root, project, clip_id,
                                         confirm_upload=True, cancel_event=cancel_event,
                                         workspace_service=_get(services, "workspace"))
    started = runtime.jobs.start_callable("narration_transcribe", work)
    runtime.current_narration[str(root)] = started.get("jobId", "")
    return {**started, "sourceClipId": clip_id, "reused": False}


def _narration_sections(args: dict[str, Any], runtime: _Runtime, services: Any) -> dict[str, Any]:
    root, project = _project(str(args["path"]), services)
    if args.get("confirmUpload") is not True:
        raise PermissionError("narration_sections requires confirmUpload:true for any missing local transcript.")
    current = _revision(root, project, services)
    if args.get("expectedRevision") and args["expectedRevision"] != current:
        raise RuntimeError("Project revision changed; reread narration sources.")
    clip_ids = narration.narration_clip_ids(project)
    if not clip_ids:
        raise ValueError("No audio clip is explicitly identified as narration. Use a narration track or set clip properties.role='narration'.")
    mode = str(args.get("mode") or "generate")
    def work(cancel_event, progress):
        results = []
        for index, clip_id in enumerate(clip_ids, 1):
            if cancel_event.is_set():
                raise InterruptedError("Narration queue cancellation requested.")
            progress(done=index - 1, total=len(clip_ids), sourceClipId=clip_id, phase="transcribing")
            results.append(narration.transcribe_clip(root, project, clip_id,
                                                     confirm_upload=True, cancel_event=cancel_event,
                                                     workspace_service=_get(services, "workspace")))
            progress(done=index, total=len(clip_ids), sourceClipId=clip_id, phase="completed")
        return {"mode": mode, "sourcesRequested": len(clip_ids), "sources": results}
    started = runtime.jobs.start_callable("narration_sections", work)
    runtime.current_narration[str(root)] = started.get("jobId", "")
    return {**started, "sourceCount": len(clip_ids), "mode": mode}


def _backend_dispatch(name: str, args: dict[str, Any], services: Any) -> dict[str, Any]:
    args = dict(args)
    if args.get("path"):
        root, _project_doc = _project(str(args["path"]), services)
        args["path"] = str(root)
    for key in ("output", "outputPath"):
        if args.get(key):
            args[key] = str(resolve_path(str(args[key]), services, allow_missing=True))
    for key in ("paths", "files"):
        if isinstance(args.get(key), list):
            args[key] = [str(resolve_path(str(item), services, allow_missing=False)) for item in args[key]]
    result = _backend_call(services, name, args)
    if name == "export_wait":
        return _verify_output_status(result)
    if name in {"export_status", "preview_frame"}:
        return _verify_output_status(result)
    if name in {"preview_frames_status", "preview_frames", "media_visual_previews"}:
        return _preview_status_verified(result)
    if name in {"export_cancel", "preview_frames_cancel"}:
        state = str(result.get("state") or result.get("status") or "").lower()
        result["cancellationConfirmed"] = state in {"cancelled", "canceled", "stopped", "terminated"} or result.get("cancelled") is True
    if name in {"export_start", "preview_frames_start", "preview_frames_resume"}:
        job_id = result.get("job") or result.get("jobId") or result.get("job_id") or result.get("id")
        if not job_id:
            raise HeadlessEnginesError(f"{name} did not return a job identifier.")
        result.setdefault("job", str(job_id))
    return result


def dispatch(name: str, arguments: dict[str, Any], services: Any) -> dict[str, Any]:
    """Execute one registered tool and return structured data or a structured error."""
    args = dict(arguments or {})
    runtime = _runtime(services)
    try:
        if name in {"preprocess_start", "preprocess_status", "preprocess_cancel"}:
            from . import preprocess
            if name == "preprocess_start":
                _authorize(services, name, args)
                return preprocess.start(args, services, runtime)
            return preprocess.status(args, services, runtime, cancel=name=="preprocess_cancel")
        if name == "hyperframes_doctor":
            return hyperframes.doctor(services)
        if name == "hyperframes_project":
            return hyperframes.synchronize(str(args["path"]), bool(args.get("transparentOverlay", True)), services)
        if name == "hyperframes_context":
            return hyperframes.context(str(args["path"]), services)
        if name == "hyperframes_prepare_sources":
            return hyperframes.prepare_sources(str(args["path"]), str(args["expectedRevision"]), args.get("sourceClipIds"), services)
        if name == "hyperframes_catalog":
            return hyperframes.catalog(services, args.get("query"), args.get("type"), args.get("tag"))
        if name == "hyperframes_add":
            return hyperframes.add(str(args["path"]), str(args["name"]), services, bool(args.get("noClipboard", True)))
        if name == "hyperframes_compose":
            return hyperframes.compose(
                str(args["path"]), str(args["compositionId"]), str(args["html"]),
                css=str(args.get("css") or ""), javascript=str(args.get("javascript") or ""),
                start=float(args.get("start", 0)), duration=float(args["duration"]) if args.get("duration") is not None else None,
                replace_existing=bool(args.get("replaceExisting", False)), services=services,
            )
        if name == "hyperframes_motion_assert":
            root, _project_doc = _project(str(args["path"]), services)
            workspace = hyperframes._workspace(root, services)
            if not (workspace / "index.html").is_file():
                hyperframes.synchronize(str(args["path"]), services=services)
            return hyperframes.motion_assert(str(args["path"]), args["assertions"], bool(args.get("replaceExisting", False)), args.get("duration"), services)
        if name == "hyperframes_check":
            return hyperframes.check(str(args["path"]), services, at=args.get("at"),
                                     strict=bool(args.get("strict", False)), snapshots=bool(args.get("snapshots", False)))
        if name == "hyperframes_media":
            return hyperframes.media_operation(str(args["path"]), services, str(args["operation"]), args)
        if name == "hyperframes_captions":
            return create_captions(
                str(args["path"]), str(args["transcript"]),
                composition_id=str(args.get("compositionId") or "hyperfame-captions"),
                style=str(args.get("style") or "karaoke"),
                words_per_group=int(args.get("wordsPerGroup", 4)),
                font_size=float(args.get("fontSize", 54)),
                bottom_margin=float(args.get("bottomMargin", 90)),
                start=float(args.get("start", 0)),
                replace_existing=bool(args.get("replaceExisting", False)),
                source_clip_id=args.get("sourceClipId"),
                services=services,
            )
        if name == "hyperframes_media_audit":
            return hyperframes.media_audit(str(args["path"]), services)
        if name == "hyperframes_render":
            return hyperframes.render(str(args["path"]), str(args["output"]), services, runtime.jobs, args)
        if name == "hyperframes_render_status":
            return hyperframes.render_status(str(args["jobId"]), runtime.jobs)
        if name == "hyperframes_render_cancel":
            return hyperframes.render_cancel(str(args["jobId"]), runtime.jobs)
        if name == "hyperframes_preview_start":
            result = hyperframes.preview_start(str(args["path"]), services,
                                               open_browser=bool(args.get("open", False)),
                                               port=int(args["port"]) if args.get("port") is not None else None)
            root, _ = _project(str(args["path"]), services)
            session_data = result.get("session")
            nested_session = session_data.get("session") if isinstance(session_data, dict) else None
            session_id = (
                (session_data.get("sessionId") or session_data.get("id"))
                if isinstance(session_data, dict) else None
            ) or (
                (nested_session.get("sessionId") or nested_session.get("id"))
                if isinstance(nested_session, dict) else None
            )
            result["sessionId"] = session_id
            runtime.preview_sessions[str(root)] = {"started": True, "session": session_data, "sessionId": session_id}
            return result
        if name == "hyperframes_preview_status":
            root, _ = _project(str(args["path"]), services)
            owned = runtime.preview_sessions.get(str(root))
            if owned is None:
                raise HeadlessEnginesError("No HyperFrames preview session was started through this MCP process for this project.")
            status = hyperframes.preview_status(str(args["path"]), services)
            data = status.get("data") if isinstance(status, dict) else None
            nested = data.get("session") if isinstance(data, dict) else None
            actual_id = (
                (data.get("sessionId") or data.get("id")) if isinstance(data, dict) else None
            ) or (
                (nested.get("sessionId") or nested.get("id")) if isinstance(nested, dict) else None
            )
            if owned.get("sessionId") and actual_id and actual_id != owned["sessionId"]:
                raise PermissionError("The reported preview session does not match the MCP-owned session.")
            return status
        if name == "hyperframes_preview_stop":
            root, _ = _project(str(args["path"]), services)
            session = runtime.preview_sessions.get(str(root))
            if session is None:
                raise HeadlessEnginesError("No HyperFrames preview session owned by this MCP process for this project.")
            if args.get("sessionId") and session.get("sessionId") and args["sessionId"] != session["sessionId"]:
                raise PermissionError("sessionId does not match the preview owned by this MCP process.")
            result = hyperframes.preview_stop(str(args["path"]), services)
            runtime.preview_sessions.pop(str(root), None)
            return {**result, "sessionId": session.get("sessionId"), "sessionStopped": True}

        if name == "narration_transcribe":
            return _narration_transcribe(args, runtime, services)
        if name == "narration_sections":
            return _narration_sections(args, runtime, services)
        if name == "narration_status":
            root, _ = _project(str(args["path"]), services)
            job_id = str(args.get("jobId") or runtime.current_narration.get(str(root), ""))
            if not job_id:
                return {"success": True, "state": "idle", "project": str(root)}
            return runtime.jobs.status(job_id)
        if name == "narration_read":
            root, _ = _project(str(args["path"]), services)
            return narration.read_transcript(root, str(args["sourceClipId"]),
                                             offset=int(args.get("offset", 0)),
                                             limit=int(args.get("limit", 100)),
                                             include_words=bool(args.get("includeWords", False)),
                                             workspace_service=_get(services, "workspace"))
        if name == "narration_normalization_preview":
            root, project = _project(str(args["path"]), services)
            return narration.normalization_preview(root, project, str(args["sourceClipId"]), args.get("filename"), workspace_service=_get(services, "workspace"))
        if name == "narration_import":
            if args.get("confirmImport") is not True:
                raise PermissionError("narration_import requires confirmImport:true.")
            root, project = _project(str(args["path"]), services)
            if not args.get("filename"):
                raise ValueError("filename is required for narration_import.")
            return narration.import_transcript(root, project, str(args["sourceClipId"]), str(args["filename"]), workspace_service=_get(services, "workspace"))
        if name == "narration_export":
            if args.get("confirmExport") is not True:
                raise PermissionError("narration_export requires confirmExport:true.")
            root, _project_doc = _project(str(args["path"]), services)
            return narration.export_transcript(root, str(args["sourceClipId"]), args.get("output"), workspace_service=_get(services, "workspace"), format=args.get("format"))
        if name == "narration_cancel":
            root, _ = _project(str(args["path"]), services)
            job_id = str(args.get("jobId") or runtime.current_narration.get(str(root), ""))
            if not job_id:
                return {"success": True, "state": "idle"}
            return runtime.jobs.cancel(job_id)
        if name == "narration_sync_plan":
            root, project = _project(str(args["path"]), services)
            tolerance = float(args.get("maxAlignmentSeconds", 0.75))
            if tolerance < 0:
                raise ValueError("maxAlignmentSeconds must be non-negative.")
            return narration.sync_plan(root, project, str(args["sourceClipId"]),
                                       args.get("visualTrackId"), tolerance,
                                       workspace_service=_get(services, "workspace"),
                                       revision=_revision(root, project, services))

        if name == "gpu_zip_prepare":
            return _gpu_prepare(args, services, runtime)
        if name == "gpu_zip_status":
            root, _ = _project(str(args["path"]), services)
            job_id = str(args.get("jobId") or runtime.current_gpu.get(str(root), ""))
            if not job_id:
                return {"success": True, "state": "idle", "project": str(root), "remoteRenderStarted": False}
            snapshot = runtime.jobs.status(job_id)
            payload = _last_json_line(snapshot.get("stdout", ""))
            if payload:
                snapshot["result"] = payload
            if snapshot.get("state") == "failed":
                output = (snapshot.get("progress") or {}).get("output")
                if output and Path(str(output)).is_file() and not payload.get("round_trip_verified"):
                    Path(str(output)).unlink(missing_ok=True)
                    snapshot["partialOutputRemoved"] = True
            return {**snapshot, "remoteRenderStarted": False}
        if name == "gpu_zip_cancel":
            root, _ = _project(str(args["path"]), services)
            job_id = str(args.get("jobId") or runtime.current_gpu.get(str(root), ""))
            if not job_id:
                return {"success": True, "state": "idle", "remoteRenderStarted": False}
            snapshot = runtime.jobs.cancel(job_id)
            removed = False
            if snapshot.get("state") == "cancelled":
                output = (snapshot.get("progress") or {}).get("output")
                if output:
                    target = Path(str(output))
                    if target.is_file():
                        target.unlink(missing_ok=True)
                        removed = True
            return {**snapshot, "partialOutputRemoved": removed, "remoteRenderStarted": False}

        if name == "powershell_execute":
            return _powershell_execute(args, services, runtime)
        if name == "powershell_status":
            return runtime.jobs.status(str(args["jobId"]))
        if name == "powershell_stop":
            return runtime.jobs.cancel(str(args["jobId"]))

        if name in {"export_start", "export_status", "export_wait", "export_cancel",
                    "preview_frame", "preview_frames", "media_visual_previews",
                    "preview_frames_start", "preview_frames_status",
                    "preview_frames_cancel", "preview_frames_resume"}:
            return _backend_dispatch(name, args, services)

        raise ValueError(f"Unknown headless engine tool: {name}")
    except Exception as exc:
        try:
            from hyperfame.modules.headless_mcp.services import HeadlessMCPError
        except ImportError:
            return {"success": False, "error": str(exc), "tool": name}
        if isinstance(exc, HeadlessMCPError):
            raise
        if isinstance(exc, PermissionError):
            code = "refused"
        elif isinstance(exc, FileNotFoundError):
            code = "not_found"
        elif isinstance(exc, FileExistsError):
            code = "conflict"
        elif isinstance(exc, ValueError):
            code = "invalid_arguments"
        else:
            code = "internal_error"
        raise HeadlessMCPError(code, str(exc)) from exc

