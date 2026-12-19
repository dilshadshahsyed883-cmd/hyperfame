from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from hyperfame.core.render_jobs import RenderJobStore
from hyperfame.core.settings import SettingsStore


def test_shared_render_job_store_tracks_engine_status_and_output():
    app = QCoreApplication.instance() or QCoreApplication([])
    store = RenderJobStore()
    changes = []
    store.jobsChanged.connect(lambda: changes.append(True))

    job_id = store.create(
        "ffmpeg", "production pipeline", "/projects/demo",
        status="running", message="Rendering",
    )
    store.update(job_id, progress=42, message="Encoding")
    store.update(job_id, status="completed", progress=100, output_path="/projects/demo/Exports/final.mp4")

    job = store.get(job_id)
    assert job is not None
    assert job.engine == "ffmpeg"
    assert job.status == "completed"
    assert job.progress == 100
    assert job.output_path.endswith("final.mp4")
    assert len(changes) == 3


def test_render_job_store_rejects_invalid_status_and_progress():
    app = QCoreApplication.instance() or QCoreApplication([])
    store = RenderJobStore()
    job_id = store.create("hyperframes", "render", "/projects/demo")

    try:
        store.update(job_id, status="done")
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid status should be rejected.")

    try:
        store.update(job_id, progress=120)
    except ValueError:
        pass
    else:
        raise AssertionError("Progress outside 0-100 should be rejected.")


def test_render_job_history_survives_restart_without_claiming_active_jobs_are_running(tmp_path):
    app = QCoreApplication.instance() or QCoreApplication([])
    settings = SettingsStore(tmp_path / "settings.json")
    store = RenderJobStore(settings=settings)
    active_id = store.create("hyperframes", "render", "/projects/demo", status="running")
    completed_id = store.create("ffmpeg", "render", "/projects/demo")
    store.update(completed_id, status="completed", progress=100, output_path="/projects/demo/final.mp4")

    restored = RenderJobStore(settings=settings)
    assert restored.get(active_id).status == "unknown"
    assert "Previous session ended" in restored.get(active_id).message
    assert restored.get(completed_id).status == "completed"
    assert restored.get(completed_id).output_path.endswith("final.mp4")


def test_failed_hyperframes_segment_can_retry_after_restart(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import QProcess
    from hyperfame.ui.render_jobs import RenderJobsPanel
    from hyperfame.ui import hyperframes_host
    from hyperfame.integrations.hyperframes.segments import Segment
    from hyperfame.integrations.hyperframes.render_config import HyperFramesRenderConfig

    app = QCoreApplication.instance() or QCoreApplication([])
    settings = SettingsStore(tmp_path / "settings.json")
    store = RenderJobStore(settings=settings)
    job_id = store.create("hyperframes", "Segment: intro", str(tmp_path), status="failed")
    store.update(job_id, error="old error", progress=32, output_path="partial.mp4")
    store = RenderJobStore(settings=settings)
    assert RenderJobsPanel._can_retry(store.get(job_id))
    segment = Segment("intro", 4, 3)
    monkeypatch.setattr(hyperframes_host, "load_project", lambda path: (path, {"project_id": "demo", "settings": {"fps": 30}}))
    monkeypatch.setattr(hyperframes_host, "discover_segments", lambda *_: [segment])
    started = []
    host = SimpleNamespace(
        render_jobs=store, _segment_target=None, _pending_segments=[], _cancelled=False,
        process=SimpleNamespace(state=lambda: QProcess.ProcessState.NotRunning),
        ensure_engine_enabled=lambda: SimpleNamespace(enabled=True, installed=True),
        _hyperframes_render_config=lambda: HyperFramesRenderConfig(),
        _start_next_segment=lambda: started.append(True),
    )
    hyperframes_host.HyperFramesWorkspace.retry_segment_job(host, job_id)
    assert store.get(job_id).status == "queued"
    assert store.get(job_id).error == "" and store.get(job_id).output_path == ""
    assert host._pending_segments[0][2] == segment and host._pending_segments[0][-1] == job_id
    assert started == [True]
    hyperframes_host.HyperFramesWorkspace.retry_segment_job(host, job_id)
    assert len(host._pending_segments) == 1
    assert not RenderJobsPanel._can_retry(store.get(job_id))


def test_hyperframes_error_preserves_actual_cli_failure():
    from hyperfame.ui.hyperframes_host import summarize_segment_cli_failure

    error = summarize_segment_cli_failure(
        "\x1b[31m✗ Cannot render: font_family_without_font_face: Anton\x1b[0m\n"
        '@hf-diagnostic {"code":"RENDER_FAILED"}\n', 1)
    assert error.startswith("✗ Cannot render: font_family_without_font_face: Anton")
    assert "exited with code 1" in error
    assert "\x1b" not in error


def test_unverified_native_render_is_retryable_and_clearable(tmp_path):
    from hyperfame.ui.render_jobs import RenderJobsPanel

    app = QCoreApplication.instance() or QCoreApplication([])
    settings = SettingsStore(tmp_path / "settings.json")
    store = RenderJobStore(settings=settings)
    job_id = store.create("ffmpeg", "native render", str(tmp_path), status="running")
    output = tmp_path / "output.mp4"
    output.write_bytes(b"kept")
    store.update(job_id, progress=100, output_path=str(output))
    restored = RenderJobStore(settings=settings)
    job = restored.get(job_id)
    assert job.status == "unknown"
    assert RenderJobsPanel._can_retry(job)
    assert not RenderJobsPanel._can_cancel(job)
    live = restored.create("ffmpeg", "native render", str(tmp_path), status="running")
    assert restored.clear_finished() == 1
    assert restored.get(job_id) is None
    assert restored.get(live).status == "running"
    assert output.read_bytes() == b"kept"
