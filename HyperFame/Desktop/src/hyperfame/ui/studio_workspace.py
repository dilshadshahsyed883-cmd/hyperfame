"""One Studio workspace that hosts production, scenes, preview and export engines."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QLabel, QMessageBox, QStackedWidget, QTabWidget, QVBoxLayout, QWidget
)

from hyperfame.core.render_jobs import RenderJobStore
from hyperfame.core.settings import SettingsStore
from hyperfame.modules.ai_video_studio.host import AIStudioHost
from hyperfame.modules.c_builder.host import CBuilderHost
from hyperfame.modules.creative_assets.panel import CreativeAssetsPanel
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
        self.creative_assets = CreativeAssetsPanel(settings, project_context, self)
        self.hyperframes = HyperFramesWorkspace(settings, project_context=project_context, parent=self, render_jobs=self.render_jobs)
        self.browser_preview = BrowserPreviewPanel(project_context, self.hyperframes, self)
        self.gpu_worker = GPUWorkerWorkspace(settings, project_context=project_context, parent=self, render_jobs=self.render_jobs)

        # The user's production workflow has three visible stages. Supporting tools
        # remain inside Planner so the main navigation stays focused and compact.
        self.planner_stage = QTabWidget(self)
        self.planner_stage.setDocumentMode(True)
        self.planner_stage.addTab(self.c_builder, "Timeline Planner")
        self.planner_stage.addTab(self.ai_video_studio.studio_widget, "Production Tools")
        self.planner_stage.addTab(self.creative_assets, "Creative Assets")

        self.workspace_tabs = QTabWidget(self)
        self.workspace_tabs.setDocumentMode(True)
        self.workspace_tabs.addTab(self.planner_stage, "1. Timeline Planner")
        self.workspace_tabs.addTab(self.browser_preview, "2. Preview")
        self.workspace_tabs.addTab(self._build_export_panel(), "3. Export & Queue")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.workspace_tabs)

    def _build_export_panel(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        heading = QLabel("Unified Render & Export")
        heading.setStyleSheet("font-size: 18px; font-weight: 700;")
        layout.addWidget(heading)
        layout.addWidget(QLabel(
            "Choose an available engine for the active project. Each engine keeps its own "
            "capability checks and production controls; unsupported project features must be reported."
        ))

        self.engine_selector = QComboBox()
        self.engine_selector.addItem("AI Video Studio / FFmpeg", "ffmpeg")
        self.engine_selector.addItem("Official HyperFrames (optional)", "hyperframes")
        self.engine_selector.addItem("Remote GPU Worker · Prepare ZIP & Render", "gpu_worker")
        layout.addWidget(self.engine_selector)

        self.engine_pages = QStackedWidget()
        self.engine_pages.addWidget(self.ai_video_studio.export_widget)
        self.engine_pages.addWidget(self.hyperframes)
        self.engine_pages.addWidget(self.gpu_worker)
        self.engine_selector.currentIndexChanged.connect(self.engine_pages.setCurrentIndex)
        self.engine_capability = QLabel()
        self.engine_capability.setWordWrap(True)
        self.engine_capability.setObjectName("Muted")
        layout.addWidget(self.engine_capability)
        layout.addWidget(self.engine_pages, 1)

        self.render_jobs_panel = RenderJobsPanel(self.render_jobs, page)
        self.render_jobs_panel.cancelRequested.connect(self._cancel_render_job)
        layout.addWidget(self.render_jobs_panel)
        self.engine_selector.currentIndexChanged.connect(self._refresh_engine_capability)
        self.project_context.projectChanged.connect(self._refresh_engine_capability)
        self.project_context.projectUpdated.connect(self._refresh_engine_capability)
        self._refresh_engine_capability()
        return page

    def _refresh_engine_capability(self, *_args) -> None:
        if not hasattr(self, "engine_capability"):
            return
        if not self.project_context.is_open:
            self.engine_capability.setText("Open a HyperFame project to check renderer compatibility.")
            return
        engine = self.engine_selector.currentData()
        if engine == "ffmpeg":
            controller = self.ai_video_studio._controller
            status = controller.render_status.text() if controller is not None and hasattr(controller, "render_status") else "FFmpeg production artifacts are not available."
            self.engine_capability.setText(
                status + " Native C Builder scene timing and keyframes are not rendered by this legacy AI Video Studio FFmpeg path."
            )
        elif engine == "hyperframes":
            if self.hyperframes.can_preview():
                message = "The active project is synchronized with the official HyperFrames workspace. Preview and render controls are available."
            else:
                message = "Enable the optional HyperFrames engine and synchronize the active project before previewing or rendering."
            self.engine_capability.setText(message)
        else:
            self.engine_capability.setText(
                "Prepare a ZIP with the pinned original Scene Builder Concat packager, validate it with the connected worker, then use Upload & Render. "
                "The original worker contract supports 1920×1080, 30 fps, SDR; unsupported media or clip properties are rejected before rendering."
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
            return
        if job.engine == "gpu_worker" and job.external_id:
            table = self.gpu_worker.worker_page.jobs_table
            for row in range(table.rowCount()):
                item = table.item(row, 0)
                if item is not None and item.text() == job.external_id:
                    table.selectRow(row)
                    self.gpu_worker.worker_page._cancel_selected()
                    return
    @property
    def automation_control_widget(self) -> QWidget:
        return self.ai_video_studio.automation_control_widget

    @property
    def ai_video_studio_settings_widget(self) -> QWidget:
        return self.ai_video_studio.settings_widget

    def closeEvent(self, event) -> None:
        if self.gpu_worker.worker_page.is_busy:
            QMessageBox.information(
                self, "GPU Worker operation in progress",
                "Wait for the current upload, validation, download or packaging task to finish before closing HyperFame.",
            )
            event.ignore()
            return
        if not self.ai_video_studio.close():
            event.ignore()
            return
        self.browser_preview.close()
        self.hyperframes.stop_all_processes()
        super().closeEvent(event)
