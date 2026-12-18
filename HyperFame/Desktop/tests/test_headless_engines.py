from __future__ import annotations

import json
from pathlib import Path
import threading
import time

import pytest

from hyperfame.core.project import create_project, save_project
from hyperfame.modules.headless_engines.catalog import TOOLS, TOOL_NAMES
from hyperfame.modules.headless_engines.jobs import JobManager
from hyperfame.modules.headless_engines import narration
from hyperfame.modules.headless_engines import service
from hyperfame.modules.headless_engines.register import register_tools
from hyperfame.modules.headless_engines.hyperframes import compose


class Registry:
    def __init__(self):
        self.tools = {}

    def register(self, name, description, handler, input_schema):
        self.tools[name] = {
            "name": name, "description": description,
            "handler": handler, "input_schema": input_schema,
        }


def _audio_project(tmp_path: Path):
    root = tmp_path / "narration-project"
    project = create_project(root, "Narration Test")
    audio = root / "audio" / "voice.wav"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"not-decoded-by-import-test")
    project["assets"] = [{
        "asset_id": "voice-asset",
        "path": str(audio),
        "relative_path": "audio/voice.wav",
        "filename": "voice.wav",
        "media_type": "audio",
    }]
    project["timeline"] = {
        "version": 1,
        "fps": 30,
        "duration": 4,
        "tracks": [{"track_id": "narration", "name": "Narration", "kind": "audio", "order": 0}],
        "clips": [{
            "clip_id": "voice-clip", "asset_id": "voice-asset",
            "track_id": "narration", "kind": "audio", "start": 0,
            "duration": 4, "source_in": 0, "playback_rate": 1,
            "volume": 1, "opacity": 1, "properties": {},
        }],
    }
    save_project(root, project)
    return root, project


def test_catalog_registers_all_47_when_native_backend_is_available():
    from hyperfame.modules.headless_engines.catalog import NATIVE_EXPORT_PREVIEW_TOOL_NAMES

    class Backend:
        tool_names = NATIVE_EXPORT_PREVIEW_TOOL_NAMES
        def call_tool(self, name, arguments):
            return {"success": True, "state": "idle"}

    assert len(TOOLS) == 47
    assert len(TOOL_NAMES) == len(set(TOOL_NAMES))
    assert not {"hyperframes_add_source", "hyperframes_media_probe", "hyperframes_media_filmstrip"} & set(TOOL_NAMES)
    registry = Registry()
    services = {"headless_backend": Backend(), "capabilities": []}
    assert register_tools(registry, services) == list(TOOL_NAMES)
    assert set(registry.tools) == set(TOOL_NAMES)
    assert all(row["input_schema"]["additionalProperties"] is False for row in registry.tools.values())
    assert set(services["capabilities"]) == set(TOOL_NAMES)


def test_unavailable_native_backend_tools_are_not_advertised():
    from hyperfame.modules.headless_engines.catalog import NATIVE_EXPORT_PREVIEW_TOOL_NAMES

    registry = Registry()
    registered = register_tools(registry, {"disable_auto_concat_provider": True})
    assert len(registered) == 36
    assert not set(NATIVE_EXPORT_PREVIEW_TOOL_NAMES) & set(registered)


def test_callable_job_cancellation_is_process_local():
    manager = JobManager()
    entered = threading.Event()

    def work(cancel_event, progress):
        entered.set()
        while not cancel_event.wait(0.01):
            progress(stage="waiting")
        raise InterruptedError("cancelled by test")

    started = manager.start_callable("test", work)
    assert entered.wait(1)
    manager.cancel(started["jobId"])
    deadline = time.monotonic() + 2
    status = manager.status(started["jobId"])
    while status["state"] not in {"cancelled", "failed"} and time.monotonic() < deadline:
        time.sleep(0.01)
        status = manager.status(started["jobId"])
    assert status["state"] == "cancelled"


def test_gpu_zip_prepare_uses_original_worker_subprocess_and_never_starts_remote_render(tmp_path, monkeypatch):
    root = tmp_path / "gpu-project"
    project = create_project(root, "GPU Package Test")
    services = {}
    runtime = service._runtime(services)
    payload = {}

    def fake_start_process(name, command, **kwargs):
        assert name == "gpu_zip_prepare"
        assert "hyperfame.modules.headless_engines.gpu_zip_worker" in command
        assert "remote" not in " ".join(command).lower()
        output = Path(kwargs["progress"]["output"])
        output.write_bytes(b"original-format-test-zip")
        payload.update({"path": str(output), "round_trip_verified": True})
        stdout = json.dumps(payload)
        assert kwargs["verify"](0, stdout, "") is True
        runtime.jobs.status = lambda job_id: {
            "jobId": job_id, "state": "completed", "stdout": stdout,
            "progress": kwargs["progress"],
        }
        return {"jobId": "gpu-job", "state": "running"}

    monkeypatch.setattr(runtime.jobs, "start_process", fake_start_process)
    result = service.dispatch(
        "gpu_zip_prepare",
        {"path": str(root), "confirm": True, "expectedRevision": narration._revision(project)},
        services,
    )
    assert result["jobId"] == "gpu-job"
    assert result["remoteRenderStarted"] is False
    status = service.dispatch("gpu_zip_status", {"path": str(root)}, services)
    assert status["state"] == "completed"
    assert status["remoteRenderStarted"] is False
    assert status["result"]["round_trip_verified"] is True
    assert Path(status["result"]["path"]).is_file()


def test_narration_import_read_export_preserves_cue_timing(tmp_path):
    root, project = _audio_project(tmp_path)
    source = root / "captions.srt"
    source.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\nHello world\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\nSecond cue\n",
        encoding="utf-8",
    )
    imported = narration.import_transcript(root, project, "voice-clip", str(source))
    assert imported["cueCount"] == 2
    assert imported["wordTimingPreserved"] is False
    read = narration.read_transcript(root, "voice-clip", include_words=True)
    assert read["cues"][0] == {"text": "Hello world", "start": 0.5, "end": 1.5}
    exported = narration.export_transcript(root, "voice-clip")
    assert Path(exported["path"]).is_file()
    assert exported["overwroteExisting"] is False


def test_hyperframes_composition_is_mounted_with_inline_css_and_stable_ids(tmp_path):
    root = tmp_path / "hf-project"
    create_project(root, "HyperFrames Test")
    index = root / ".hyperfame" / "hyperframes" / "index.html"
    from hyperfame.integrations.hyperframes.project_sync import sync_project
    _root, project = __import__("hyperfame.core.project", fromlist=["load_project"]).load_project(root)
    sync_project(root, project)
    html = (
        '<!doctype html><html><head></head><body><template>'
        '<div id="root" data-composition-id="unit-test" data-width="1920" data-height="1080">'
        '<div data-start="0" data-duration="1">Hello</div>'
        '</div></template></body></html>'
    )
    result = compose(str(root), "unit-test", html, css=".x{color:red}", javascript="window.testReady=true")
    assert result["success"] is True
    composition = Path(result["composition"]).read_text(encoding="utf-8")
    assert "<style>\n.x{color:red}" in composition
    assert "unit-test.css" not in composition
    assert "unit-test.js" in composition
    assert 'id="unit-test-scene-01"' in composition
    mounted = index.read_text(encoding="utf-8")
    assert 'id="composition-unit-test"' in mounted
    assert 'data-composition-src="compositions/unit-test.html"' in mounted


def test_unverified_native_export_is_not_reported_completed():
    result = service._verify_output_status({"state": "done", "job": "x"})
    assert result["state"] == "verifying"
    assert result["verified"] is False


def test_original_worker_bundle_pack_restore_contract_when_submodule_is_available(tmp_path):
    from zipfile import ZipFile
    from hyperfame.integrations.gpu_worker.bundle import prepare_project_bundle, read_bundle_manifest

    repository_root = Path(__file__).resolve().parents[3]
    original_bundle_source = repository_root / "Source" / "Scene-Builder" / "cloud_render" / "scenebuilder" / "project_bundle.py"
    if not original_bundle_source.is_file():
        import pytest
        pytest.skip("Pinned original Scene Builder source submodule is not initialized.")

    root = tmp_path / "worker-contract-project"
    project = create_project(root, "Worker Contract Test")
    media_dir = root / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    video = media_dir / "picture.mp4"
    audio = media_dir / "voice.wav"
    video.write_bytes(b"video-fixture")
    audio.write_bytes(b"audio-fixture")
    project["assets"] = [
        {"asset_id": "video-asset", "path": str(video), "relative_path": "media/picture.mp4",
         "filename": video.name, "media_type": "video", "has_audio": False},
        {"asset_id": "audio-asset", "path": str(audio), "relative_path": "media/voice.wav",
         "filename": audio.name, "media_type": "audio"},
    ]
    project["timeline"] = {
        "version": 1, "fps": 30, "duration": 1,
        "tracks": [
            {"track_id": "video-track", "name": "Video", "kind": "video", "order": 0},
            {"track_id": "audio-track", "name": "Narration", "kind": "audio", "order": 1},
        ],
        "clips": [
            {"clip_id": "video-clip", "asset_id": "video-asset", "track_id": "video-track",
             "kind": "video", "start": 0, "duration": 1, "source_in": 0,
             "playback_rate": 1, "volume": 0, "opacity": 1, "properties": {}},
            {"clip_id": "audio-clip", "asset_id": "audio-asset", "track_id": "audio-track",
             "kind": "audio", "start": 0, "duration": 1, "source_in": 0,
             "playback_rate": 1, "volume": 1, "opacity": 1, "properties": {}},
        ],
    }
    save_project(root, project)
    archive = tmp_path / "worker-contract.zip"
    result = prepare_project_bundle(root, project, archive)
    assert result["round_trip_verified"] is True
    manifest = read_bundle_manifest(archive)
    assert len(manifest["clips"]) == 2
    with ZipFile(archive) as zipped:
        control = json.loads(zipped.read("bundle.json"))
        assert control["version"] == 1
        assert control["project_file"] == "concat.json"
        assert control["render_contract"]["id"]
        assert control["render_contract"]["version"] >= 1
        assert "project/concat.json" in zipped.namelist()


def test_motion_assertions_use_official_hyperframes_sidecar_schema(tmp_path):
    from hyperfame.integrations.hyperframes.project_sync import sync_project
    from hyperfame.modules.headless_engines.hyperframes import motion_assert

    root = tmp_path / "motion-project"
    project = create_project(root, "Motion Test")
    sync_project(root, project)
    assertions = [
        {"kind": "appearsBy", "selector": "#headline", "bySec": 0.5},
        {"kind": "before", "a": "#headline", "b": "#cta"},
        {"kind": "staysInFrame", "selector": ".card"},
        {"kind": "keepsMoving", "withinSelector": ".scene", "maxStaticSec": 2},
    ]
    result = motion_assert(str(root), assertions, duration=6)
    payload = json.loads(Path(result["path"]).read_text(encoding="utf-8"))
    assert payload == {"assertions": assertions, "duration": 6.0}


def test_narration_sync_plan_maps_source_time_to_timeline_time(tmp_path):
    root, project = _audio_project(tmp_path)
    clip = project["timeline"]["clips"][0]
    clip.update({"start": 10, "source_in": 1, "duration": 1, "playback_rate": 2})
    project["timeline"]["duration"] = 11
    project["timeline"]["tracks"].append(
        {"track_id": "video-track", "name": "Video", "kind": "video", "order": 1}
    )
    project["timeline"]["clips"].append(
        {"clip_id": "visual-clip", "asset_id": "visual-asset", "track_id": "video-track",
         "kind": "video", "start": 10.2, "duration": 0.5, "source_in": 0,
         "playback_rate": 1, "volume": 1, "opacity": 1, "properties": {}}
    )
    save_project(root, project)
    narration._write_payload(
        narration.transcript_path(root, "voice-clip"),
        {"sourceClipId": "voice-clip",
         "segments": [{"text": "A timed phrase", "start": 1.5, "end": 2.5}],
         "words": [{"word": "A", "start": 1.5, "end": 1.7}]},
    )
    plan = narration.sync_plan(root, project, "voice-clip", "video-track", 0.1)
    moment = plan["moments"][0]
    assert moment["timelineStart"] == 10.25
    assert moment["timelineEnd"] == 10.75
    assert moment["clipId"] == "visual-clip"
    assert moment["withinTolerance"] is True


def test_caption_word_times_are_mapped_into_trimmed_narration_clip(tmp_path):
    from hyperfame.modules.headless_engines.captions import create_captions

    root, project = _audio_project(tmp_path)
    project["timeline"]["clips"][0].update(
        {"start": 10, "source_in": 1, "duration": 1, "playback_rate": 2}
    )
    project["timeline"]["duration"] = 11
    save_project(root, project)
    transcript = root / "timed-transcript.json"
    transcript.write_text(json.dumps({
        "sourceClipId": "voice-clip",
        "segments": [{"text": "Hello world", "start": 1.5, "end": 2.5}],
        "words": [
            {"word": "Hello", "start": 1.5, "end": 2.0},
            {"word": "world", "start": 2.0, "end": 2.5},
        ],
    }), encoding="utf-8")
    result = create_captions(str(root), str(transcript))
    composition = Path(result["composition"]).read_text(encoding="utf-8")
    index = (root / ".hyperfame" / "hyperframes" / "index.html").read_text(encoding="utf-8")
    assert 'data-start="0.250000"' in composition
    assert 'data-start="10.000000"' in index
    assert result["sourceClipId"] == "voice-clip"


def test_project_context_prefers_agent_one_shared_project_and_revision_services(tmp_path):
    from hyperfame.modules.headless_engines.context import project_context

    root = tmp_path / "shared-project"
    root.mkdir()
    document = {"project_id": "shared", "timeline": {"clips": [], "tracks": []}}
    class Projects:
        def get(self, path):
            assert str(path) == str(root)
            return {"path": str(root), "project": document, "revision": "shared-revision"}
    class Services:
        projects = Projects()
    resolved_root, resolved_doc, revision = project_context(str(root), Services())
    assert resolved_root == root.resolve()
    assert resolved_doc is document
    assert revision == "shared-revision"


def test_gpu_zip_cancel_stops_only_its_job_and_removes_partial_archive(tmp_path, monkeypatch):
    root = tmp_path / "gpu-cancel-project"
    project = create_project(root, "GPU Cancel Test")
    services = {}
    runtime = service._runtime(services)
    partial = {}

    def fake_start_process(name, command, **kwargs):
        output = Path(kwargs["progress"]["output"])
        output.write_bytes(b"partial")
        partial["path"] = output
        return {"jobId": "gpu-cancel-job", "state": "running"}

    monkeypatch.setattr(runtime.jobs, "start_process", fake_start_process)
    monkeypatch.setattr(runtime.jobs, "cancel", lambda job_id: {
        "jobId": job_id, "state": "cancelled",
        "progress": {"output": str(partial["path"])},
    })
    service.dispatch(
        "gpu_zip_prepare",
        {"path": str(root), "confirm": True, "expectedRevision": narration._revision(project)},
        services,
    )
    result = service.dispatch("gpu_zip_cancel", {"path": str(root)}, services)
    assert result["state"] == "cancelled"
    assert result["partialOutputRemoved"] is True
    assert not partial["path"].exists()


def test_process_job_cancellation_terminates_its_process_tree(tmp_path):
    import sys
    jobs = JobManager()
    started = jobs.start_process(
        "cancel-process",
        [sys.executable, "-c", "import time; time.sleep(30)"],
        cwd=str(tmp_path),
        timeout=60,
    )
    result = jobs.cancel(started["jobId"])
    assert result["state"] == "cancelled"


def test_individual_native_export_preview_providers_enable_registration():
    from hyperfame.modules.headless_engines.catalog import NATIVE_EXPORT_PREVIEW_TOOL_NAMES

    registry = Registry()
    providers = {name: (lambda arguments: {"success": True}) for name in NATIVE_EXPORT_PREVIEW_TOOL_NAMES}
    registered = register_tools(registry, {"providers": providers})
    assert len(registered) == 47
    assert set(NATIVE_EXPORT_PREVIEW_TOOL_NAMES).issubset(registered)


def test_hyperframes_source_preparation_stages_selected_project_assets(tmp_path):
    from hyperfame.modules.headless_engines import hyperframes

    root, project = _audio_project(tmp_path)
    result = hyperframes.prepare_sources(
        str(root), narration._revision(project), ["voice-clip"]
    )
    assert result["staged"]
    staged = root / ".hyperfame" / "hyperframes" / result["staged"][0]["workspacePath"]
    assert staged.is_file()
    assert staged.read_bytes() == (root / "audio" / "voice.wav").read_bytes()


def test_hyperframes_doctor_reports_environment_through_existing_adapter(monkeypatch):
    from hyperfame.modules.headless_engines import hyperframes

    class Adapter:
        def is_available(self):
            return True
        def executable(self):
            return "hyperframes"

    monkeypatch.setattr(hyperframes, "_cli", lambda *args, **kwargs: {
        "success": True, "data": {"ok": True}, "stdout": "", "stderr": "", "returnCode": 0,
    })
    result = hyperframes.doctor({"hyperframes_adapter": Adapter()})
    assert result["success"] is True
    assert result["available"] is True


def test_hyperframes_local_preview_start_status_stop(monkeypatch, tmp_path):
    from hyperfame.modules.headless_engines import hyperframes

    root = tmp_path / "preview-project"
    create_project(root, "Preview Test")
    hyperframes.synchronize(str(root))
    calls = []

    def fake_cli(adapter, cwd, args, timeout=60):
        calls.append(list(args))
        if "--background" in args:
            return {"success": True, "data": {"sessionId": "local-session-1"}, "stdout": "", "stderr": ""}
        if "--status" in args:
            return {"success": True, "data": {"sessionId": "local-session-1", "state": "running"}, "stdout": "", "stderr": ""}
        if "--stop" in args:
            return {"success": True, "data": {"sessionId": "local-session-1", "state": "stopped"}, "stdout": "", "stderr": ""}
        raise AssertionError(args)

    monkeypatch.setattr(hyperframes, "_cli", fake_cli)
    services = {}
    started = service.dispatch("hyperframes_preview_start", {"path": str(root)}, services)
    status = service.dispatch("hyperframes_preview_status", {"path": str(root)}, services)
    stopped = service.dispatch("hyperframes_preview_stop", {"path": str(root)}, services)
    assert started["sessionId"] == "local-session-1"
    assert status["data"]["state"] == "running"
    assert stopped["sessionId"] == "local-session-1"
    assert any("--background" in args for args in calls)
    assert any("--status" in args for args in calls)
    assert any("--stop" in args for args in calls)


def test_hyperframes_render_job_completes_only_after_output_verification(monkeypatch, tmp_path):
    import os
    import sys
    from hyperfame.modules.headless_engines import hyperframes

    root = tmp_path / "render-project"
    create_project(root, "Render Test")
    hyperframes.synchronize(str(root))
    output = tmp_path / "rendered.mp4"

    class Adapter:
        def command(self, args):
            output_path = args[args.index("--output") + 1]
            script = "from pathlib import Path; Path(" + repr(output_path) + ").write_bytes(b'rendered')"
            return [sys.executable, "-c", script]
        def process_environment(self):
            return dict(os.environ)

    monkeypatch.setattr(hyperframes, "check", lambda path, services: {"success": True})
    jobs = JobManager()
    started = hyperframes.render(
        str(root), str(output), {"hyperframes_adapter": Adapter()}, jobs, {"format": "mp4"}
    )
    deadline = time.time() + 5
    snapshot = jobs.status(started["jobId"])
    while snapshot.get("state") == "running" and time.time() < deadline:
        time.sleep(0.05)
        snapshot = jobs.status(started["jobId"])
    result = hyperframes.render_status(started["jobId"], jobs)
    assert result["state"] == "completed"
    assert result["verified"] is True
    assert output.is_file()
    assert output.read_bytes() == b"rendered"


def test_native_concat_provider_proxies_export_preview_and_job_lifecycle(tmp_path):
    import sys
    root = tmp_path / "native-concat-project"
    create_project(root, "Native Concat Test")
    fake_server = tmp_path / "fake_concat_mcp.py"
    fake_server.write_text(
        r'''
import json
import sys
from pathlib import Path

jobs = {}
for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    if "id" not in message:
        continue
    if method == "initialize":
        result = {"protocolVersion": "2025-11-25", "capabilities": {}, "serverInfo": {"name": "fake", "version": "1"}}
    elif method == "tools/call":
        params = message.get("params", {})
        name = params.get("name")
        args = params.get("arguments", {})
        if name == "project_open":
            payload = {"path": args["path"]}
            content = []
        elif name == "export_start":
            output = Path(args["output"])
            output.write_bytes(b"native-rendered-video")
            jobs["export-1"] = {"job": "export-1", "state": "done", "output": str(output)}
            payload = {"job": "export-1", "path": args["path"], "output": str(output)}
            content = []
        elif name in ("export_status", "export_wait"):
            payload = jobs[args["job"]]
            content = []
        elif name == "export_cancel":
            jobs[args["job"]]["state"] = "cancelled"
            payload = {}
            content = []
        elif name == "preview_frame":
            payload = {"width": 32, "height": 18, "time": args["time"]}
            content = [{"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}]
        elif name == "preview_frames":
            payload = {"complete": True, "totalFrames": 1}
            content = [{"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}]
        elif name == "media_visual_previews":
            payload = {"complete": True, "previews": [{"path": args["paths"][0]}]}
            content = [{"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}]
        elif name == "preview_frames_start":
            jobs["preview-1"] = {"job": "preview-1", "state": "running"}
            payload = {"job": "preview-1", "received": args}
            content = []
        elif name == "preview_frames_status":
            job_state = jobs.get(args["job"], {"job": args["job"], "state": "done"})
            if job_state["state"] == "running":
                job_state["state"] = "done"
            payload = {**job_state, "complete": True, "selectedCount": 1, "selectedCompletedCount": 1}
            content = [] if payload["state"] == "cancelled" or args.get("includeFrames") is False else [
                {"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}
            ]
        elif name == "preview_frames_resume":
            payload = {"job": "preview-2", "received": args}
            content = []
        elif name == "preview_frames_cancel":
            jobs[args["job"]]["state"] = "cancelled"
            payload = {}
            content = []
        else:
            payload = {"success": True, "received": args}
            content = []
        result = {"structuredContent": payload, "content": content, "isError": False}
    else:
        result = {}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
''',
        encoding="utf-8",
    )
    services = {"concat_mcp_command": [sys.executable, str(fake_server)]}
    registry = Registry()
    assert len(register_tools(registry, services)) == 47
    provider = services["providers"]["export_preview"]

    output = tmp_path / "rendered.mp4"
    started = service.dispatch("export_start", {"path": str(root), "output": str(output)}, services)
    assert started.get("job") == "export-1", started
    status = service.dispatch("export_status", {"job": "export-1"}, services)
    assert status["state"] == "done"
    assert status["verified"] is True
    waited = service.dispatch("export_wait", {"job": "export-1", "timeoutSeconds": 5}, services)
    assert waited["state"] == "done"
    assert waited["verified"] is True
    assert output.read_bytes() == b"native-rendered-video"

    frame = service.dispatch("preview_frame", {"path": str(root), "time": 0.5}, services)
    assert frame["verified"] is True
    assert any(block.get("type") == "image" for block in frame["content"])

    frame_batch = service.dispatch(
        "preview_frames", {"path": str(root), "times": [0.25], "width": 480, "height": 270}, services
    )
    assert frame_batch["verified"] is True

    media_file = root / "media" / "source.jpg"
    media_file.write_bytes(b"media-preview-test")
    media_previews = service.dispatch(
        "media_visual_previews", {"paths": [str(media_file)], "maxFrames": 4}, services
    )
    assert media_previews["verified"] is True
    assert media_previews["verifiedPreviewCount"] == 1

    batch = service.dispatch(
        "preview_frames_start",
        {"path": str(root), "times": [0.5], "width": 640, "height": 360},
        services,
    )
    assert batch["job"] == "preview-1"
    assert batch["received"]["maxSide"] == 640
    batch_status = service.dispatch(
        "preview_frames_status", {"job": "preview-1", "includeFrames": True}, services
    )
    assert batch_status["verified"] is True
    metadata_status = service.dispatch(
        "preview_frames_status", {"job": "preview-1", "includeFrames": False}, services
    )
    assert metadata_status["verified"] is True
    preview_cancelled = service.dispatch(
        "preview_frames_cancel", {"job": "preview-1"}, services
    )
    assert preview_cancelled["state"] == "cancelled"
    assert preview_cancelled["cancellationConfirmed"] is True
    resumed = service.dispatch(
        "preview_frames_resume", {"sourceJob": "preview-1", "mode": "failed"}, services
    )
    assert resumed["job"] == "preview-2"
    assert resumed["received"]["job"] == "preview-1"

    cancelled = service.dispatch("export_cancel", {"job": "export-1"}, services)
    assert cancelled["state"] == "cancelled"
    assert cancelled["cancellationConfirmed"] is True
    provider.close()


def test_agent_one_registry_and_headless_services_contract():
    from hyperfame.modules.headless_mcp.services import HeadlessServices
    from hyperfame.modules.headless_mcp.tools import ToolRegistry, register_tools as register_agent_one

    services = HeadlessServices(
        projects=None, workspace=None, media=None, revisions=None, logger=None
    )
    services.concat_mcp_command = ["concat-mcp", "headless"]
    registry = ToolRegistry()
    agent_one = register_agent_one(registry, services)
    agent_three = register_tools(registry, services)
    assert len(agent_one) == 30
    assert len(agent_three) == 47
    assert len(registry.tools) == 77
    assert set(registry.tools) == set(agent_one) | set(agent_three)
    assert services.capabilities == agent_one + agent_three
    assert services.providers["export_preview"].available is True
    services.providers["export_preview"].close()


def test_remaining_hyperframes_narration_gpu_and_powershell_dispatch_paths(monkeypatch, tmp_path):
    from hyperfame.modules.headless_engines import hyperframes

    root = tmp_path / "dispatch-project"
    create_project(root, "Dispatch Coverage")
    services = {}
    calls = []

    def record(name):
        def handler(*args, **kwargs):
            calls.append(name)
            return {"success": True, "tool": name}
        return handler

    for attr in (
        "synchronize", "context", "catalog", "add", "check", "media_operation",
        "media_audit", "render_status", "render_cancel",
    ):
        monkeypatch.setattr(hyperframes, attr, record(attr))
    monkeypatch.setattr(service, "create_captions", record("create_captions"))
    monkeypatch.setattr(service, "_narration_transcribe", record("_narration_transcribe"))
    monkeypatch.setattr(service, "_narration_sections", record("_narration_sections"))
    monkeypatch.setattr(narration, "normalization_preview", record("normalization_preview"))
    monkeypatch.setattr(service, "_powershell_execute", record("_powershell_execute"))
    runtime = service._runtime(services)
    monkeypatch.setattr(runtime.jobs, "status", lambda job: {"jobId": job, "state": "running"})
    monkeypatch.setattr(runtime.jobs, "cancel", lambda job: {"jobId": job, "state": "cancelled"})

    path = str(root)
    assert service.dispatch("hyperframes_project", {"path": path}, services)["tool"] == "synchronize"
    assert service.dispatch("hyperframes_context", {"path": path}, services)["tool"] == "context"
    assert service.dispatch("hyperframes_catalog", {"query": "text"}, services)["tool"] == "catalog"
    assert service.dispatch("hyperframes_add", {"path": path, "name": "title"}, services)["tool"] == "add"
    assert service.dispatch("hyperframes_check", {"path": path}, services)["tool"] == "check"
    assert service.dispatch("hyperframes_media", {"path": path, "operation": "inspect"}, services)["tool"] == "media_operation"
    assert service.dispatch("hyperframes_captions", {"path": path, "transcript": "transcript.json"}, services)["tool"] == "create_captions"
    assert service.dispatch("hyperframes_media_audit", {"path": path}, services)["tool"] == "media_audit"
    assert service.dispatch("hyperframes_render_status", {"jobId": "render-1"}, services)["tool"] == "render_status"
    assert service.dispatch("hyperframes_render_cancel", {"jobId": "render-1"}, services)["tool"] == "render_cancel"

    assert service.dispatch("narration_transcribe", {"path": path}, services)["tool"] == "_narration_transcribe"
    assert service.dispatch("narration_sections", {"path": path}, services)["tool"] == "_narration_sections"
    assert service.dispatch("narration_status", {"path": path, "jobId": "narration-1"}, services)["jobId"] == "narration-1"
    assert service.dispatch("narration_normalization_preview", {"path": path, "sourceClipId": "clip-1"}, services)["success"] is True
    assert service.dispatch("narration_cancel", {"path": path, "jobId": "narration-1"}, services)["state"] == "cancelled"

    assert service.dispatch("gpu_zip_status", {"path": path}, services)["state"] == "idle"
    assert service.dispatch("gpu_zip_cancel", {"path": path}, services)["state"] == "idle"
    assert service.dispatch("powershell_execute", {"command": "Get-Date", "confirm": True}, services)["tool"] == "_powershell_execute"
    assert service.dispatch("powershell_status", {"jobId": "powershell-1"}, services)["state"] == "running"
    assert service.dispatch("powershell_stop", {"jobId": "powershell-1"}, services)["state"] == "cancelled"

    assert len(calls) == 14


def test_native_concat_source_build_requires_explicit_opt_in(monkeypatch, tmp_path):
    from hyperfame.modules.headless_engines.concat_mcp import NativeConcatMCPProvider
    monkeypatch.setattr(NativeConcatMCPProvider, "_find_source_root", lambda self: tmp_path)
    monkeypatch.setattr(NativeConcatMCPProvider, "_find_binary", lambda self: None)
    monkeypatch.setattr("hyperfame.modules.headless_engines.concat_mcp.shutil.which", lambda name: "cargo" if name == "cargo" else None)
    monkeypatch.delenv("HYPERFAME_BUILD_CONCAT_MCP", raising=False)
    provider = NativeConcatMCPProvider({})
    assert provider.available is False
    monkeypatch.setenv("HYPERFAME_BUILD_CONCAT_MCP", "1")
    opted_in = NativeConcatMCPProvider({})
    assert opted_in.available is True
    provider.close()
    opted_in.close()


def test_powershell_execution_requires_explicit_confirmation():
    with pytest.raises(PermissionError, match="confirm:true"):
        service._powershell_execute({"command": "Get-Date"}, {}, service._runtime({}))

