"""PySide6 workspace for preparing and submitting original Concat GPU bundles."""
from __future__ import annotations

import copy
import hashlib
import json
import uuid
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from hyperfame.core.settings import SettingsStore
from .bundle import prepare_project_bundle, read_bundle_manifest
from .client import GPUWorkerClient, GPUWorkerError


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
    def __init__(self, settings: SettingsStore, project_provider: Callable, parent=None, render_jobs=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.render_jobs = render_jobs
        self.project_provider = project_provider
        self._task: _TaskRunner | None = None
        self.bundle_path = str(settings.get("gpu_worker.last_bundle", "") or "")
        self.bundle_project_root = str(settings.get("gpu_worker.bundle_project_root", "") or "")
        self.bundle_project_fingerprint = str(settings.get("gpu_worker.bundle_project_fingerprint", "") or "")
        self.current_project_root = ""
        self.current_project_fingerprint = ""
        self.jobs = list(settings.get("gpu_worker.jobs", []) or [])
        saved_job_roots = settings.get("gpu_worker.job_project_roots", {}) or {}
        self.job_project_roots = dict(saved_job_roots) if isinstance(saved_job_roots, dict) else {}
        self._build_ui()
        if self.bundle_path and Path(self.bundle_path).is_file():
            self.bundle_path_edit.setText(self.bundle_path)
            self.bundle_status.setText("Previously prepared ZIP is available.")
        self._refresh_jobs_table()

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
        payload = json.dumps(render_inputs, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def set_active_project(self, root, project) -> None:
        self.current_project_root = str(Path(root).expanduser().resolve()) if root and project else ""
        self.current_project_fingerprint = self._project_fingerprint(project) if project else ""
        active = bool(self.current_project_root)
        self.prepare_button.setEnabled(active)
        bundle_matches = self._bundle_matches_active_project()
        self.validate_button.setEnabled(bundle_matches)
        self.upload_button.setEnabled(bundle_matches)
        if self.bundle_path and not bundle_matches:
            self.bundle_status.setText(
                "Prepared ZIP belongs to another project or an older project revision. Prepare it again."
            )
        elif bundle_matches:
            self.bundle_status.setText("Prepared ZIP matches the active project revision.")
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Scene Builder CUDA / NVENC GPU Worker"))

        form = QFormLayout()
        self.endpoint_edit = QLineEdit(str(self.settings.get("gpu_worker.base_url", "") or ""))
        self.token_edit = QLineEdit()
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_edit.setPlaceholderText("Worker Bearer token (kept in memory only)")
        form.addRow("Worker URL", self.endpoint_edit)
        form.addRow("Bearer token", self.token_edit)
        layout.addLayout(form)

        actions = QHBoxLayout()
        self.connect_button = QPushButton("Check Connection")
        self.prepare_button = QPushButton("Prepare GPU ZIP")
        self.validate_button = QPushButton("Validate ZIP")
        self.upload_button = QPushButton("Upload & Render")
        for button in (self.connect_button, self.prepare_button, self.validate_button, self.upload_button):
            actions.addWidget(button)
        layout.addLayout(actions)

        self.worker_status = QLabel("Worker not checked.")
        self.worker_status.setWordWrap(True)
        layout.addWidget(self.worker_status)

        self.bundle_path_edit = QLineEdit()
        self.bundle_path_edit.setReadOnly(True)
        self.bundle_status = QLabel("No GPU ZIP prepared.")
        layout.addWidget(QLabel("Prepared original-format Concat ZIP"))
        layout.addWidget(self.bundle_path_edit)
        layout.addWidget(self.bundle_status)

        job_actions = QHBoxLayout()
        self.refresh_button = QPushButton("Refresh Jobs")
        self.cancel_button = QPushButton("Cancel Selected")
        self.download_button = QPushButton("Download MP4")
        for button in (self.refresh_button, self.cancel_button, self.download_button):
            job_actions.addWidget(button)
        layout.addLayout(job_actions)

        self.jobs_table = QTableWidget(0, 5)
        self.jobs_table.setHorizontalHeaderLabels(["Job ID", "State", "Progress / Metrics", "Output", "Error"])
        self.jobs_table.horizontalHeader().setStretchLastSection(True)
        self.jobs_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.jobs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(QLabel("Render queue (jobs submitted from this HyperFame installation)"))
        layout.addWidget(self.jobs_table, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_label = QLabel("Idle")
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.progress_label)

        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(1000)
        layout.addWidget(QLabel("Worker and job logs"))
        layout.addWidget(self.logs, 1)

        self.connect_button.clicked.connect(self._check_connection)
        self.prepare_button.clicked.connect(self._prepare_bundle)
        self.validate_button.clicked.connect(self._validate_bundle)
        self.upload_button.clicked.connect(self._upload_bundle)
        self.refresh_button.clicked.connect(self._refresh_jobs)
        self.cancel_button.clicked.connect(self._cancel_selected)
        self.download_button.clicked.connect(self._download_selected)

    def _client(self) -> GPUWorkerClient:
        endpoint = self.endpoint_edit.text().strip()
        self.settings.set("gpu_worker.base_url", endpoint)
        return GPUWorkerClient(endpoint, self.token_edit.text())

    def _log(self, message: str) -> None:
        self.logs.appendPlainText(message)

    @property
    def is_busy(self) -> bool:
        return self._task is not None and self._task.isRunning()
    def _run_task(self, operation: Callable, on_success: Callable) -> None:
        if self._task is not None and self._task.isRunning():
            QMessageBox.information(self, "GPU Worker", "Another GPU Worker operation is running.")
            return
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
        self.progress_label.setText("Operation failed.")
        self._log("[ERROR] " + message)
        QMessageBox.warning(self, "GPU Worker", message)

    def _on_task_finished(self) -> None:
        self._task = None

    def _check_connection(self) -> None:
        try:
            client = self._client()
        except GPUWorkerError as exc:
            QMessageBox.warning(self, "GPU Worker", str(exc))
            return
        self.progress_label.setText("Checking worker connection…")
        def success(info):
            capabilities = info["capabilities"]
            hardware = info.get("hardware") or {}
            concurrency = info.get("concurrency") or {}
            diagnostics = info.get("diagnostics") or {}
            contract = capabilities.get("render_contract") or {}
            self.worker_status.setText(
                f"Connected · {info['health'].get('engine', 'GPU worker')} · "
                f"API {capabilities.get('api_version', '?')} · "
                f"render modes: {', '.join(capabilities.get('render_modes', []))} · "
                f"GPU: {hardware.get('gpu_model', 'not reported')} · "
                f"FFmpeg: {diagnostics.get('ffmpeg_available', 'unknown')} · "
                f"contract: {contract.get('id', 'unknown')} v{contract.get('version', '?')} · "
                f"active jobs: {concurrency.get('active_jobs', '?')} · "
                f"source: {capabilities.get('source_sha', 'unknown')}"
            )
            self._log("Worker connection and authenticated capability checks succeeded.")
        self._run_task(lambda _progress: client.connection_info(), success)

    def _prepare_bundle(self) -> None:
        root, project = self.project_provider()
        if root is None or project is None:
            QMessageBox.information(self, "GPU Worker", "Open a HyperFame project first.")
            return
        root = Path(root)
        project_snapshot = copy.deepcopy(project)
        default_name = str(project.get("title", root.name)).strip().replace("/", "-") + "-gpu.zip"
        default_path = root / "exports" / default_name
        destination, _ = QFileDialog.getSaveFileName(
            self, "Prepare original Concat GPU ZIP", str(default_path), "ZIP archives (*.zip)"
        )
        if not destination:
            return
        if not destination.lower().endswith(".zip"):
            destination += ".zip"
        self.progress_bar.setValue(0)
        self.progress_label.setText("Converting and packaging project…")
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
            if self._bundle_matches_active_project():
                self.bundle_status.setText(
                    f"Original ZIP round-trip verified · {result['files']} media files · "
                    f"{result['references']} references · contract "
                    f"{result.get('render_contract', {}).get('id', 'not declared')} v"
                    f"{result.get('render_contract', {}).get('version', '?')}"
                )
            else:
                self.bundle_status.setText(
                    "ZIP prepared for the previous project revision. Prepare again for the currently active project."
                )
            self._log(f"Prepared GPU ZIP: {self.bundle_path}")
            self._log("ZIP was packed and restored by the pinned original project_bundle.py.")
        self._run_task(
            lambda _progress: prepare_project_bundle(root, project_snapshot, destination),
            success,
        )

    def _validate_bundle(self) -> None:
        if not self._bundle_matches_active_project():
            QMessageBox.information(self, "GPU Worker", "Prepare a ZIP for the current active project revision first.")
            return
        path = Path(self.bundle_path)
        if not path.is_file():
            QMessageBox.information(self, "GPU Worker", "Prepare or select a GPU ZIP first.")
            return
        try:
            manifest = read_bundle_manifest(path)
            client = self._client()
        except (OSError, ValueError, GPUWorkerError) as exc:
            QMessageBox.warning(self, "GPU Worker", str(exc))
            return
        self.progress_label.setText("Validating Concat project against the connected worker…")
        def success(result):
            self.bundle_status.setText(
                f"Worker schema validation passed · {result.get('profile', 'GPU profile')} · "
                f"{result.get('project_bytes', '?')} manifest bytes."
            )
            self._log("Original worker /api/validate accepted the Concat project manifest.")
        self._run_task(lambda _progress: client.validate_manifest(manifest), success)

    def _upload_bundle(self) -> None:
        if not self._bundle_matches_active_project():
            QMessageBox.information(self, "GPU Worker", "Prepare a ZIP for the current active project revision first.")
            return
        path = Path(self.bundle_path)
        if not path.is_file():
            QMessageBox.information(self, "GPU Worker", "Prepare a GPU ZIP first.")
            return
        try:
            manifest = read_bundle_manifest(path)
            client = self._client()
        except (OSError, ValueError, GPUWorkerError) as exc:
            QMessageBox.warning(self, "GPU Worker", str(exc))
            return
        pending_id = str(self.settings.get("gpu_worker.pending_job_id", "") or "")
        pending_bundle = str(self.settings.get("gpu_worker.pending_bundle", "") or "")
        job_id = pending_id if pending_id and pending_bundle == str(path) else uuid.uuid4().hex
        self.settings.set("gpu_worker.pending_job_id", job_id)
        self.settings.set("gpu_worker.pending_bundle", str(path))
        self.progress_bar.setValue(0)
        self.progress_label.setText("Validating ZIP before resumable upload…")
        def operation(progress):
            client.validate_manifest(manifest)
            return client.upload_resumable(job_id, path, render_mode="cuda-hybrid-v1", progress=progress)
        def success(result):
            if job_id not in self.jobs:
                self.jobs.append(job_id)
                self.settings.set("gpu_worker.jobs", self.jobs)
            self.job_project_roots[job_id] = self.bundle_project_root
            self.settings.set("gpu_worker.job_project_roots", self.job_project_roots)
            self.settings.set("gpu_worker.pending_job_id", "")
            self.settings.set("gpu_worker.pending_bundle", "")
            self.bundle_status.setText("Worker validation passed; resumable upload completed.")
            self._log(f"Job {job_id}: {result.get('state', 'accepted')}")
            self._record_shared_remote_job(job_id, result)
            self._refresh_jobs_table({job_id: result})
        self._run_task(operation, success)

    def _selected_job_id(self) -> str | None:
        row = self.jobs_table.currentRow()
        if row < 0 or self.jobs_table.item(row, 0) is None:
            return None
        return self.jobs_table.item(row, 0).text()

    def _bundle_matches_active_project(self) -> bool:
        return bool(
            self.current_project_root and self.bundle_path and Path(self.bundle_path).is_file()
            and self.bundle_project_root == self.current_project_root
            and self.bundle_project_fingerprint == self.current_project_fingerprint
        )
    def _record_shared_remote_job(self, job_id: str, status: dict) -> None:
        if self.render_jobs is None:
            return
        root = self.job_project_roots.get(job_id, self.bundle_project_root)
        state = str(status.get("state", "queued")).casefold()
        state_map = {
            "accepted": "queued", "pending": "queued", "queued": "queued",
            "running": "running", "processing": "running",
            "completed": "completed", "complete": "completed",
            "failed": "failed", "error": "failed",
            "cancelled": "cancelled", "canceled": "cancelled",
            "unavailable": "unknown", "unknown": "unknown",
        }
        normalized = state_map.get(state, "unknown")
        progress = status.get("progress_percent", status.get("progress"))
        if not isinstance(progress, (int, float)):
            progress = None
        error = str(status.get("error", ""))
        message = str(status.get("message") or status.get("state") or "Remote job accepted")
        store_id = f"gpu-worker:{job_id}"
        existing = self.render_jobs.get(store_id)
        if state in {"unavailable", "unknown"} and existing is not None:
            self.render_jobs.update(
                store_id,
                message="Remote status temporarily unavailable",
                error=error or message,
            )
            return
        if existing is None:
            self.render_jobs.create(
                "gpu_worker", "remote render", str(root or ""), job_id=store_id,
                external_id=job_id, status=normalized, message=message,
            )
        changes = {"status": normalized, "message": message, "error": error}
        if progress is not None:
            changes["progress"] = max(0.0, min(100.0, float(progress)))
        output_path = status.get("output_path") or status.get("output_file")
        if output_path:
            changes["output_path"] = str(output_path)
        self.render_jobs.update(store_id, **changes)
    def _refresh_jobs_table(self, statuses: dict | None = None) -> None:
        statuses = statuses or {}
        self.jobs_table.setRowCount(len(self.jobs))
        for row, job_id in enumerate(self.jobs):
            status = statuses.get(job_id, {})
            progress = status.get("progress_percent", status.get("progress"))
            if isinstance(progress, (int, float)):
                progress_label = f"{progress:.0f}%"
            elif status.get("rendered_frames"):
                progress_label = (
                    f"{status.get('rendered_frames')} frames · "
                    f"{status.get('average_fps', '?')} fps"
                )
            else:
                progress_label = str(status.get("state", "not refreshed"))
            values = [
                job_id,
                str(status.get("state", "not refreshed")),
                progress_label,
                str(status.get("output_size", "")),
                str(status.get("error", "")),
            ]
            for column, value in enumerate(values):
                self.jobs_table.setItem(row, column, QTableWidgetItem(value))

    def _refresh_jobs(self) -> None:
        if not self.jobs:
            self._refresh_jobs_table()
            self._log("No locally tracked GPU jobs.")
            return
        try:
            client = self._client()
        except GPUWorkerError as exc:
            QMessageBox.warning(self, "GPU Worker", str(exc))
            return
        def operation(_progress):
            result = {}
            for job_id in self.jobs:
                try:
                    result[job_id] = client.job_status(job_id)
                except GPUWorkerError as exc:
                    result[job_id] = {"state": "unavailable", "error": str(exc)}
            return result
        def success(result):
            self._refresh_jobs_table(result)
            for job_id, status in result.items():
                self._record_shared_remote_job(job_id, status)
                state = status.get("state", "unknown")
                self._log(f"Job {job_id}: {state}" + (f" — {status['error']}" if status.get("error") else ""))
        self._run_task(operation, success)

    def _cancel_selected(self) -> None:
        job_id = self._selected_job_id()
        if not job_id:
            QMessageBox.information(self, "GPU Worker", "Select a tracked job first.")
            return
        try:
            client = self._client()
        except GPUWorkerError as exc:
            QMessageBox.warning(self, "GPU Worker", str(exc))
            return
        def success(result):
            self._record_shared_remote_job(job_id, result)
            self._refresh_jobs_table({job_id: result})
            self._log(f"Job {job_id}: {result.get('state', 'cancellation requested')}")
        self._run_task(lambda _progress: client.cancel_job(job_id), success)

    def _download_selected(self) -> None:
        job_id = self._selected_job_id()
        if not job_id:
            QMessageBox.information(self, "GPU Worker", "Select a tracked job first.")
            return
        destination, _ = QFileDialog.getSaveFileName(
            self, "Download rendered MP4", str(Path.home() / (job_id + ".mp4")),
            "MP4 video (*.mp4)",
        )
        if not destination:
            return
        if not destination.lower().endswith(".mp4"):
            destination += ".mp4"
        try:
            client = self._client()
        except GPUWorkerError as exc:
            QMessageBox.warning(self, "GPU Worker", str(exc))
            return
        def success(result):
            if self.render_jobs is not None:
                store_id = f"gpu-worker:{job_id}"
                if self.render_jobs.get(store_id) is not None:
                    self.render_jobs.update(store_id, status="completed", progress=100, output_path=str(result), message="Remote render downloaded")
            self._log(f"Rendered MP4 downloaded: {result}")
            QMessageBox.information(self, "GPU Worker", f"Output saved to:\n{result}")
        self._run_task(lambda _progress: client.download_output(job_id, destination), success)
