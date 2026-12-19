"""Prepare an original-format Concat GPU ZIP for manual website upload."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from hyperfame.core.diagnostic_logs import event as diagnostic_event
from hyperfame.core.settings import SettingsStore
from hyperfame.core.storage import safe_storage_name, unique_storage_path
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
                key: metadata.get(key)
                for key in ("concat_bridge", "c_builder", "creative_assets")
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
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        details = QVBoxLayout()
        details.setSpacing(4)
        self.bundle_path_edit = QLineEdit()
        self.bundle_path_edit.setReadOnly(True)
        self.bundle_path_edit.setPlaceholderText("GPU ZIP output destination")
        self.bundle_path_edit.setMinimumHeight(34)
        details.addWidget(self.bundle_path_edit)

        # Status text is retained for diagnostics and task feedback, but kept
        # out of the compact Export Queue row to remove idle helper copy.
        self.bundle_status = QLabel("No ZIP prepared.")
        self.bundle_status.setObjectName("Muted")
        self.bundle_status.setWordWrap(True)
        self.bundle_status.hide()

        self.progress_label = QLabel("Ready")
        self.progress_label.setWordWrap(True)
        self.progress_label.setObjectName("Muted")
        self.progress_label.hide()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedWidth(110)
        self.progress_bar.setFixedHeight(20)
        self.progress_bar.hide()
        layout.addLayout(details, 1)
        layout.addWidget(self.progress_bar, 0, Qt.AlignmentFlag.AlignVCenter)

        self.prepare_button = QPushButton("Prepare GPU ZIP")
        self.prepare_button.setMinimumHeight(34)
        self.prepare_button.setFixedWidth(160)
        self.prepare_button.clicked.connect(self._prepare_bundle)
        layout.addWidget(self.prepare_button)

    @property
    def is_busy(self) -> bool:
        return self._task is not None and self._task.isRunning()

    def _run_task(self, operation: Callable, on_success: Callable) -> None:
        if self.is_busy:
            QMessageBox.information(self, "Prepare GPU ZIP", "ZIP preparation is already running.")
            return
        self.prepare_button.setEnabled(False)
        self.progress_bar.show()
        self._task = _TaskRunner(operation, self)
        self._task.progress.connect(self._on_progress)
        self._task.succeeded.connect(on_success)
        self._task.failed.connect(self._on_task_failed)
        self._task.finished.connect(self._on_task_finished)
        diagnostic_event("gpu.zip", "ZIP preparation started")
        self._diagnostic_progress = None
        self._task.start()

    def _on_progress(self, value: int, message: str) -> None:
        self.progress_bar.setValue(max(0, min(100, value)))
        self.progress_label.setText(message)
        state = (value // 10, message)
        if getattr(self, "_diagnostic_progress", None) != state:
            self._diagnostic_progress = state
            diagnostic_event("gpu.zip", "%s%% · %s", value, message)

    def _on_task_failed(self, message: str) -> None:
        diagnostic_event("gpu.zip", "%s", message, level=40)
        self.progress_label.setText("ZIP preparation failed.")
        self.bundle_status.setText(message)
        QMessageBox.warning(self, "Prepare GPU ZIP", message)

    def _on_task_finished(self) -> None:
        self._task = None
        self.progress_bar.hide()
        self.prepare_button.setEnabled(bool(self.current_project_root))

    def _prepare_bundle(self) -> None:
        root, project = self.project_provider()
        if root is None or project is None:
            QMessageBox.information(self, "Prepare GPU ZIP", "Open a HyperFame project first.")
            return

        root = Path(root)
        project_snapshot = copy.deepcopy(project)
        default_name = f"{safe_storage_name(project.get('title') or root.name)}-gpu.zip"
        destination = unique_storage_path(default_name)

        self.progress_bar.setValue(0)
        self.progress_label.setText("Converting and packaging project…")
        self.bundle_status.setText("Preparing the original-format Concat ZIP…")

        def success(result):
            diagnostic_event("gpu.zip", "ZIP prepared successfully")
            self.bundle_path = result["path"]
            self.bundle_path_edit.setText(self.bundle_path)
            self.settings.set("gpu_worker.last_bundle", self.bundle_path)
            self.bundle_project_root = str(root.resolve())
            self.bundle_project_fingerprint = self._project_fingerprint(project_snapshot)
            self.settings.set("gpu_worker.bundle_project_root", self.bundle_project_root)
            self.settings.set("gpu_worker.bundle_project_fingerprint", self.bundle_project_fingerprint)
            active_root, active_project = self.project_provider()
            self.set_active_project(active_root, active_project)
            if not self._bundle_matches_active_project():
                self.progress_label.setText("ZIP does not match the active project. Prepare a new ZIP.")
                self.progress_bar.setValue(0)
                return
            self.bundle_status.setText(
                f"ZIP prepared successfully · {result['files']} media files · "
                f"{result['references']} references. Upload this file manually on your website."
            )
            self.progress_bar.setValue(100)
            self.progress_label.setText("ZIP ready")

        self._run_task(
            lambda progress: prepare_project_bundle(root, project_snapshot, destination, progress=progress),
            success,
        )

    def _bundle_matches_active_project(self) -> bool:
        return bool(
            self.current_project_root and self.bundle_path and Path(self.bundle_path).is_file()
            and self.bundle_project_root == self.current_project_root
            and self.bundle_project_fingerprint == self.current_project_fingerprint
        )
