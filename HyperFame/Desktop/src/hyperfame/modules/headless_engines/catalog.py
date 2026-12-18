"""Headless-only MCP catalogue for HyperFrames, narration, GPU packaging and jobs.

The three Live-only Scene Builder HyperFrames tools are intentionally excluded.
This module is metadata-only and has no GUI or MCP-server dependency.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def _object(required: tuple[str, ...] = (), properties: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties or {},
        "required": list(required),
        "additionalProperties": False,
    }


S = {"type": "string"}
N = {"type": "number"}
B = {"type": "boolean"}
I = {"type": "integer"}
ARR = {"type": "array"}
PATH = {"type": "string", "minLength": 1, "maxLength": 4096}
REVISION = {"type": "string", "minLength": 1, "maxLength": 128}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    category: str
    read_only: bool = False
    idempotent: bool = False
    headless_only: bool = True


P = {
    "path": PATH,
    "expectedRevision": REVISION,
    "confirm": {"type": "boolean", "const": True},
    "confirmUpload": {"type": "boolean", "const": True},
    "confirmImport": {"type": "boolean", "const": True},
    "confirmExport": {"type": "boolean", "const": True},
    "sourceClipId": {"type": "string", "minLength": 1, "maxLength": 128},
    "jobId": {"type": "string", "minLength": 1, "maxLength": 128},
    "sessionId": {"type": "string", "minLength": 1, "maxLength": 128},
}

TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec("preprocess_start", "Start a project-bound native preprocessing job: inventory, image search/finish, Edge TTS/transcription, local supporting/B-roll clips or authorized YouTube media. Requires the current revision and explicit confirmation for writes or uploads. Poll preprocess_status.", _object(("path","expectedRevision","operation"), {"path":PATH,"expectedRevision":REVISION,"operation":{"type":"string","enum":["inventory","image_search","image_finish","edge_tts","edge_transcribe","supporting_clips","b_roll","youtube_download"]},"options":{"type":"object"}, "confirm":B,"confirmUpload":B,"authorizedMedia":B}), "preprocess"),
    ToolSpec("preprocess_status", "Read progress and results of a preprocessing job belonging to the specified project.", _object(("path","jobId"), {"path":PATH,"jobId":P["jobId"]}), "preprocess", True, True),
    ToolSpec("preprocess_cancel", "Request cooperative cancellation of the specified project-bound preprocessing job.", _object(("path","jobId"), {"path":PATH,"jobId":P["jobId"]}), "preprocess"),
    ToolSpec("hyperframes_doctor", "Check the official HyperFrames CLI, Node.js, FFmpeg, FFprobe and browser readiness. Uses the existing optional HyperFrames integration; it does not start another MCP server.", _object(), "hyperframes", True, True),
    ToolSpec("hyperframes_project", "Create or synchronize the official HyperFrames workspace inside a HyperFame project. Preserves existing compositions and can make the root transparent for overlays.", _object(("path",), {"path": PATH, "transparentOverlay": B}), "hyperframes"),
    ToolSpec("hyperframes_context", "Read the native project, active timeline, tracks, clips, source media and a stable revision token for headless composition planning.", _object(("path",), {"path": PATH}), "hyperframes", True, True),
    ToolSpec("hyperframes_prepare_sources", "Stage selected timeline source media under the HyperFrames workspace using hard links when possible and portable copies otherwise. Never moves or edits originals.", _object(("path", "expectedRevision"), {"path": PATH, "expectedRevision": REVISION, "sourceClipIds": ARR}), "hyperframes"),
    ToolSpec("hyperframes_catalog", "Search the official HyperFrames registry for blocks and components. Results come from the installed CLI version.", _object(properties={"query": S, "type": {"type": "string", "enum": ["block", "component"]}, "tag": S}), "hyperframes", True, True),
    ToolSpec("hyperframes_add", "Install an exact official HyperFrames registry item into the project using the upstream CLI. No custom block implementation is substituted.", _object(("path", "name"), {"path": PATH, "name": S, "noClipboard": B}), "hyperframes"),
    ToolSpec("hyperframes_compose", "Write and mount an editable HTML/CSS/JavaScript nested composition using HyperFrames data-composition-src. Existing files are protected unless replacement is explicitly approved.", _object(("path", "compositionId", "html"), {"path": PATH, "compositionId": S, "html": S, "css": S, "javascript": S, "start": N, "duration": N, "replaceExisting": B}), "hyperframes"),
    ToolSpec("hyperframes_motion_assert", "Write the project-level index.motion.json assertions consumed by the official HyperFrames check command.", _object(("path", "assertions"), {"path": PATH, "assertions": ARR, "duration": N, "replaceExisting": B}), "hyperframes"),
    ToolSpec("hyperframes_check", "Run the official HyperFrames browser, layout, motion, contrast, audio and runtime checks. A non-zero CLI exit is returned with its structured findings.", _object(("path",), {"path": PATH, "at": ARR, "strict": B, "snapshots": B}), "hyperframes", True, True),
    ToolSpec("hyperframes_media", "Run an allowlisted local HyperFrames media operation: audio analysis, local transcription, audio normalization or media treatment. No hosted generation is started.", _object(("path", "operation"), {"path": PATH, "operation": {"type": "string", "enum": ["audio", "transcribe", "normalize-audio", "media-treatment"]}, "file": S, "arguments": ARR, "to": S, "output": S, "language": S, "model": S, "write": B}), "hyperframes"),
    ToolSpec("hyperframes_captions", "Create an editable timed caption composition from a project-local JSON, SRT or VTT transcript. Supplied word timings are preserved; subtitle-only word timings are estimated and reported.", _object(("path", "transcript"), {"path": PATH, "transcript": S, "compositionId": S, "sourceClipId": S, "style": {"type": "string", "enum": ["clean", "highlighted", "karaoke", "editorial"]}, "wordsPerGroup": I, "fontSize": N, "bottomMargin": N, "start": N, "replaceExisting": B}), "hyperframes"),
    ToolSpec("hyperframes_media_audit", "Audit project media metadata, clip usage, repeated and duplicate sources, unused assets, aspect-ratio mismatches and orphaned clip references. Does not infer visual subject matter.", _object(("path",), {"path": PATH}), "hyperframes", True, True),
    ToolSpec("hyperframes_render_status", "Read a render job owned by this MCP process, including state, progress, logs, pinned project revision and verified output availability.", _object(("jobId",), {"jobId": P["jobId"]}), "hyperframes", True, True),
    ToolSpec("hyperframes_render_cancel", "Cancel a render job owned by this MCP process and wait for its process tree to stop. Incomplete output is removed.", _object(("jobId",), {"jobId": P["jobId"]}), "hyperframes"),
    ToolSpec("hyperframes_preview_start", "Start or reuse the official local HyperFrames Studio preview. Browser opening is opt-in; this is a local preview, not publishing.", _object(("path",), {"path": PATH, "open": B, "port": I}), "hyperframes"),
    ToolSpec("hyperframes_preview_status", "Read the exact state and URLs for a local preview session started through this MCP process.", _object(("path",), {"path": PATH}), "hyperframes", True, True),
    ToolSpec("hyperframes_preview_stop", "Stop only the local HyperFrames preview associated with the supplied project/session; unrelated preview sessions are not targeted.", _object(("path",), {"path": PATH, "sessionId": S}), "hyperframes"),
    ToolSpec("hyperframes_render", "Run official HyperFrames checks, then start a local upstream render job. Completion is reported only after the process succeeds and the output is verified.", _object(("path", "output"), {"path": PATH, "output": PATH, "format": S, "fps": N, "quality": S, "workers": I, "noBrowserGpu": B}), "hyperframes"),
    ToolSpec("narration_sections", "Process identified narration clips in a project queue. Reuse exact local transcripts first; missing audio is uploaded to Groq only with confirmUpload:true. Poll narration_status; narration_cancel requests cooperative cancellation.", _object(("path", "confirmUpload"), {"path": PATH, "confirmUpload": P["confirmUpload"], "mode": {"type": "string", "enum": ["generate", "retry_failed"]}, "expectedRevision": REVISION}), "narration"),
    ToolSpec("narration_transcribe", "Reuse a matching local transcript or transcribe the exact narration source clip with the configured Groq provider. Sending audio to Groq requires confirmUpload:true.", _object(("path", "sourceClipId"), {"path": PATH, "sourceClipId": P["sourceClipId"], "confirmUpload": B, "applyCaptions": B, "expectedRevision": REVISION}), "narration"),
    ToolSpec("narration_status", "Read narration queue/job state, source clip, error details and transcript availability without contacting the transcription provider.", _object(("path",), {"path": PATH, "jobId": P["jobId"]}), "narration", True, True),
    ToolSpec("narration_read", "Read a bounded page of validated timestamped narration cues. includeWords:true returns original word-level timing when available.", _object(("path", "sourceClipId"), {"path": PATH, "sourceClipId": P["sourceClipId"], "offset": I, "limit": I, "includeWords": B}), "narration", True, True),
    ToolSpec("narration_normalization_preview", "Preview transcript normalization in memory against the selected source clip duration. Does not write, import, create captions or upload audio.", _object(("path", "sourceClipId"), {"path": PATH, "sourceClipId": P["sourceClipId"], "filename": S}), "narration", True, True),
    ToolSpec("narration_import", "Import and normalize a project-local transcript for an exact source clip. Requires confirmImport:true; preserves supplied word timing and never rewrites the source file.", _object(("path", "sourceClipId", "confirmImport", "filename"), {"path": PATH, "sourceClipId": P["sourceClipId"], "confirmImport": P["confirmImport"], "filename": PATH, "applyCaptions": B, "presetId": S}), "narration"),
    ToolSpec("narration_export", "Export the validated local transcript to a new project-local JSON, SRT or WebVTT file. Requires confirmExport:true and never overwrites an existing file.", _object(("path", "sourceClipId", "confirmExport"), {"path": PATH, "sourceClipId": P["sourceClipId"], "confirmExport": P["confirmExport"], "output": S, "format": {"type": "string", "enum": ["json", "srt", "vtt"]}}), "narration"),
    ToolSpec("narration_cancel", "Request cooperative cancellation of the active narration queue/transcription job. Does not cancel exports or GPU rendering.", _object(("path",), {"path": PATH, "jobId": P["jobId"]}), "narration"),
    ToolSpec("narration_sync_plan", "Build a read-only plan aligning verified narration cue timestamps to nearby visual clip intervals. No timeline edits are applied.", _object(("path", "sourceClipId"), {"path": PATH, "sourceClipId": P["sourceClipId"], "visualTrackId": S, "maxAlignmentSeconds": N}), "narration", True, True),
    ToolSpec("gpu_zip_prepare", "Save and prepare a local GPU-worker ZIP using HyperFame's existing original-format bundle adapter. Requires confirm:true and expectedRevision. Never uploads or starts a remote render.", _object(("path", "confirm", "expectedRevision"), {"path": PATH, "confirm": P["confirm"], "expectedRevision": REVISION}), "gpu"),
    ToolSpec("gpu_zip_status", "Read local GPU ZIP preparation progress, completion, verified archive path, bytes or error. Does not query or start a remote worker job.", _object(("path",), {"path": PATH, "jobId": P["jobId"]}), "gpu", True, True),
    ToolSpec("gpu_zip_cancel", "Request cancellation of local GPU ZIP preparation. The original packer is not modified; if it cannot be interrupted mid-call, the completed partial result is discarded after the packer returns.", _object(("path",), {"path": PATH, "jobId": P["jobId"]}), "gpu"),
    ToolSpec("powershell_execute", "Start a PowerShell command asynchronously through the existing PowerShell MCP runtime. Requires confirm:true and any host authorization callback; execution uses the current Windows user's permissions and is audited.", _object(("command", "confirm"), {"command": S, "confirm": P["confirm"], "timeoutSeconds": I}), "powershell"),
    ToolSpec("powershell_status", "Read the output, exit code and state of a PowerShell execution started by this MCP process.", _object(("jobId",), {"jobId": P["jobId"]}), "powershell", True, True),
    ToolSpec("powershell_stop", "Stop the exact PowerShell process tree for a running job started by this MCP process.", _object(("jobId",), {"jobId": P["jobId"]}), "powershell"),
    ToolSpec("export_start", "Start native headless export through the existing HyperFame/Concat export service. Returns a job ID; poll export_status or export_wait.", _object(("path", "output"), {"path": PATH, "output": PATH, "crf": I, "preset": S, "width": I, "height": I, "rateNum": I, "rateDen": I, "codec": S, "tenBit": B, "colorRange": S, "hdr": B}), "export"),
    ToolSpec("export_status", "Read native export state and progress. A done state is returned as verified only after the output artifact is confirmed.", _object(("job",), {"job": S, "path": PATH}), "export", True, True),
    ToolSpec("export_wait", "Wait up to timeoutSeconds for a native export to end. Returns the same verified status as export_status; if still running, poll again.", _object(("job",), {"job": S, "path": PATH, "timeoutSeconds": I}), "export", True, True),
    ToolSpec("export_cancel", "Cancel a running native export through the existing backend. The export is not considered cancelled until the backend confirms it.", _object(("job",), {"job": S, "path": PATH}), "export"),
    ToolSpec("preview_frame", "Render one true composited native timeline frame at the requested time, through the existing headless renderer.", _object(("path", "time"), {"path": PATH, "time": N, "width": I, "height": I, "output": S}), "preview", True, True),
    ToolSpec("preview_frames", "Render an ordered, bounded batch of true composited frames from one immutable native project snapshot.", _object(("path", "times"), {"path": PATH, "times": ARR, "batchLimit": I, "concurrency": I, "width": I, "height": I}), "preview", True, True),
    ToolSpec("media_visual_previews", "Generate read-only visual previews/contact sheets for exact source media paths without opening or changing the project.", _object(("paths",), {"paths": ARR, "maxFrames": I}), "preview", True, True),
    ToolSpec("preview_frames_start", "Start a revision-pinned asynchronous native preview batch and return its stable job ID immediately.", _object(("path", "times"), {"path": PATH, "times": ARR, "batchLimit": I, "concurrency": I, "width": I, "height": I}), "preview"),
    ToolSpec("preview_frames_status", "Read native preview job state, progress, partial frames, retry IDs and retained PNG results.", _object(("job",), {"job": S, "path": PATH, "includeFrames": B, "afterIndex": I}), "preview", True, True),
    ToolSpec("preview_frames_cancel", "Cancel a running native preview batch while retaining frames already completed.", _object(("job",), {"job": S, "path": PATH}), "preview"),
    ToolSpec("preview_frames_resume", "Resume a retained preview batch in failed, pending or all mode. The backend must reject stale project revisions.", _object(("sourceJob", "mode"), {"sourceJob": S, "mode": {"type": "string", "enum": ["failed", "pending", "all"]}, "path": PATH}), "preview"),
)


TOOL_BY_NAME = {tool.name: tool for tool in TOOLS}
TOOL_NAMES = tuple(tool.name for tool in TOOLS)
NATIVE_EXPORT_PREVIEW_TOOL_NAMES = (
    "export_start", "export_status", "export_wait", "export_cancel",
    "preview_frame", "preview_frames", "media_visual_previews",
    "preview_frames_start", "preview_frames_status", "preview_frames_cancel",
    "preview_frames_resume",
)
assert len(TOOLS) == 47, f"Expected 47 headless tools, found {len(TOOLS)}"
assert len(TOOL_BY_NAME) == len(TOOLS), "Duplicate headless tool name"
assert not {"hyperframes_add_source", "hyperframes_media_probe", "hyperframes_media_filmstrip"} & set(TOOL_NAMES)

