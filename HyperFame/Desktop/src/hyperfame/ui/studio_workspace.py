"""One Studio workspace that hosts production, scenes, preview and export engines."""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QLabel, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from hyperfame.core.render_jobs import RenderJobStore
from hyperfame.core.settings import SettingsStore
from hyperfame.modules.ai_video_studio.host import AIStudioHost
from hyperfame.modules.c_builder.host import CBuilderHost
from hyperfame.ui.adjustments import AdjustmentsPanel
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
    launch_scene_builder,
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
        # Export Queue contains five direct tabs, all sharing the active project
        # context and the same render-job queue.
        self.workspace_tabs = QTabWidget(self)
        self.workspace_tabs.setDocumentMode(True)
        self.workspace_tabs.addTab(self.c_builder, "1. Timeline Planner")
        self.adjustments = AdjustmentsPanel(project_context, self)
        self.workspace_tabs.addTab(self.adjustments, "2. Adjustments")
        self.workspace_tabs.addTab(self.browser_preview, "3. Preview")
        self.workspace_tabs.addTab(self._build_export_panel(), "4. Export Queue")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.workspace_tabs)

    def _build_external_action_page(
        self, title: str, description: str, button_text: str, callback
    ) -> QWidget:
        """Create a small action page for an external editor destination."""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        heading = QLabel(title)
        heading.setStyleSheet("font-size: 16px; font-weight: 700;")
        layout.addWidget(heading)

        details = QLabel(description)
        details.setWordWrap(True)
        layout.addWidget(details)

        action = QPushButton(button_text)
        action.setMinimumHeight(38)
        action.clicked.connect(callback)
        layout.addWidget(action)
        layout.addStretch(1)
        return page

    def _build_export_panel(self) -> QWidget:
        """Show all five export destinations as visible tabs."""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        heading = QLabel("Export & Render")
        heading.setStyleSheet("font-size: 18px; font-weight: 700;")
        layout.addWidget(heading)

        self.engine_tabs = QTabWidget(page)
        self.engine_tabs.setDocumentMode(True)
        self.engine_tabs.setMovable(False)
        self.engine_tabs.setUsesScrollButtons(True)
        self.engine_tabs.addTab(self.ai_video_studio.export_widget, "Local Render")
        self.engine_tabs.addTab(self.hyperframes, "HyperFrames Engine")
        self.engine_tabs.addTab(self.gpu_worker, "Prepare ZIP")
        self.engine_tabs.addTab(
            self._build_external_action_page(
                "Open in CapCut",
                "Create a CapCut draft from the active HyperFame timeline and open it in CapCut. Source media remains unchanged.",
                "Create and Open CapCut Draft",
                self._open_in_capcut,
            ),
            "Open in CapCut",
        )
        self.engine_tabs.addTab(
            self._build_external_action_page(
                "Open in Scene Builder",
                "Export the active project to Scene Builder Concat JSON, then launch Scene Builder or open the export folder.",
                "Export and Open in Scene Builder",
                self._open_in_scene_builder,
            ),
            "Open in Scene Builder",
        )
        layout.addWidget(self.engine_tabs, 1)

        saved_engine = str(self.settings.get("export.selected_engine", "ffmpeg") or "ffmpeg")
        saved_index = {"ffmpeg": 0, "hyperframes": 1, "gpu_zip": 2, "gpu_worker": 2}.get(saved_engine, 0)
        self.engine_tabs.setCurrentIndex(saved_index)
        self.engine_tabs.currentChanged.connect(self._on_engine_tab_changed)

        self.render_jobs_panel = RenderJobsPanel(self.render_jobs, page)
        self.render_jobs_panel.cancelRequested.connect(self._cancel_render_job)
        self.render_jobs_panel.cancelAllRequested.connect(self._cancel_all_render_jobs)
        self.render_jobs_panel.retryRequested.connect(self._retry_render_job)
        self.render_jobs_panel.clearFinishedRequested.connect(self.render_jobs.clear_finished)
        layout.addWidget(self.render_jobs_panel)
        return page

    def _on_engine_tab_changed(self, index: int) -> None:
        # The first three tabs are render destinations and persist as the
        # selected engine. The final two tabs execute their existing editor
        # hand-off workflows when opened; their page buttons allow rerunning.
        engine_keys = {0: "ffmpeg", 1: "hyperframes", 2: "gpu_zip"}
        key = engine_keys.get(index)
        if key is not None:
            self.settings.set("export.selected_engine", key)
        elif index == 3:
            self._open_in_capcut()
        elif index == 4:
            self._open_in_scene_builder()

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
                launch_scene_builder(executable, export_dir)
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
        controller = self.ai_video_studio._controller
        if job.engine == "ffmpeg" and job.operation == "native render":
            if controller is not None:
                controller.cancel_render()
                self.render_jobs.update(job_id, status="cancelling", message="Cancellation requested")
            return
        if job.engine == "ffmpeg" and job.operation == "production pipeline":
            if controller is not None:
                controller.cancel_pipeline()
                self.render_jobs.update(job_id, status="cancelling", message="Cancellation requested")
            return
        if job.engine == "hyperframes":
            self.render_jobs.update(job_id, status="cancelling", message="Stopping HyperFrames process")
            self.hyperframes._stop_process()
            return
        if job.engine == "groq" and job.operation == "transcript recovery":
            if controller is not None:
                controller.cancel_transcript_recovery()
                self.render_jobs.update(job_id, status="cancelling", message="Cancellation requested")

    def _cancel_all_render_jobs(self) -> None:
        for job in list(self.render_jobs.all()):
            if job.status in {"queued", "running", "cancelling"}:
                self._cancel_render_job(job.job_id)

    def _retry_render_job(self, job_id: str) -> None:
        job = self.render_jobs.get(job_id)
        if (
            job is None or job.status != "failed"
            or job.engine != "ffmpeg" or job.operation != "native render"
        ):
            return
        from pathlib import Path
        root = Path(job.project_root).expanduser()
        if not root.is_dir():
            QMessageBox.warning(self, "Retry render", "The original project folder is no longer available.")
            return
        controller = self.ai_video_studio._controller
        if controller is None:
            return
        controller.render_project_path.setText(str(root))
        controller.start_render()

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
