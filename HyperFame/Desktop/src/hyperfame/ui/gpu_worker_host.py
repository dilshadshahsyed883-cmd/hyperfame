"""Remote GPU Worker adapter hosted by the unified Studio export panel."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from hyperfame.core.settings import SettingsStore
from hyperfame.integrations.gpu_worker.page import GPUWorkerPage


class GPUWorkerWorkspace(QWidget):
    """Keep the original remote worker page while using HyperFame's active project."""

    def __init__(self, settings: SettingsStore, project_context, parent: QWidget | None = None, render_jobs=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.render_jobs = render_jobs
        self.project_context = project_context

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)
        self.project_status = QLabel("No active HyperFame project.")
        self.project_status.setWordWrap(True)
        root.addWidget(self.project_status)

        self.worker_page = GPUWorkerPage(settings, self._current_project, render_jobs=render_jobs)
        root.addWidget(self.worker_page, 1)
        self.project_context.projectChanged.connect(self._on_project_changed)
        self.project_context.projectUpdated.connect(self._on_project_changed)
        self._on_project_changed(self.project_context.root, self.project_context.document)

    def _current_project(self):
        return self.project_context.root, self.project_context.document

    def _on_project_changed(self, project_root, project) -> None:
        if not project_root or not project:
            self.project_status.setText("Open a project in HyperFame before preparing a GPU render.")
            self.worker_page.set_active_project(None, None)
            return
        self.project_status.setText(
            f"Active project: {project.get('title', project_root.name)} · {project_root}"
        )
        self.worker_page.set_active_project(project_root, project)
