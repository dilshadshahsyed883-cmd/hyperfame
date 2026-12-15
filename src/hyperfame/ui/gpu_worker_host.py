"""Project-aware host for the original Scene Builder GPU Worker page."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from hyperfame.core.project import load_project
from hyperfame.core.settings import SettingsStore
from hyperfame.integrations.gpu_worker.page import GPUWorkerPage


class GPUWorkerWorkspace(QWidget):
    """Expose project selection while leaving the original worker page intact."""

    def __init__(self, settings: SettingsStore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._project_root: Path | None = None
        self._project: dict | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        project_row = QHBoxLayout()
        project_copy = QVBoxLayout()
        title = QLabel("Active HyperFame project")
        title.setStyleSheet("font-weight: 650;")
        self.project_status = QLabel("Choose a saved HyperFame project before preparing a GPU ZIP.")
        self.project_status.setWordWrap(True)
        self.project_status.setObjectName("Muted")
        project_copy.addWidget(title)
        project_copy.addWidget(self.project_status)
        project_row.addLayout(project_copy, 1)

        self.choose_project_button = QPushButton("Open Project Folder…")
        self.choose_project_button.clicked.connect(self._choose_project)
        project_row.addWidget(self.choose_project_button)
        root.addLayout(project_row)

        self.worker_page = GPUWorkerPage(settings, self._current_project)
        root.addWidget(self.worker_page, 1)

        saved_root = str(settings.get("gpu_worker.project_root", "") or "").strip()
        if saved_root and Path(saved_root).is_dir():
            try:
                self._load_project(saved_root, persist=False)
            except (OSError, ValueError) as exc:
                self.project_status.setText(f"Previously selected project could not be loaded: {exc}")

    def _current_project(self):
        return self._project_root, self._project

    def _choose_project(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Open HyperFame Project Folder", str(Path.home())
        )
        if not folder:
            return
        try:
            self._load_project(folder, persist=True)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Open HyperFame Project", str(exc))

    def _load_project(self, folder: str | Path, *, persist: bool) -> None:
        project_root, project = load_project(folder)
        self._project_root = project_root
        self._project = project
        self.project_status.setText(
            f"{project.get('title', project_root.name)}  ·  {project_root}"
        )
        if persist:
            self.settings.set("gpu_worker.project_root", str(project_root))
