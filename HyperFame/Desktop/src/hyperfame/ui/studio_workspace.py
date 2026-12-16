"""One Studio workspace that hosts production, scenes, preview and export engines."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QMessageBox, QStackedWidget,
    QTabWidget, QVBoxLayout, QWidget,
)

from hyperfame.core.render_jobs import RenderJobStore
from hyperfame.core.settings import SettingsStore
from hyperfame.modules.ai_video_studio.host import AIStudioHost
from hyperfame.modules.c_builder.host import CBuilderHost
from hyperfame.ui.browser_preview import BrowserPreviewPanel
from hyperfame.ui.gpu_worker_host import GPUWorkerWorkspace
from hyperfame.ui.hyperframes_host import HyperFramesWorkspace
from hyperfame.ui.render_jobs import RenderJobsPanel


class StudioWorkspace(QWidget):
    """Compose every creative tool around the same active project context."""

    def __init__(self, settings: SettingsStore, project_context, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.project_context = project_context
        self.render_jobs = RenderJobStore(self, settings=settings)

        self.ai_video_studio = AIStudioHost(project_context, settings, self, render_jobs=self.render_jobs)
        self.c_builder = CBuilderHost(settings, project_context=project_context, parent=self)
        self.hyperframes = HyperFramesWorkspace(settings, project_context=project_context, parent=self, render_jobs=self.render_jobs)
        self.browser_preview = BrowserPreviewPanel(project_context, self.hyperframes, self)
        self.gpu_worker = GPUWorkerWorkspace(settings, project_context=project_context, parent=self, render_jobs=self.render_jobs)

        # Keep the main production workflow focused on the planner and preview.
        # Export offers three independent destinations: local FFmpeg, official
        # HyperFrames, or a worker-compatible ZIP for manual website upload.
        self.workspace_tabs = QTabWidget(self)
        self.workspace_tabs.setDocumentMode(True)
        self.workspace_tabs.addTab(self.c_builder, "1. Timeline Planner")
        self.workspace_tabs.addTab(self.browser_preview, "2. Preview")
        self.workspace_tabs.addTab(self._build_export_panel(), "3. Export Queue")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.workspace_tabs)

    def _build_export_panel(self) -> QWidget:
        """Present local rendering, official HyperFrames and manual GPU ZIP preparation."""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        heading = QLabel("Export & Render")
        heading.setStyleSheet("font-size: 18px; font-weight: 700;")
        layout.addWidget(heading)
        layout.addWidget(QLabel(
            "Choose how to export the active project. Each rendering engine keeps its own "
            "settings and capability checks. GPU ZIP preparation only creates a file; "
            "you upload it yourself through your website."
        ))

        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("Rendering method"))
        self.engine_selector = QComboBox()
        self.engine_selector.setMinimumHeight(36)
        self.engine_selector.addItem("Local Render (FFmpeg)", "ffmpeg")
        self.engine_selector.addItem("HyperFrames Engine", "hyperframes")
        self.engine_selector.addItem("Prepare GPU ZIP", "gpu_zip")
        selector_row.addWidget(self.engine_selector, 1)
        layout.addLayout(selector_row)

        self.engine_description = QLabel()
        self.engine_description.setObjectName("Muted")
        self.engine_description.setWordWrap(True)
        layout.addWidget(self.engine_description)

        self.engine_pages = QStackedWidget(page)
        self.engine_pages.addWidget(self.ai_video_studio.export_widget)
        self.engine_pages.addWidget(self.hyperframes)
        self.engine_pages.addWidget(self.gpu_worker)
        self.engine_selector.currentIndexChanged.connect(self.engine_pages.setCurrentIndex)
        self.engine_selector.currentIndexChanged.connect(self._refresh_engine_description)
        layout.addWidget(self.engine_pages, 1)

        saved_engine = str(self.settings.get("export.selected_engine", "ffmpeg") or "ffmpeg")
        saved_index = {"ffmpeg": 0, "hyperframes": 1, "gpu_zip": 2, "gpu_worker": 2}.get(saved_engine, 0)
        self.engine_selector.setCurrentIndex(saved_index)
        self.engine_selector.currentIndexChanged.connect(self._persist_selected_engine)
        self._refresh_engine_description()

        self.render_jobs_panel = RenderJobsPanel(self.render_jobs, page)
        self.render_jobs_panel.cancelRequested.connect(self._cancel_render_job)
        layout.addWidget(self.render_jobs_panel)
        self.project_context.projectChanged.connect(self._refresh_engine_description)
        self.project_context.projectUpdated.connect(self._refresh_engine_description)
        return page

    def _persist_selected_engine(self, index: int) -> None:
        key = self.engine_selector.itemData(index)
        if key:
            self.settings.set("export.selected_engine", str(key))

    def _refresh_engine_description(self, *_args) -> None:
        if not hasattr(self, "engine_selector"):
            return
        engine = self.engine_selector.currentData()
        if engine == "ffmpeg":
            self.engine_description.setText(
                "Render locally on this PC using the AI Video Studio / FFmpeg production pipeline."
            )
        elif engine == "hyperframes":
            self.engine_description.setText(
                "Use the official HyperFrames engine. Synchronize the project, check compatibility, "
                "then render using HyperFrames settings below."
            )
        else:
            self.engine_description.setText(
                "Prepare a ZIP in the original Scene Builder Concat format. No upload or remote "
                "render is started here; upload the prepared ZIP manually through your website."
            )

    def _cancel_render_job(self, job_id: str) -> None:
        job = self.render_jobs.get(job_id)
        if job is None:
            return
        if job.engine == "ffmpeg" and job.operation == "production pipeline":
            controller = self.ai_video_studio._controller
            if controller is not None:
                controller.cancel_pipeline()
                self.render_jobs.update(job_id, status="cancelling", message="Cancellation requested")
            return
        if job.engine == "hyperframes":
            self.hyperframes._stop_process()
            return
        if job.engine == "groq" and job.operation == "transcript recovery":
            controller = self.ai_video_studio._controller
            if controller is not None:
                controller.cancel_transcript_recovery()
                self.render_jobs.update(job_id, status="cancelling", message="Cancellation requested")

    @property
    def automation_control_widget(self) -> QWidget:
        return self.ai_video_studio.automation_control_widget

    @property
    def ai_video_studio_settings_widget(self) -> QWidget:
        return self.ai_video_studio.settings_widget

    def closeEvent(self, event) -> None:
        if self.gpu_worker.worker_page.is_busy:
            QMessageBox.information(
                self, "GPU ZIP preparation in progress",
                "Wait for ZIP preparation to finish before closing HyperFame.",
            )
            event.ignore()
            return
        if not self.ai_video_studio.close():
            event.ignore()
            return
        self.browser_preview.close()
        self.hyperframes.stop_all_processes()
        super().closeEvent(event)
