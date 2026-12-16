"""One Studio workspace that hosts production, scenes, preview and export engines."""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QLabel, QMessageBox, QStackedWidget,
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
from hyperfame.ui.external_editors import (
    create_capcut_draft,
    create_scene_builder_export,
    find_capcut_executable,
    find_scene_builder_executable,
    launch_external_editor,
)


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
        """Show render engines and external-editor actions in one dropdown."""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        heading = QLabel("Export & Render")
        heading.setStyleSheet("font-size: 18px; font-weight: 700;")
        layout.addWidget(heading)

        self.engine_selector = QComboBox()
        self.engine_selector.setMinimumHeight(36)
        self.engine_selector.addItem("Local Render (FFmpeg)", "ffmpeg")
        self.engine_selector.addItem("HyperFrames Engine", "hyperframes")
        self.engine_selector.addItem("Prepare GPU ZIP", "gpu_zip")
        self.engine_selector.insertSeparator(3)
        self.engine_selector.addItem("Open in CapCut", "capcut")
        self.engine_selector.addItem("Open in Scene Builder", "scene_builder")
        layout.addWidget(self.engine_selector)

        self.engine_pages = QStackedWidget(page)
        self.engine_pages.addWidget(self.ai_video_studio.export_widget)
        self.engine_pages.addWidget(self.hyperframes)
        self.engine_pages.addWidget(self.gpu_worker)
        layout.addWidget(self.engine_pages, 1)

        saved_engine = str(self.settings.get("export.selected_engine", "ffmpeg") or "ffmpeg")
        saved_index = {"ffmpeg": 0, "hyperframes": 1, "gpu_zip": 2, "gpu_worker": 2}.get(saved_engine, 0)
        self._last_render_index = saved_index
        self.engine_selector.setCurrentIndex(saved_index)
        self.engine_pages.setCurrentIndex(saved_index)
        self.engine_selector.currentIndexChanged.connect(self._on_engine_selection_changed)

        self.render_jobs_panel = RenderJobsPanel(self.render_jobs, page)
        self.render_jobs_panel.cancelRequested.connect(self._cancel_render_job)
        layout.addWidget(self.render_jobs_panel)
        return page

    def _on_engine_selection_changed(self, index: int) -> None:
        key = self.engine_selector.itemData(index)
        if key == "capcut":
            self._restore_render_selection()
            self._open_in_capcut()
            return
        if key == "scene_builder":
            self._restore_render_selection()
            self._open_in_scene_builder()
            return
        if key not in {"ffmpeg", "hyperframes", "gpu_zip"}:
            self._restore_render_selection()
            return

        self._last_render_index = index
        self.engine_pages.setCurrentIndex(index)
        self.settings.set("export.selected_engine", str(key))

    def _restore_render_selection(self) -> None:
        self.engine_selector.blockSignals(True)
        self.engine_selector.setCurrentIndex(self._last_render_index)
        self.engine_selector.blockSignals(False)

    def _open_in_capcut(self) -> None:
        if not self.project_context.is_open:
            QMessageBox.information(self, "CapCut", "Open a HyperFame project first.")
            return
        try:
            draft = create_capcut_draft(self.project_context.root, self.project_context.document)
            executable = find_capcut_executable()
            if executable:
                launch_external_editor(executable, draft)
                QMessageBox.information(
                    self, "CapCut", f"CapCut draft created and opened at:{chr(10)}{draft}"
                )
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(draft)))
                QMessageBox.warning(
                    self, "CapCut not found",
                    f"The CapCut draft was created here:{chr(10)}{draft}{chr(10)}{chr(10)}"
                    "Install CapCut to launch it directly.",
                )
        except Exception as exc:
            QMessageBox.warning(self, "Open in CapCut", str(exc))

    def _open_in_scene_builder(self) -> None:
        if not self.project_context.is_open:
            QMessageBox.information(self, "Scene Builder", "Open a HyperFame project first.")
            return
        try:
            export_dir, concat_file = create_scene_builder_export(
                self.project_context.root, self.project_context.document
            )
            executable = find_scene_builder_executable()
            if executable:
                launch_external_editor(executable, export_dir)
                QMessageBox.information(
                    self, "Scene Builder",
                    f"Scene Builder Concat export created:{chr(10)}{concat_file}{chr(10)}{chr(10)}"
                    "Scene Builder was launched. If it does not load automatically, open concat.json from the export folder.",
                )
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(export_dir)))
                QMessageBox.warning(
                    self, "Scene Builder not found",
                    f"The Concat export was created here:{chr(10)}{concat_file}",
                )
        except Exception as exc:
            QMessageBox.warning(self, "Open in Scene Builder", str(exc))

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

