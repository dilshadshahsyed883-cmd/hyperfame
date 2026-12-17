"""Isolated HyperFrames engine workspace hosted by the HyperFame UI shell."""

from __future__ import annotations

import json
import re
from pathlib import Path

from PySide6.QtCore import QProcess, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QFrame,
    QScrollArea,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from hyperfame.core.project import PROJECT_FILENAME, load_project
from hyperfame.core.settings import SettingsStore
from hyperfame.core.storage import safe_storage_name, unique_storage_path
from hyperfame.integrations.hyperframes.feature import HyperFramesFeature
from hyperfame.integrations.hyperframes.project_sync import sync_project
from hyperfame.integrations.hyperframes.render_config import HyperFramesRenderConfig


class HyperFramesWorkspace(QWidget):
    """Manage the optional official engine against the shared active project."""

    previewReady = Signal(str)
    previewError = Signal(str)
    previewAvailabilityChanged = Signal()

    def __init__(self, settings: SettingsStore, project_context, parent: QWidget | None = None, render_jobs=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.render_jobs = render_jobs
        self._active_render_job_id: str | None = None
        self._render_output_path: Path | None = None
        self.project_context = project_context
        self.feature = HyperFramesFeature(settings)
        self.current_project_root: Path | None = None
        self.current_project: dict | None = None
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._read_stdout)
        self.process.readyReadStandardError.connect(self._read_stderr)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)
        self.preview_process = QProcess(self)
        self.preview_process.readyReadStandardOutput.connect(self._read_preview_stdout)
        self.preview_process.readyReadStandardError.connect(self._read_preview_stderr)
        self.preview_process.finished.connect(self._preview_process_finished)
        self.preview_process.errorOccurred.connect(self._preview_process_error)
        self._preview_stdout_buffer = ""
        self._preview_url = ""
        self._preview_project_root: Path | None = None
        self._preview_stopping = False
        self._preview_restart_pending = False

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content_widget = QWidget()
        layout = QVBoxLayout(content_widget)
        layout.setContentsMargins(22, 20, 22, 22)
        layout.setSpacing(14)
        scroll.setWidget(content_widget)
        root_layout.addWidget(scroll)

        heading = QLabel("HyperFrames — Official Rendering Engine")
        heading.setStyleSheet("font-size: 19px; font-weight: 700;")
        layout.addWidget(heading)
        layout.addWidget(QLabel(
            "The optional official engine uses the shared Browser Preview. Enable HyperFrames and "
            "sync the active project from Settings; render configuration and actions stay here."
        ))

        project_row = QHBoxLayout()
        self.native_project_status = QLabel("No active HyperFame project.")
        self.native_project_status.setWordWrap(True)
        project_row.addWidget(self.native_project_status, 1)
        layout.addLayout(project_row)

        # These are the only HyperFrames configuration controls. Keep them in
        # Settings while the rendering configuration and actions stay in Export.
        self.settings_panel = QWidget()
        settings_layout = QVBoxLayout(self.settings_panel)
        settings_layout.setContentsMargins(16, 16, 16, 16)
        settings_layout.setSpacing(12)

        self.enable_hyperframes = QCheckBox("Enable HyperFrames feature")
        self.enable_hyperframes.setChecked(self.feature.enabled())
        self.enable_hyperframes.toggled.connect(self._toggle_hyperframes)
        settings_layout.addWidget(self.enable_hyperframes)

        sync_row = QHBoxLayout()
        self.sync_button = QPushButton("Sync Active Project")
        self.sync_button.clicked.connect(self._sync_hyperframes_project)
        sync_row.addWidget(self.sync_button)
        sync_row.addStretch(1)
        settings_layout.addLayout(sync_row)
        settings_layout.addStretch(1)

        self.hyperframes_status = QLabel()
        self.hyperframes_status.setWordWrap(True)
        layout.addWidget(self.hyperframes_status)

        path_row = QHBoxLayout()
        self.hf_project_path = QLineEdit()
        self.hf_project_path.setReadOnly(True)
        self.hf_project_path.setPlaceholderText("The active project's HyperFrames workspace appears here after synchronization")
        path_row.addWidget(self.hf_project_path, 1)
        layout.addLayout(path_row)

        # Render settings are arranged as a compact two-column card so every
        # control remains fully visible at normal desktop window sizes.
        render_group = QGroupBox("Render settings")
        render_group.setObjectName("HyperFramesRenderSettings")
        render_grid = QGridLayout(render_group)
        render_grid.setContentsMargins(16, 18, 16, 14)
        render_grid.setHorizontalSpacing(18)
        render_grid.setVerticalSpacing(12)

        self.hf_format = QComboBox()
        self.hf_format.addItems(["mp4", "webm", "mov", "gif", "png-sequence", "hls"])
        self.hf_quality = QComboBox()
        self.hf_quality.addItems(["looks", "draft", "delivery", "standard", "high"])
        self.hf_fps = QDoubleSpinBox()
        self.hf_fps.setRange(1.0, 240.0)
        self.hf_fps.setDecimals(3)
        self.hf_fps.setValue(30.0)
        self.hf_workers = QSpinBox()
        self.hf_workers.setRange(0, 24)
        self.hf_workers.setSpecialValueText("Auto")
        self.hf_browser_gpu = QCheckBox("Disable browser GPU acceleration")

        for control in (self.hf_format, self.hf_quality, self.hf_fps, self.hf_workers):
            control.setMinimumHeight(36)

        def setting_field(label_text: str, control: QWidget) -> QWidget:
            field = QWidget(render_group)
            field_layout = QVBoxLayout(field)
            field_layout.setContentsMargins(0, 0, 0, 0)
            field_layout.setSpacing(5)
            label = QLabel(label_text)
            label.setObjectName("Muted")
            field_layout.addWidget(label)
            field_layout.addWidget(control)
            return field

        render_grid.addWidget(setting_field("Output format", self.hf_format), 0, 0)
        render_grid.addWidget(setting_field("Quality preset", self.hf_quality), 0, 1)
        render_grid.addWidget(setting_field("Frame rate (FPS)", self.hf_fps), 1, 0)
        render_grid.addWidget(setting_field("Render workers", self.hf_workers), 1, 1)
        render_grid.addWidget(self.hf_browser_gpu, 2, 0, 1, 2)
        render_grid.setColumnStretch(0, 1)
        render_grid.setColumnStretch(1, 1)
        self.render_settings_group = render_group
        render_group.setVisible(False)

        self.render_settings_button = QPushButton("Show Render Settings")
        self.render_settings_button.setCheckable(True)
        self.render_settings_button.setMinimumHeight(34)
        self.render_settings_button.setStyleSheet(
            "text-align: left; padding: 6px 12px; font-weight: 600;"
        )
        self.render_settings_button.toggled.connect(self._toggle_render_settings)
        layout.addWidget(self.render_settings_button)
        layout.addWidget(render_group)

        actions = QHBoxLayout()
        self.check_button = QPushButton("Check Project")
        self.stop_button = QPushButton("Stop Process")
        self.render_button = QPushButton("Render…")
        self.check_button.clicked.connect(self._check_project)
        self.stop_button.clicked.connect(self._stop_process)
        self.render_button.clicked.connect(self._render_project)
        for button in (self.check_button, self.stop_button, self.render_button):
            button.setMinimumHeight(38)
            actions.addWidget(button)
        actions.setSpacing(10)
        layout.addLayout(actions)

        self.hf_output = QPlainTextEdit()
        self.hf_output.setReadOnly(True)
        self.hf_output.setPlaceholderText("HyperFrames CLI output will appear here.")
        self.hf_output.setMinimumHeight(140)
        self.hf_output.setMaximumHeight(220)
        layout.addWidget(self.hf_output)
        layout.addStretch(1)
        self.project_context.projectChanged.connect(self._on_shared_project_changed)
        self.project_context.projectUpdated.connect(self._on_shared_project_updated)
        self._on_shared_project_changed(self.project_context.root, self.project_context.document)
        self._refresh_hyperframes_status()

    def _toggle_render_settings(self, expanded: bool) -> None:
        """Show or hide advanced HyperFrames render options without resetting them."""
        self.render_settings_group.setVisible(expanded)
        self.render_settings_button.setText(
            "Hide Render Settings" if expanded else "Show Render Settings"
        )

    def _on_shared_project_changed(self, root, document) -> None:
        self.stop_embedded_preview()
        self.current_project_root = Path(root) if root else None
        self.current_project = document
        if not self.current_project_root or not self.current_project:
            self.native_project_status.setText("No active HyperFame project. Select one in the main project selector.")
            self.hf_project_path.clear()
            self.sync_button.setEnabled(False)
            self._refresh_hyperframes_status()
            return
        self.native_project_status.setText(
            f"Active project: {document.get('title', self.current_project_root.name)} — {self.current_project_root}"
        )
        saved = document.get("metadata", {}).get("hyperframes", {})
        workspace = saved.get("workspace") if isinstance(saved, dict) else None
        workspace_path = self.current_project_root / workspace if workspace else self.current_project_root / ".hyperfame" / "hyperframes"
        self.hf_project_path.setText(str(workspace_path))
        self.sync_button.setEnabled(True)
        self._refresh_hyperframes_status()

    def _on_shared_project_updated(self, root, document) -> None:
        """Invalidate an embedded preview when the active project's content changes."""
        self.current_project_root = Path(root) if root else None
        self.current_project = document
        self.stop_embedded_preview()
        if self.current_project_root is not None:
            self.native_project_status.setText(
                f"Active project changed: {document.get('title', self.current_project_root.name)}. "
                "Synchronize again before using the official HyperFrames preview or renderer."
            )
        self._refresh_hyperframes_status()
        # BrowserPreviewPanel already observes projectUpdated. Do not emit a
        # second availability event for the same edit; that caused duplicate
        # browser reloads and unnecessary preview-server restarts.
    def _toggle_hyperframes(self, enabled: bool) -> None:
        self.feature.set_enabled(enabled)
        if not enabled:
            self.stop_embedded_preview()
        self._refresh_hyperframes_status()
        self.previewAvailabilityChanged.emit()

    def can_preview(self) -> bool:
        if not self.current_project_root or not self.current_project:
            return False
        status = self.feature.status()
        if not status.enabled or not status.installed:
            return False
        workspace = self.current_project_root / ".hyperfame" / "hyperframes"
        try:
            workspace.resolve().relative_to(self.current_project_root.resolve())
        except (OSError, ValueError):
            return False
        from hyperfame.integrations.hyperframes.project_sync import is_current_sync
        return is_current_sync(workspace, self.current_project)

    def start_embedded_preview(self) -> bool:
        if not self.can_preview():
            return False
        if self.preview_process.state() != QProcess.ProcessState.NotRunning:
            if self._preview_stopping or self._preview_project_root != self.current_project_root:
                self._preview_restart_pending = True
            elif self._preview_url:
                self.previewReady.emit(self._preview_url)
            return True
        workspace = self.current_project_root / ".hyperfame" / "hyperframes"
        try:
            command, project_dir = self.feature.adapter.preview_command(workspace)
        except (OSError, ValueError, RuntimeError) as exc:
            self.previewError.emit(str(exc))
            return False
        self._preview_url = ""
        self._preview_stdout_buffer = ""
        self._preview_project_root = self.current_project_root
        self._preview_stopping = False
        self.preview_process.setWorkingDirectory(str(project_dir))
        self.preview_process.start(command[0], command[1:])
        QTimer.singleShot(20000, self._preview_start_timeout)
        return True

    def _read_preview_stdout(self) -> None:
        chunk = bytes(self.preview_process.readAllStandardOutput()).decode("utf-8", errors="replace")
        self._preview_stdout_buffer += chunk
        while "\n" in self._preview_stdout_buffer:
            line, self._preview_stdout_buffer = self._preview_stdout_buffer.split("\n", 1)
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except ValueError:
                self.hf_output.appendPlainText(line)
                continue
            if not payload.get("ok", False):
                message = payload.get("error", {}).get("message", "Official preview failed to start.")
                self.previewError.emit(str(message))
                continue
            result = payload.get("result", {})
            url = result.get("studioUrl") or result.get("serverUrl")
            if isinstance(url, str) and url.startswith("http://127.0.0.1:"):
                self._preview_url = url
                self.previewReady.emit(url)
                self.hf_output.appendPlainText(f"[Official HyperFrames Studio ready: {url}]")
            else:
                self.previewError.emit("HyperFrames preview did not return a loopback Studio URL.")

    def _read_preview_stderr(self) -> None:
        text = bytes(self.preview_process.readAllStandardError()).decode("utf-8", errors="replace").strip()
        if text:
            self.hf_output.appendPlainText(text)

    def _preview_start_timeout(self) -> None:
        if self.preview_process.state() != QProcess.ProcessState.NotRunning and not self._preview_url:
            self.previewError.emit("Official HyperFrames preview did not become ready within 20 seconds.")

    def _preview_process_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        was_stopping = self._preview_stopping
        self._preview_stopping = False
        self._preview_url = ""
        if not was_stopping and exit_code != 0:
            self.previewError.emit(f"Official HyperFrames preview exited with code {exit_code}.")
        if self._preview_restart_pending:
            self._preview_restart_pending = False
            QTimer.singleShot(0, self.start_embedded_preview)

    def _preview_process_error(self, _error: QProcess.ProcessError) -> None:
        message = self.preview_process.errorString()
        self.hf_output.appendPlainText(f"[HyperFrames preview process error: {message}]")
        self.previewError.emit(message)

    def stop_embedded_preview(self) -> None:
        if self.preview_process.state() == QProcess.ProcessState.NotRunning:
            self._preview_url = ""
            return
        self._preview_stopping = True
        self._preview_url = ""
        self.preview_process.terminate()
        QTimer.singleShot(1800, self._kill_preview_if_running)

    def _kill_preview_if_running(self) -> None:
        if self.preview_process.state() != QProcess.ProcessState.NotRunning:
            self.preview_process.kill()

    def stop_all_processes(self) -> None:
        self.stop_embedded_preview()
        self._stop_process()
    def _refresh_hyperframes_status(self) -> None:
        status = self.feature.status()
        self.hyperframes_status.setText(status.message)
        can_run = self.can_preview()
        if hasattr(self, "sync_button"):
            self.sync_button.setEnabled(self.current_project_root is not None)
        for button in (
            getattr(self, "check_button", None),
            getattr(self, "render_button", None),
        ):
            if button is not None:
                button.setEnabled(can_run)
        if hasattr(self, "stop_button"):
            self.stop_button.setEnabled(
                self.process.state() != QProcess.ProcessState.NotRunning
            )

    def _sync_hyperframes_project(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "HyperFrames", "Open a native HyperFame project first.")
            return
        try:
            result = sync_project(self.current_project_root, self.current_project)
            fps = self.current_project.get("settings", {}).get("fps")
            if fps:
                self.hf_fps.setValue(float(fps))
            self.hf_project_path.setText(str(result.workspace))
            self.settings.set("hyperframes.last_project", str(result.workspace))
            self.hf_output.appendPlainText(
                f"[Synced native timeline: {result.clip_count} clips, "
                f"{result.copied_assets} media files copied]"
            )
            self.hf_output.appendPlainText(f"[Composition: {result.composition_file}]")
            self.project_context.replace_document(self.current_project, persist=False)
        except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "HyperFrames Sync", str(exc))

    def _hyperframes_render_config(self) -> HyperFramesRenderConfig:
        return HyperFramesRenderConfig(
            format=self.hf_format.currentText(),
            fps=self.hf_fps.value(),
            quality=self.hf_quality.currentText(),
            workers=self.hf_workers.value() or None,
            no_browser_gpu=self.hf_browser_gpu.isChecked(),
        )

    def _selected_hf_project(self) -> Path:
        project = self.feature.adapter.project_directory(self.hf_project_path.text())
        self.settings.set("hyperframes.last_project", str(project))
        return project

    def _start_cli(self, command: list[str], working_directory: Path) -> None:
        if self.process.state() != QProcess.ProcessState.NotRunning:
            QMessageBox.information(self, "HyperFrames", "A HyperFrames process is already running.")
            return
        self.hf_output.appendPlainText(f"> {Path(command[0]).name} {' '.join(command[1:])}")
        self.process.setWorkingDirectory(str(working_directory))
        self.process.setProgram(command[0])
        self.process.setArguments(command[1:])
        self.process.start()
        self._refresh_hyperframes_status()

    def _check_project(self) -> None:
        try:
            command, project = self.feature.adapter.check_command(self._selected_hf_project())
            self._start_cli(command, project)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "HyperFrames", str(exc))

    def _render_project(self) -> None:
        try:
            project = self._selected_hf_project()
            render_format = self.hf_format.currentText()
            project_name = safe_storage_name(
                (self.current_project or {}).get("title") or self.current_project_root.name
            )
            if render_format in {"png-sequence", "hls"}:
                output = str(unique_storage_path(f"{project_name}-hyperframes-{render_format}"))
            else:
                output = str(unique_storage_path(f"{project_name}-hyperframes.{render_format}"))
            if self.process.state() != QProcess.ProcessState.NotRunning:
                QMessageBox.information(self, "HyperFrames", "A HyperFrames process is already running.")
                return
            command, working_directory = self.feature.adapter.render_command(
                project, output, config=self._hyperframes_render_config()
            )
            self._render_output_path = Path(output)
            if self.render_jobs is not None:
                self._active_render_job_id = self.render_jobs.create(
                    "hyperframes", "render", str(self.current_project_root),
                    status="running", message="Official HyperFrames render started",
                )
                self.render_jobs.update(
                    self._active_render_job_id, output_path=str(output)
                )
            self._start_cli(command, working_directory)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "HyperFrames", str(exc))

    def _stop_process(self) -> None:
        if self.process.state() == QProcess.ProcessState.NotRunning:
            return
        self.process.terminate()
        if not self.process.waitForFinished(2500):
            self.feature.adapter.stop_process_tree(int(self.process.processId()))
            if self.process.state() != QProcess.ProcessState.NotRunning:
                self.process.kill()
        self.hf_output.appendPlainText("[HyperFrames process stopped]")
        job_id = self._active_render_job_id
        if job_id and self.render_jobs is not None:
            self.render_jobs.update(job_id, status="cancelled", message="Render cancelled by user")
            self._active_render_job_id = None
            self._render_output_path = None
        self._refresh_hyperframes_status()

    def _update_render_progress(self, output: str) -> None:
        """Reflect CLI percentage updates in the shared export queue."""
        job_id = self._active_render_job_id
        if not job_id or self.render_jobs is None or not output:
            return
        matches = re.findall(r"(?<!\d)(\d{1,3})\s*%", output)
        if not matches:
            return
        progress = min(99.0, max(0.0, float(matches[-1])))
        job = self.render_jobs.get(job_id)
        if job is not None and job.status == "running":
            self.render_jobs.update(
                job_id, progress=progress,
                message=f"HyperFrames render {progress:.0f}%",
            )

    def _read_stdout(self) -> None:
        data = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if data:
            self._update_render_progress(data)
            self.hf_output.appendPlainText(data.rstrip())

    def _read_stderr(self) -> None:
        data = bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace")
        if data:
            self._update_render_progress(data)
            self.hf_output.appendPlainText(data.rstrip())

    def _process_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        self.hf_output.appendPlainText(f"[Process finished: exit code {exit_code}]")
        job_id = self._active_render_job_id
        if job_id and self.render_jobs is not None:
            job = self.render_jobs.get(job_id)
            if job is not None and job.status not in {"cancelled", "cancelling"}:
                output = self._render_output_path
                exists = bool(output and (output.is_file() or output.is_dir()))
                if exit_code == 0 and exists:
                    self.render_jobs.update(
                        job_id, status="completed", progress=100,
                        message="HyperFrames render completed", output_path=str(output),
                    )
                else:
                    message = (
                        f"HyperFrames exited with code {exit_code}."
                        if exit_code else "HyperFrames exited successfully but the requested output was not found."
                    )
                    self.render_jobs.update(job_id, status="failed", error=message, message="Render failed")
            self._active_render_job_id = None
            self._render_output_path = None
        self._refresh_hyperframes_status()

    def _process_error(self, _error: QProcess.ProcessError) -> None:
        message = self.process.errorString()
        self.hf_output.appendPlainText(f"[Process error: {message}]")
        job_id = self._active_render_job_id
        if job_id and self.render_jobs is not None:
            self.render_jobs.update(job_id, status="failed", error=message, message="HyperFrames process error")
            self._active_render_job_id = None
            self._render_output_path = None
        self._refresh_hyperframes_status()
