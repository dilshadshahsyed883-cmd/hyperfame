"""Prepare an original-format Concat GPU ZIP for manual website upload."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from hyperfame.core.settings import SettingsStore
from .bundle import prepare_project_bundle


class _TaskRunner(QThread):
    progress = Signal(int, str)
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, operation: Callable, parent=None) -> None:
        super().__init__(parent)
        self.operation = operation

    def run(self) -> None:
        try:
            self.succeeded.emit(self.operation(self.progress.emit))
        except Exception as exc:
            self.failed.emit(str(exc))


class GPUWorkerPage(QWidget):
    """Create a worker-compatible ZIP; the user uploads it manually on the website."""

    def __init__(self, settings: SettingsStore, project_provider: Callable, parent=None, render_jobs=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.project_provider = project_provider
        self._task: _TaskRunner | None = None
        self.bundle_path = str(settings.get("gpu_worker.last_bundle", "") or "")
        self.bundle_project_root = str(settings.get("gpu_worker.bundle_project_root", "") or "")
        self.bundle_project_fingerprint = str(settings.get("gpu_worker.bundle_project_fingerprint", "") or "")
        self.current_project_root = ""
        self.current_project_fingerprint = ""
        self._build_ui()
        if self.bundle_path and Path(self.bundle_path).is_file():
            self.bundle_path_edit.setText(self.bundle_path)
            self.bundle_status.setText("Previously prepared ZIP found.")
        self.set_active_project(*self.project_provider())

    @staticmethod
    def _project_fingerprint(project: dict) -> str:
        # Match the actual adapter inputs; display-only metadata must not stale a valid ZIP.
        render_inputs = {
            key: project.get(key)
            for key in ("schema_version", "settings", "assets", "timeline")
        }
        metadata = project.get("metadata", {})
        if isinstance(metadata, dict):
            render_inputs["metadata"] = {
                key: metadata.get(key) for key in ("concat_bridge", "c_builder")
            }
        payload = json.dumps(
            render_inputs, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def set_active_project(self, root, project) -> None:
        self.current_project_root = str(Path(root).expanduser().resolve()) if root and project else ""
        self.current_project_fingerprint = self._project_fingerprint(project) if project else ""
        self.prepare_button.setEnabled(bool(self.current_project_root) and not self.is_busy)
        if not self.current_project_root:
            self.bundle_status.setText("Open a HyperFame project before preparing a ZIP.")
        elif self._bundle_matches_active_project():
            self.bundle_status.setText("Prepared ZIP matches the active project revision.")
        elif self.bundle_path:
            self.bundle_status.setText("The existing ZIP is outdated or belongs to another project. Prepare a new ZIP.")

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        heading = QLabel("Prepare GPU ZIP")
        heading.setStyleSheet("font-size: 18px; font-weight: 700;")
        layout.addWidget(heading)
        layout.addWidget(QLabel(
            "Create a ZIP in the original Scene Builder Concat format. "
            "After preparation, upload the ZIP manually through your HyperFame website."
        ))

        self.prepare_button = QPushButton("Prepare GPU ZIP")
        self.prepare_button.setMinimumHeight(38)
        layout.addWidget(self.prepare_button)

        layout.addWidget(QLabel("Prepared ZIP file"))
        self.bundle_path_edit = QLineEdit()
        self.bundle_path_edit.setReadOnly(True)
        self.bundle_path_edit.setPlaceholderText("The ZIP file location will appear here.")
        layout.addWidget(self.bundle_path_edit)

        self.bundle_status = QLabel("No ZIP prepared.")
        self.bundle_status.setWordWrap(True)
        layout.addWidget(self.bundle_status)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        self.progress_label = QLabel("Ready")
        layout.addWidget(self.progress_label)
        layout.addStretch(1)

        self.prepare_button.clicked.connect(self._prepare_bundle)

    @property
    def is_busy(self) -> bool:
        return self._task is not None and self._task.isRunning()

    def _run_task(self, operation: Callable, on_success: Callable) -> None:
        if self.is_busy:
            QMessageBox.information(self, "Prepare GPU ZIP", "ZIP preparation is already running.")
            return
        self.prepare_button.setEnabled(False)
        self._task = _TaskRunner(operation, self)
        self._task.progress.connect(self._on_progress)
        self._task.succeeded.connect(on_success)
        self._task.failed.connect(self._on_task_failed)
        self._task.finished.connect(self._on_task_finished)
        self._task.start()

    def _on_progress(self, value: int, message: str) -> None:
        self.progress_bar.setValue(max(0, min(100, value)))
        self.progress_label.setText(message)

    def _on_task_failed(self, message: str) -> None:
        self.progress_label.setText("ZIP preparation failed.")
        self.bundle_status.setText(message)
        QMessageBox.warning(self, "Prepare GPU ZIP", message)

    def _on_task_finished(self) -> None:
        self._task = None
        self.prepare_button.setEnabled(bool(self.current_project_root))

    def _prepare_bundle(self) -> None:
        root, project = self.project_provider()
        if root is None or project is None:
            QMessageBox.information(self, "Prepare GPU ZIP", "Open a HyperFame project first.")
            return

        root = Path(root)
        project_snapshot = copy.deepcopy(project)
        default_name = str(project.get("title", root.name)).strip().replace("/", "-") + "-gpu.zip"
        default_path = root / "exports" / default_name
        destination, _ = QFileDialog.getSaveFileName(
            self, "Prepare original-format GPU ZIP", str(default_path), "ZIP archives (*.zip)"
        )
        if not destination:
            return
        if not destination.lower().endswith(".zip"):
            destination += ".zip"

        self.progress_bar.setValue(0)
        self.progress_label.setText("Converting and packaging project…")
        self.bundle_status.setText("Preparing the original-format Concat ZIP…")

        def success(result):
            self.bundle_path = result["path"]
            self.bundle_path_edit.setText(self.bundle_path)
            self.settings.set("gpu_worker.last_bundle", self.bundle_path)
            self.bundle_project_root = str(root.resolve())
            self.bundle_project_fingerprint = self._project_fingerprint(project_snapshot)
            self.settings.set("gpu_worker.bundle_project_root", self.bundle_project_root)
            self.settings.set("gpu_worker.bundle_project_fingerprint", self.bundle_project_fingerprint)
            active_root, active_project = self.project_provider()
            self.set_active_project(active_root, active_project)
            self.bundle_status.setText(
                f"ZIP prepared successfully · {result['files']} media files · "
                f"{result['references']} references. Upload this file manually on your website."
            )
            self.progress_bar.setValue(100)
            self.progress_label.setText("ZIP ready")

        self._run_task(
            lambda _progress: prepare_project_bundle(root, project_snapshot, destination),
            success,
        )

    def _bundle_matches_active_project(self) -> bool:
        return bool(
            self.current_project_root and self.bundle_path and Path(self.bundle_path).is_file()
            and self.bundle_project_root == self.current_project_root
            and self.bundle_project_fingerprint == self.current_project_fingerprint
        )
