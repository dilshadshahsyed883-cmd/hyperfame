"""One Studio workspace that hosts production, scenes, preview and export engines."""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QTabWidget, QVBoxLayout, QWidget

from hyperfame.core.render_jobs import RenderJobStore
from hyperfame.core.settings import SettingsStore
from hyperfame.modules.ai_video_studio.host import AIStudioHost
from hyperfame.modules.c_builder.host import CBuilderHost
from hyperfame.ui.browser_preview import BrowserPreviewPanel
from hyperfame.ui.gpu_worker_host import GPUWorkerWorkspace
from hyperfame.ui.hyperframes_host import HyperFramesWorkspace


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

        # Keep the planner as one focused workspace. Production Tools and Creative
        # Assets are not separate UI tabs; their backend/MCP capabilities remain
        # available where required by production and export workflows.
        self.workspace_tabs = QTabWidget(self)
        self.workspace_tabs.setDocumentMode(True)
        self.workspace_tabs.addTab(self.c_builder, "1. Timeline Planner")
        self.workspace_tabs.addTab(self.browser_preview, "2. Preview")
        self.workspace_tabs.addTab(self._build_export_panel(), "3. Prepare ZIP")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.workspace_tabs)

    def _build_export_panel(self) -> QWidget:
        """Expose only local ZIP preparation; website upload is a manual user step."""
        return self.gpu_worker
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
