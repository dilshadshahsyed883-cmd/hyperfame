"""One Studio workspace that hosts production, scenes, preview and export engines."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QLabel, QStackedWidget, QTabWidget, QVBoxLayout, QWidget
)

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

        self.ai_video_studio = AIStudioHost(project_context, settings, self)
        self.c_builder = CBuilderHost(settings, project_context=project_context, parent=self)
        self.hyperframes = HyperFramesWorkspace(settings, project_context=project_context, parent=self)
        self.browser_preview = BrowserPreviewPanel(project_context, self.hyperframes, self)
        self.gpu_worker = GPUWorkerWorkspace(settings, project_context=project_context, parent=self)

        self.workspace_tabs = QTabWidget(self)
        self.workspace_tabs.setDocumentMode(True)
        self.workspace_tabs.addTab(self.ai_video_studio.studio_widget, "Production")
        self.workspace_tabs.addTab(self.c_builder, "Scenes & Media")
        self.workspace_tabs.addTab(self.browser_preview, "Browser Preview")
        self.workspace_tabs.addTab(self._build_export_panel(), "Render & Export")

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
        self.engine_selector.addItem("Remote GPU Worker", "gpu_worker")
        layout.addWidget(self.engine_selector)

        self.engine_pages = QStackedWidget()
        self.engine_pages.addWidget(self.ai_video_studio.export_widget)
        self.engine_pages.addWidget(self.hyperframes)
        self.engine_pages.addWidget(self.gpu_worker)
        self.engine_selector.currentIndexChanged.connect(self.engine_pages.setCurrentIndex)
        layout.addWidget(self.engine_pages, 1)
        return page

    @property
    def automation_control_widget(self) -> QWidget:
        return self.ai_video_studio.automation_control_widget

    @property
    def ai_video_studio_settings_widget(self) -> QWidget:
        return self.ai_video_studio.settings_widget

    def closeEvent(self, event) -> None:
        if not self.ai_video_studio.close():
            event.ignore()
            return
        self.browser_preview.close()
        self.hyperframes.stop_all_processes()
        super().closeEvent(event)
