"""Isolated HyperFrames engine workspace hosted by the HyperFame UI shell."""

from __future__ import annotations

from hyperfame.core.diagnostic_logs import event as diagnostic_event
import json
import re
import tempfile
import uuid
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from hyperfame.core.project import load_project, save_project
from hyperfame.core.cache import temporary_project_dir
from hyperfame.core.settings import SettingsStore
from hyperfame.integrations.hyperframes.segments import discover_segments, prepare_segment, insert_segment, validate_video
from hyperfame.integrations.hyperframes.feature import HyperFramesFeature, HyperFramesStatus
from hyperfame.integrations.hyperframes.project_sync import is_current_sync, sync_project, _nested_compositions_fingerprint, WORKSPACE_DIRECTORY
from hyperfame.integrations.hyperframes.render_config import HyperFramesRenderConfig
from hyperfame.integrations.hyperframes.progress import RenderProgress


def summarize_segment_cli_failure(output: str, exit_code: int | None = None, process_error: str = "") -> str:
    """Keep real CLI diagnostics visible in the persisted queue error tooltip."""
    clean = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    lines = [line.strip() for line in clean.replace("\r", "\n").splitlines() if line.strip()]
    base = process_error or f"HyperFrames exited with code {exit_code}."
    if not lines:
        return base
    relevant = [line for line in lines if not line.startswith("@hf-diagnostic") and re.search(r"\berror\b|\bfailed\b|\bfix:|✗|×|exception|ENOENT", line, re.I)]
    detail = (relevant or lines)[-1][:600]
    tail = "\n".join(lines)[-6000:]
    return f"{detail} ({base})\n\nCLI output:\n{tail}"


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
        self._pending_segments = []
        self._segment_target = None
        self._segment_temp = None
        self._segment_source_revision = None
        self._segment_cli_log = ""
        self._render_monitor: RenderProgress | None = None
        self._render_monitor_timer = QTimer(self)
        self._render_monitor_timer.setInterval(1000)
        self._render_monitor_timer.timeout.connect(self._publish_render_progress)
        self._cancelled = False
        self.project_context = project_context
        self.feature = HyperFramesFeature(settings)
        self.current_project_root: Path | None = None
        self.current_project: dict | None = None
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("HYPERFRAMES_NO_TELEMETRY", "1")
        environment.insert("DO_NOT_TRACK", "1")
        self.process = QProcess(self)
        self.process.setProcessEnvironment(environment)
        self.process.readyReadStandardOutput.connect(self._read_stdout)
        self.process.readyReadStandardError.connect(self._read_stderr)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)
        self.preview_process = QProcess(self)
        self.preview_process.setProcessEnvironment(environment)
        self.preview_process.readyReadStandardOutput.connect(self._read_preview_stdout)
        self.preview_process.readyReadStandardError.connect(self._read_preview_stderr)
        self.preview_process.finished.connect(self._preview_process_finished)
        self.preview_process.errorOccurred.connect(self._preview_process_error)
        self._preview_stdout_buffer = ""
        self._preview_url = ""
        self._preview_project_root: Path | None = None
        self._preview_stopping = False
        self._preview_restart_pending = False
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._preview_start_timeout)

        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(8)
        details = QVBoxLayout()
        details.setSpacing(4)
        root_layout.addLayout(details, 1)

        self._project_needs_sync = False
        self.native_project_status = QLabel("No active project  •  HyperFrames disabled")
        self.native_project_status.setObjectName("Muted")
        self.native_project_status.setWordWrap(True)
        # Keep engine diagnostics available as a tooltip, not as extra row text.
        self.native_project_status.hide()

        # Keep advanced configuration and live CLI output in a persistent
        # dialog; the direct Render action stays on the export row.
        self.render_details_dialog = QDialog(self)
        self.render_details_dialog.setWindowTitle("HyperFrames Render Settings")
        self.render_details_dialog.resize(640, 520)
        dialog_layout = QVBoxLayout(self.render_details_dialog)
        render_group = QGroupBox("Render settings")
        render_group.setObjectName("HyperFramesRenderSettings")
        render_grid = QGridLayout(render_group)
        render_grid.setContentsMargins(16, 18, 16, 14)
        render_grid.setHorizontalSpacing(18)
        render_grid.setVerticalSpacing(12)

        self.hf_format = QComboBox()
        self.hf_format.addItems(["webm", "mov"])
        self.hf_format.setToolTip("Studio overlays require alpha: WebM (recommended) or ProRes 4444 MOV")
        self.hf_quality = QComboBox()
        self.hf_quality.addItems(["looks", "draft", "delivery", "standard", "high"])
        self.hf_fps = QDoubleSpinBox()
        self.hf_fps.setRange(1.0, 240.0)
        self.hf_fps.setDecimals(3)
        self.hf_fps.setValue(30.0)
        self.hf_fps.setEnabled(False)
        self.hf_fps.setToolTip("Segments use the Studio project frame rate")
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

        render_grid.addWidget(setting_field("Overlay format", self.hf_format), 0, 0)
        render_grid.addWidget(setting_field("Quality preset", self.hf_quality), 0, 1)
        render_grid.addWidget(setting_field("Frame rate (FPS)", self.hf_fps), 1, 0)
        render_grid.addWidget(setting_field("Render workers", self.hf_workers), 1, 1)
        render_grid.addWidget(self.hf_browser_gpu, 2, 0, 1, 2)
        render_grid.setColumnStretch(0, 1)
        render_grid.setColumnStretch(1, 1)
        self.render_settings_group = render_group
        dialog_layout.addWidget(render_group)

        self.render_settings_button = QPushButton("Render Options & CLI Logs", self)
        self.render_settings_button.setMinimumHeight(34)
        self.render_settings_button.clicked.connect(self.render_details_dialog.open)
        self.render_settings_button.hide()

        actions = QHBoxLayout()
        self.check_button = QPushButton("Check Project")
        self.stop_button = QPushButton("Stop Process")
        self.render_button = QPushButton("Render Selected")
        self.check_button.clicked.connect(self._check_project)
        self.stop_button.clicked.connect(self._stop_process)
        # The segment page supplies the selection and starts the batch.
        for button in (self.check_button, self.stop_button):
            button.setMinimumHeight(34)
            actions.addWidget(button)
        dialog_layout.addLayout(actions)
        self.render_button.setMinimumHeight(34)
        self.render_button.setFixedWidth(160)
        root_layout.addWidget(self.render_button)

        self.hf_output = QPlainTextEdit()
        self.hf_output.setReadOnly(True)
        self.hf_output.setPlaceholderText("HyperFrames CLI output will appear here.")
        self.hf_output.setMinimumHeight(140)
        dialog_layout.addWidget(self.hf_output, 1)
        close_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_buttons.rejected.connect(self.render_details_dialog.reject)
        dialog_layout.addWidget(close_buttons)
        self.project_context.projectChanged.connect(self._on_shared_project_changed)
        self.previewError.connect(lambda message: diagnostic_event("hyperframes.preview", "%s", message, level=40))
        self.previewReady.connect(lambda _url: diagnostic_event("hyperframes.preview", "Official Studio preview ready"))
        self.project_context.projectUpdated.connect(self._on_shared_project_updated)
        self._on_shared_project_changed(self.project_context.root, self.project_context.document)
        self._refresh_hyperframes_status()

    def _on_shared_project_changed(self, root, document) -> None:
        self.stop_embedded_preview()
        self.current_project_root = Path(root) if root else None
        self.current_project = document
        if not self.current_project_root or not self.current_project:
            self._project_needs_sync = False
            self._refresh_hyperframes_status()
            return
        workspace = self.current_project_root / ".hyperfame" / "hyperframes"
        self._project_needs_sync = not is_current_sync(workspace, self.current_project)
        self.hf_fps.setValue(float(document.get("settings", {}).get("fps", 30)))
        self._refresh_hyperframes_status()

    def _on_shared_project_updated(self, root, document) -> None:
        """Invalidate an embedded preview when the active project's content changes."""
        self.current_project_root = Path(root) if root else None
        self.current_project = document
        self.stop_embedded_preview()
        self._project_needs_sync = self.current_project_root is not None
        if document:
            self.hf_fps.setValue(float(document.get("settings", {}).get("fps", 30)))
        self._refresh_hyperframes_status()
        # BrowserPreviewPanel already observes projectUpdated. Do not emit a
        # second availability event for the same edit; that caused duplicate
        # browser reloads and unnecessary preview-server restarts.

    def ensure_engine_enabled(self) -> HyperFramesStatus:
        """Enable an installed engine automatically when the segment workflow uses it."""
        status = self.feature.status()
        if status.installed and not status.enabled:
            self.feature.set_enabled(True)
            self._refresh_hyperframes_status()
            status = self.feature.status()
        return status

    def ensure_preview_workspace(self) -> bool:
        """Use the active project, creating an index only if it does not exist.

        Existing authored HTML is deliberately not regenerated on project switches.
        """
        if not self.current_project_root or not self.current_project:
            return False
        workspace = self.current_project_root / WORKSPACE_DIRECTORY
        if (workspace / "index.html").is_file():
            return True
        return self._sync_hyperframes_project()

    def can_preview(self) -> bool:
        """An existing authored workspace can be previewed even if Studio sync is stale."""
        if not self.current_project_root or not self.current_project:
            return False
        status = self.feature.status()
        if not status.enabled or not status.installed:
            return False
        workspace = self.current_project_root / WORKSPACE_DIRECTORY
        try:
            workspace.resolve().relative_to(self.current_project_root.resolve())
            index = workspace / "index.html"
            index.resolve().relative_to(workspace.resolve())
        except (OSError, ValueError):
            return False
        return index.is_file()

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
        self._preview_timer.start(20000)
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
                diagnostic_event("hyperframes.preview", "%s", line)
                self.hf_output.appendPlainText(line)
                continue
            if self._preview_stopping or self._preview_project_root != self.current_project_root:
                continue
            if not isinstance(payload, dict):
                continue
            if not payload.get("ok", False):
                message = payload.get("error", {}).get("message", "Official preview failed to start.")
                self.previewError.emit(str(message))
                continue
            result = payload.get("result", {})
            url = result.get("studioUrl") or result.get("serverUrl")
            if isinstance(url, str) and url.startswith("http://127.0.0.1:"):
                self._preview_url = url
                self._preview_timer.stop()
                self.previewReady.emit(url)
                self.hf_output.appendPlainText(f"[Official HyperFrames Studio ready: {url}]")
            else:
                self.previewError.emit("HyperFrames preview did not return a loopback Studio URL.")

    def _read_preview_stderr(self) -> None:
        text = bytes(self.preview_process.readAllStandardError()).decode("utf-8", errors="replace").strip()
        if text:
            diagnostic_event("hyperframes.preview", "%s", text)
            self.hf_output.appendPlainText(text)

    def _preview_start_timeout(self) -> None:
        if not self._preview_stopping and self.preview_process.state() != QProcess.ProcessState.NotRunning and not self._preview_url:
            self.previewError.emit("Official HyperFrames preview did not become ready within 20 seconds.")

    def _preview_process_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        self._preview_timer.stop()
        was_stopping = self._preview_stopping
        self._preview_stopping = False
        self._preview_url = ""
        if not was_stopping:
            self.previewError.emit(f"Official HyperFrames preview exited with code {exit_code}.")
        if self._preview_restart_pending:
            self._preview_restart_pending = False
            QTimer.singleShot(0, self.start_embedded_preview)

    def _preview_process_error(self, _error: QProcess.ProcessError) -> None:
        message = self.preview_process.errorString()
        self.hf_output.appendPlainText(f"[HyperFrames preview process error: {message}]")
        if not self._preview_stopping:
            self._preview_timer.stop()
            self.previewError.emit(message)

    def stop_embedded_preview(self) -> None:
        self._preview_timer.stop()
        self._preview_restart_pending = False
        if self.preview_process.state() == QProcess.ProcessState.NotRunning:
            self._preview_url = ""
            return
        self._preview_stopping = True
        self._preview_url = ""
        self.preview_process.terminate()
        QTimer.singleShot(1800, self._kill_preview_if_running)

    def _kill_preview_if_running(self) -> None:
        if self._preview_stopping and self.preview_process.state() != QProcess.ProcessState.NotRunning:
            self.preview_process.kill()

    def stop_all_processes(self) -> None:
        self.stop_embedded_preview()
        self._stop_process()
    def _refresh_hyperframes_status(self) -> None:
        status = self.feature.status()
        project_title = (
            str(self.current_project.get("title") or self.current_project_root.name)
            if self.current_project and self.current_project_root
            else "No active project"
        )
        status_parts = [
            project_title,
            "HyperFrames enabled" if status.enabled else "HyperFrames disabled",
        ]
        if status.enabled and not status.installed:
            status_parts.append("CLI unavailable")
        elif status.enabled and self._project_needs_sync:
            status_parts.append("Sync required")
        self.native_project_status.setText("  •  ".join(status_parts))
        self.native_project_status.setToolTip(status.message)
        can_run = self.can_preview()
        self.check_button.setEnabled(can_run and self.process.state() == QProcess.ProcessState.NotRunning
                                     and not self._pending_segments and not self._segment_target)
        if hasattr(self, "render_button"):
            self.render_button.setToolTip(status.message)
            self.render_button.setEnabled(bool(status.enabled and status.installed and
                self.current_project_root and self.current_project and
                discover_segments(self.current_project_root, self.current_project) and
                not self._segment_target and not self._pending_segments and
                self.process.state() == QProcess.ProcessState.NotRunning))
        if hasattr(self, "stop_button"):
            self.stop_button.setEnabled(
                self.process.state() != QProcess.ProcessState.NotRunning
            )

    def _sync_hyperframes_project(self) -> bool:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "HyperFrames", "Open a native HyperFame project first.")
            return False
        try:
            result = sync_project(self.current_project_root, self.current_project)
            fps = self.current_project.get("settings", {}).get("fps")
            if fps:
                self.hf_fps.setValue(float(fps))
            self.settings.set("hyperframes.last_project", str(result.workspace))
            self.hf_output.appendPlainText(
                f"[Synced native timeline: {result.clip_count} clips, "
                f"{result.copied_assets} media files copied]"
            )
            self.hf_output.appendPlainText(f"[Composition: {result.composition_file}]")
            self.project_context.replace_document(self.current_project, persist=False)
            self._project_needs_sync = False
            self._refresh_hyperframes_status()
            self.previewAvailabilityChanged.emit()
            return True
        except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "HyperFrames Sync", str(exc))
            return False

    def _hyperframes_render_config(self) -> HyperFramesRenderConfig:
        return HyperFramesRenderConfig(
            format=self.hf_format.currentText(),
            fps=self.hf_fps.value(),
            quality=self.hf_quality.currentText(),
            workers=self.hf_workers.value() or None,
            no_browser_gpu=self.hf_browser_gpu.isChecked(),
        )

    def _selected_hf_project(self) -> Path:
        if not self.current_project_root:
            raise ValueError("Open a native HyperFame project first.")
        project = self.feature.adapter.project_directory(self.current_project_root / WORKSPACE_DIRECTORY)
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

    def render_segments(self, segments) -> None:
        if not self.current_project_root or not self.current_project or self._segment_target or self._pending_segments or self.process.state() != QProcess.ProcessState.NotRunning:
            return
        if not self.feature.status().enabled or not self.feature.status().installed:
            return
        root = self.current_project_root
        document = self.current_project
        config = replace(self._hyperframes_render_config(), fps=float(document["settings"]["fps"]))
        self._cancelled = False
        for segment in segments:
            job_id = self.render_jobs.create("hyperframes", f"Segment: {segment.composition_id}", str(root)) if self.render_jobs else None
            self._pending_segments.append((root, document["project_id"], segment, config, job_id))
        self._start_next_segment()

    def retry_segment_job(self, job_id: str) -> None:
        """Retry a failed segment, including jobs recovered from saved queue history."""
        job = self.render_jobs.get(job_id) if self.render_jobs else None
        if not job or job.status != "failed" or job.engine != "hyperframes" or not job.operation.startswith("Segment: "):
            return
        try:
            status = self.ensure_engine_enabled()
            if not status.enabled or not status.installed:
                raise ValueError(status.message)
            if self._segment_target is None and self.process.state() != QProcess.ProcessState.NotRunning:
                raise ValueError("Wait for the current HyperFrames check to finish, then retry.")
            root, document = load_project(Path(job.project_root))
            composition_id = job.operation[len("Segment: "):]
            segment = next((item for item in discover_segments(root, document)
                            if item.composition_id == composition_id), None)
            if segment is None:
                raise ValueError(f"Segment '{composition_id}' no longer exists in the original project.")
            config = replace(self._hyperframes_render_config(), fps=float(document["settings"]["fps"]))
            config.validate()
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            self.render_jobs.update(job_id, error=str(exc), message="Retry unavailable")
            return
        self._pending_segments.append((root, document["project_id"], segment, config, job_id))
        self.render_jobs.update(job_id, status="queued", progress=None, output_path="", error="",
                                message="Retry queued", fps=None, speed="", frame=None,
                                elapsed_seconds=None, remaining_seconds=None)
        if self._segment_target is None:
            self._cancelled = False
            self._start_next_segment()

    def _start_next_segment(self) -> None:
        if self._segment_target is not None or self.process.state() != QProcess.ProcessState.NotRunning:
            return
        if self._cancelled or not self._pending_segments:
            self._refresh_hyperframes_status()
            return
        target = self._pending_segments.pop(0)
        root, project_id, segment, config, job_id = target
        self._segment_target = target
        self._segment_cli_log = ""
        self._render_monitor = RenderProgress(segment.duration, float(config.fps or 30.0))
        self._active_render_job_id = job_id
        try:
            _, document = load_project(root)
            if document["project_id"] != project_id:
                raise ValueError("Original project has changed.")
            self._segment_temp = temporary_project_dir(root, "hyperframes")
            working = Path(self._segment_temp.name) / "workspace"
            self._segment_source_revision = (_nested_compositions_fingerprint(root / WORKSPACE_DIRECTORY), dict(document["settings"]))
            prepare_segment(root, document, segment, working)
            output = root / "media" / "hyperframes" / f"{segment.composition_id}-{uuid.uuid4().hex[:12]}.{config.format}"
            command, working = self.feature.adapter.render_command(working, output, config=config)
            self._render_output_path = output
            if job_id:
                self.render_jobs.update(job_id, status="running", output_path=str(output),
                                        message="Preparing segment", **self._render_monitor.metrics())
                self._render_monitor_timer.start()
            self._start_cli(command, working)
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            self._finish_segment(False, str(exc))

    def _finish_segment(self, success: bool, error: str = "") -> None:
        self._render_monitor_timer.stop()
        monitor, self._render_monitor = self._render_monitor, None
        if monitor is not None:
            monitor.flush()
        target, self._segment_target = self._segment_target, None
        job_id, self._active_render_job_id = self._active_render_job_id, None
        output, self._render_output_path = self._render_output_path, None
        if target is not None and success and not self._cancelled:
            try:
                root, project_id, segment, _config, _job = target
                _, document = load_project(root)
                if (document["project_id"] != project_id or segment not in discover_segments(root, document) or
                    self._segment_source_revision != (_nested_compositions_fingerprint(root / WORKSPACE_DIRECTORY), document["settings"])):
                    raise ValueError("Source segment or project changed during render; video was retained but not inserted.")
                context = self.project_context
                active = context.root == root and context.document is not None
                if active:
                    if context.document["project_id"] != project_id:
                        raise ValueError("Active project no longer matches the render.")
                    document = context.document
                has_audio = validate_video(output, document, segment)
                updated = insert_segment(root, document, segment, output, has_audio=has_audio)
                if active:
                    context.replace_document_undoable(updated, "Insert HyperFrames segment")
                else:
                    save_project(root, updated)
            except (OSError, ValueError, RuntimeError, KeyError, AttributeError) as exc:
                success, error = False, str(exc)
        if job_id and self.render_jobs:
            status = "cancelled" if self._cancelled else "completed" if success else "failed"
            metrics = monitor.metrics(completed=status == "completed", terminal=True) if monitor else {
                "progress": 100 if status == "completed" else None,
            }
            self.render_jobs.update(job_id, status=status, **metrics,
                error=error, message="Inserted on Studio timeline" if status == "completed" else status.title())
        if error:
            self.hf_output.appendPlainText(error)
        if self._segment_temp:
            self._segment_temp.cleanup()
            self._segment_temp = None
        self.previewAvailabilityChanged.emit()
        self._refresh_hyperframes_status()
        self._cancelled = False
        if self._pending_segments:
            QTimer.singleShot(0, self._start_next_segment)

    def cancel_segment_job(self, job_id: str) -> None:
        if job_id == self._active_render_job_id:
            self._cancelled = True
            self._terminate_current()
            return
        for target in list(self._pending_segments):
            if target[-1] == job_id:
                self._pending_segments.remove(target)
                self.render_jobs.update(job_id, status="cancelled", message="Cancelled before rendering")
                break

    def _stop_process(self) -> None:
        self._cancelled = True
        for target in self._pending_segments:
            if target[-1] and self.render_jobs:
                self.render_jobs.update(target[-1], status="cancelled", message="Cancelled before rendering")
        self._pending_segments.clear()
        self._terminate_current()

    def _terminate_current(self) -> None:
        if self.process.state() == QProcess.ProcessState.NotRunning:
            return
        self.process.terminate()
        if not self.process.waitForFinished(2500):
            self.feature.adapter.stop_process_tree(int(self.process.processId()))
            if self.process.state() != QProcess.ProcessState.NotRunning:
                self.process.kill()
        self.hf_output.appendPlainText("[HyperFrames process stopped]")
        if self._segment_target is not None and self.process.state() == QProcess.ProcessState.NotRunning:
            self._finish_segment(False)
        self._refresh_hyperframes_status()

    def _update_render_progress(self, output: str, channel: str) -> None:
        if self._render_monitor is not None and output:
            self._render_monitor.feed(output, channel)

    def _publish_render_progress(self) -> None:
        # A timer keeps elapsed time live even during silent CLI setup, while
        # coalescing rapid frame messages into one persistent queue update.
        job_id, monitor = self._active_render_job_id, self._render_monitor
        if not job_id or monitor is None or self.render_jobs is None:
            return
        job = self.render_jobs.get(job_id)
        if job is not None and job.status == "running":
            self.render_jobs.update(job_id, **monitor.metrics(), message=monitor.message)

    def _remember_segment_cli_output(self, data: str) -> None:
        if self._segment_target is not None:
            self._segment_cli_log = (self._segment_cli_log + data)[-24000:]

    def _segment_failure_message(self, exit_code: int | None = None, process_error: str = "") -> str:
        return summarize_segment_cli_failure(self._segment_cli_log, exit_code, process_error)

    def _read_stdout(self) -> None:
        data = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if data:
            self._remember_segment_cli_output(data)
            diagnostic_event("hyperframes.cli", "%s", data.rstrip())
            self._update_render_progress(data, "stdout")
            self.hf_output.appendPlainText(data.rstrip())

    def _read_stderr(self) -> None:
        data = bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace")
        if data:
            self._remember_segment_cli_output(data)
            diagnostic_event("hyperframes.cli", "%s", data.rstrip())
            self._update_render_progress(data, "stderr")
            self.hf_output.appendPlainText(data.rstrip())

    def _process_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        # QProcess can still have buffered data when finished is emitted.
        self._read_stdout()
        self._read_stderr()
        diagnostic_event("hyperframes.cli", "Process finished: exit code %s", exit_code, level=40 if exit_code else 20)
        self.hf_output.appendPlainText(f"[Process finished: exit code {exit_code}]")
        if self._segment_target is not None:
            ok = exit_code == 0 and _exit_status == QProcess.ExitStatus.NormalExit
            self._finish_segment(ok, "" if ok else self._segment_failure_message(exit_code))
        self._refresh_hyperframes_status()

    def _process_error(self, _error: QProcess.ProcessError) -> None:
        message = self.process.errorString()
        diagnostic_event("hyperframes.cli", "%s", message, level=40)
        self.hf_output.appendPlainText(f"[Process error: {message}]")
        if self._segment_target is not None and self.process.state() == QProcess.ProcessState.NotRunning:
            self._read_stdout()
            self._read_stderr()
            self._finish_segment(False, self._segment_failure_message(process_error=message))
        self._refresh_hyperframes_status()
