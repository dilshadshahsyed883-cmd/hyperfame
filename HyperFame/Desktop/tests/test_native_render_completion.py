"""The local export must finish without reloading the project or touching Qt from a worker."""
from __future__ import annotations

import time
from types import SimpleNamespace

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMainWindow, QProgressBar, QPushButton, QWidget

from hyperfame.core.render_jobs import RenderJobStore
from hyperfame.modules.ai_video_studio import host as host_module, main
from hyperfame.modules.ai_video_studio.engines import native_renderer


def test_native_render_completion_is_queued_and_does_not_reload(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    project = tmp_path / "project"
    project.mkdir()
    (project / "hyperfame.project.json").write_text("{}")
    output = tmp_path / "output.mp4"
    monkeypatch.setattr(main, "unique_storage_path", lambda *_: output)

    def render(*_, output_file, progress, **kwargs):
        assert QThread.currentThread() != app.thread()
        progress({"stage": "Native FFmpeg · Verifying output", "done": 1, "total": 1})
        output.write_bytes(b"verified fixture")
        return {"output_file": str(output), "duration_seconds": 1, "resolution": "320x180"}

    monkeypatch.setattr(native_renderer, "render_native_project", render)

    class Controller(main.MainWindow):
        def __init__(self):
            QMainWindow.__init__(self)
            self.render_project_path = QLineEdit(str(project))
            self.render_status = QLabel()
            self.render_metrics = QLabel()
            self.render_output_label = QLabel()
            self.render_progress = QProgressBar()
            self.render_button = QPushButton()

        def _show_nonblocking_notice(self, *args):
            raise AssertionError("Embedded native render must use the queue, not a popup.")

    class Host(host_module.AIStudioHost):
        def __init__(self):
            QWidget.__init__(self)
            self._controller = Controller()
            self._active_render_jobs = {}
            self.render_jobs = RenderJobStore()
            self.project_context = SimpleNamespace(
                is_open=True, root=project, document={},
                replace_document=lambda *a, **k: pytest_fail("Unexpected project refresh"),
            )
            self._install_project_bridge()
            self._install_job_tracking()

    def pytest_fail(message):
        raise AssertionError(message)

    host = Host()
    controller = host._controller
    observed = []
    host.render_jobs.jobsChanged.connect(lambda: observed.append(QThread.currentThread() == app.thread()))
    try:
        controller.start_render()
        deadline = time.monotonic() + 5
        while controller.render_thread is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        app.processEvents()
        job, = host.render_jobs.all()
        assert controller.render_thread is None
        assert all(observed) and observed
        assert job.status == "completed" and job.progress == 100
        assert job.remaining_seconds == 0
        assert controller.render_button.isEnabled()
        assert output.read_bytes() == b"verified fixture"
    finally:
        if controller.render_thread is not None:
            controller.render_thread.quit()
            controller.render_thread.wait(5000)
        controller.deleteLater()
        host.deleteLater()
        app.processEvents()
