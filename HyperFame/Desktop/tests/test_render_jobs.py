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
