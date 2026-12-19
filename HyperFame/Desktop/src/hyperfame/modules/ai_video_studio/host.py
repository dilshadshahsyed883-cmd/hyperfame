"""Expose original AI Video Studio workflows as panels, not a nested app window."""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QProcess, QProcessEnvironment, QTimer, Slot
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from hyperfame.core.diagnostic_logs import event as diagnostic_event
from hyperfame.core.settings import SettingsStore, application_data_dir


class AIStudioHost(QWidget):
    """Reuse the original production widgets inside HyperFame's single Studio shell."""

    def __init__(self, project_context, settings: SettingsStore | None = None, parent=None, render_jobs=None) -> None:
        super().__init__(parent)
        self.project_context = project_context
        self.render_jobs = render_jobs
        self._active_render_jobs: dict[str, str] = {}
        self.settings = settings or project_context.settings
        self._controller = None
        self.chatgpt_tunnel_process = QProcess(self)
        self.chatgpt_tunnel_process.setProcessChannelMode(QProcess.MergedChannels)
        self.chatgpt_tunnel_process.started.connect(self._on_chatgpt_tunnel_started)
        self.chatgpt_tunnel_process.finished.connect(self._on_chatgpt_tunnel_finished)
        self.chatgpt_tunnel_process.errorOccurred.connect(self._on_chatgpt_tunnel_error)
        self.chatgpt_tunnel_process.readyReadStandardOutput.connect(self._drain_chatgpt_tunnel_output)
        self.chatgpt_tunnel_runtime_dir = None
        self.studio_widget = QTabWidget(self)
        self.studio_widget.setDocumentMode(True)
        self.export_widget = None
        self.settings_widget = None
        self.automation_control_widget = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.studio_widget)

        try:
            from .main import MainWindow

            controller = MainWindow()
            controller.setParent(self, Qt.WindowType.Widget)
            controller.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            controller.hide()
            self._controller = controller

            pages = [controller.stack.widget(index) for index in range(controller.stack.count())]
            if len(pages) < 6:
                raise RuntimeError("The original AI Video Studio page set is incomplete.")

            for index, page in enumerate(pages):
                page.setParent(None)
                if index == 0:
                    self.studio_widget.addTab(page, "Overview")
                elif index == 1:
                    self.studio_widget.addTab(page, "Project Setup")
                elif index == 2:
                    self.studio_widget.addTab(page, "Production Queue")
                elif index == 3:
                    self.export_widget = page
                elif index == 4:
                    self.settings_widget = page
                elif index == 5:
                    self._build_automation_controls(page)

            if self.export_widget is None or self.settings_widget is None or self.automation_control_widget is None:
                raise RuntimeError("The original production/export/settings panels could not be extracted.")

            # Original buttons call navigate(); route them into the visible Studio tabs.
            controller.navigate = self.navigate
            self._install_project_bridge()
            self._install_job_tracking()
            self.project_context.projectChanged.connect(self.set_active_project)
            self.project_context.projectUpdated.connect(self._on_project_updated)
            if self.project_context.is_open:
                self.set_active_project(self.project_context.root, self.project_context.document)
            else:
                self.set_active_project(None, None)
        except Exception as exc:
            message = QLabel(
                "The original AI Video Studio production workflow could not be loaded.\n\n"
                "Install the desktop integration requirements and review the import error:\n"
                f"{type(exc).__name__}: {exc}"
            )
            message.setWordWrap(True)
            message.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.studio_widget.addTab(message, "Production unavailable")
            self.export_widget = QLabel("The FFmpeg export panel is unavailable until the AI Video Studio module loads.")
            self.settings_widget = QWidget(self)
            self.automation_control_widget = QWidget(self)

    def _build_automation_controls(self, original_panel: QWidget) -> None:
        """Build a compact, card-based automation settings page."""
        wrapper = QWidget(self)
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        enabled = bool(self.settings.get("automation_control.enabled", False))
        enable_row = QHBoxLayout()
        self.automation_enabled = QCheckBox("Enable PowerShell MCP automation")
        self.automation_enabled.setChecked(enabled)
        self.automation_enabled.toggled.connect(self._set_automation_enabled)
        enable_row.addWidget(self.automation_enabled)
        enable_row.addStretch(1)
        layout.addLayout(enable_row)

        from .services.chatgpt_tunnel import read_saved_profile

        try:
            saved_profile = read_saved_profile()
        except Exception:
            saved_profile = None
        self._saved_chatgpt_profile = saved_profile

        profile_initialized = bool(
            self.settings.get("automation_control.profile_initialized", False)
        )
        if profile_initialized:
            saved_binary = str(self.settings.get("automation_control.tunnel_binary", "") or "")
            saved_id = str(self.settings.get("automation_control.tunnel_id", "") or "")
        else:
            saved_binary = str((saved_profile or {}).get("binary") or "")
            saved_id = str((saved_profile or {}).get("id") or "")

        # Fill only an empty path. An existing custom executable, ID, saved key
        # and connection preference are never changed by installer discovery.
        self._tunnel_path_autofilled = False
        if not saved_binary:
            try:
                from .services.powershell_mcp_control import detect_tunnel_client
                saved_binary = detect_tunnel_client()
                self._tunnel_path_autofilled = bool(saved_binary)
            except Exception:
                saved_binary = ""
        if self._tunnel_path_autofilled or not profile_initialized:
            self.settings.set("automation_control.tunnel_binary", saved_binary)
        if not profile_initialized:
            self.settings.set("automation_control.tunnel_id", saved_id)
            self.settings.set("automation_control.profile_initialized", True)

        # ChatGPT connection card.
        self.chatgpt_connection_page = QFrame(wrapper)
        self.chatgpt_connection_page.setObjectName("Panel")
        connection_layout = QVBoxLayout(self.chatgpt_connection_page)
        connection_layout.setContentsMargins(16, 14, 16, 14)
        connection_layout.setSpacing(9)

        connection_title = QLabel("ChatGPT connection")
        connection_title.setObjectName("SectionTitle")
        connection_layout.addWidget(connection_title)

        connection_description = QLabel(
            "Connect ChatGPT to HyperFame's local MCP tools through the authenticated tunnel."
        )
        connection_description.setObjectName("Muted")
        connection_description.setWordWrap(True)
        connection_layout.addWidget(connection_description)

        settings_toggle = QPushButton("Edit connection settings")
        settings_toggle.setObjectName("GhostButton")
        settings_toggle.setCheckable(True)

        settings_container = QWidget(self.chatgpt_connection_page)
        settings_layout = QVBoxLayout(settings_container)
        settings_layout.setContentsMargins(0, 4, 0, 2)
        settings_layout.setSpacing(8)

        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("Tunnel client"))
        self.chatgpt_tunnel_path_input = QLineEdit(saved_binary)
        self.chatgpt_tunnel_path_input.setPlaceholderText("Path to tunnel-client.exe")
        path_row.addWidget(self.chatgpt_tunnel_path_input, 1)
        browse = QPushButton("Browse")
        browse.clicked.connect(self._browse_chatgpt_tunnel_binary)
        path_row.addWidget(browse)
        settings_layout.addLayout(path_row)

        id_row = QHBoxLayout()
        id_row.addWidget(QLabel("Tunnel ID"))
        self.chatgpt_tunnel_id_input = QLineEdit(saved_id)
        self.chatgpt_tunnel_id_input.setPlaceholderText("tunnel_...")
        id_row.addWidget(self.chatgpt_tunnel_id_input, 1)
        settings_layout.addLayout(id_row)

        key_row = QHBoxLayout()
        key_row.addWidget(QLabel("Runtime API key"))
        self.chatgpt_tunnel_key_input = QLineEdit()
        self.chatgpt_tunnel_key_input.setEchoMode(QLineEdit.Password)
        self.chatgpt_tunnel_key_input.setPlaceholderText(
            "Enter only when adding or replacing the saved key"
        )
        key_row.addWidget(self.chatgpt_tunnel_key_input, 1)
        settings_layout.addLayout(key_row)

        self.chatgpt_saved_key_label = QLabel()
        self.chatgpt_saved_key_label.setObjectName("Muted")
        self.chatgpt_saved_key_label.setWordWrap(True)
        settings_layout.addWidget(self.chatgpt_saved_key_label)

        saved_key_available = bool(
            saved_profile
            and saved_profile.get("id") == saved_id
            and saved_profile.get("key")
        )
        show_settings = not bool(saved_binary and saved_id and saved_key_available)
        settings_toggle.setChecked(show_settings)
        settings_container.setVisible(show_settings)
        settings_toggle.setText(
            "Hide connection settings" if show_settings else "Edit connection settings"
        )

        def set_connection_settings_visible(visible: bool) -> None:
            settings_container.setVisible(visible)
            settings_toggle.setText(
                "Hide connection settings" if visible else "Edit connection settings"
            )

        settings_toggle.toggled.connect(set_connection_settings_visible)
        connection_layout.addWidget(settings_toggle)
        connection_layout.addWidget(settings_container)

        actions = QHBoxLayout()
        self.chatgpt_connect_button = QPushButton("Connect ChatGPT")
        self.chatgpt_connect_button.setObjectName("Primary")
        self.chatgpt_connect_button.clicked.connect(self._connect_chatgpt_tunnel)
        self.chatgpt_disconnect_button = QPushButton("Disconnect")
        self.chatgpt_disconnect_button.clicked.connect(self._disconnect_chatgpt_tunnel)
        self.chatgpt_disconnect_button.setEnabled(False)
        actions.addWidget(self.chatgpt_connect_button)
        actions.addWidget(self.chatgpt_disconnect_button)
        actions.addStretch(1)
        connection_layout.addLayout(actions)

        self.chatgpt_tunnel_status_label = QLabel("Disconnected")
        self.chatgpt_tunnel_status_label.setObjectName("Muted")
        connection_layout.addWidget(self.chatgpt_tunnel_status_label)

        security_note = QLabel(
            "Tool calls require approval. File changes require confirmation. "
            "Credentials are protected by Windows Credential Manager."
        )
        security_note.setObjectName("Muted")
        security_note.setWordWrap(True)
        security_note.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        connection_layout.addWidget(security_note)

        self.chatgpt_tunnel_path_input.editingFinished.connect(
            self._persist_chatgpt_tunnel_settings
        )
        self.chatgpt_tunnel_id_input.editingFinished.connect(
            self._persist_chatgpt_tunnel_settings
        )

        layout.addWidget(self.chatgpt_connection_page)

        # The original local MCP page is embedded below the connection card.
        # Keep it at its natural content height instead of stretching it vertically.
        self.local_mcp_panel = original_panel
        self.local_mcp_panel.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum
        )
        layout.addWidget(self.local_mcp_panel)
        layout.addStretch(1)

        self.chatgpt_connection_page.setEnabled(enabled)
        self.local_mcp_panel.setEnabled(enabled)
        self.automation_control_widget = wrapper
        self._refresh_chatgpt_saved_key_status()
        self._refresh_chatgpt_tunnel_controls()
        QTimer.singleShot(0, self._auto_connect_chatgpt_tunnel)

    def _set_automation_enabled(self, enabled: bool) -> None:
        self.settings.set("automation_control.enabled", bool(enabled))
        if not enabled:
            self._disconnect_chatgpt_tunnel()
        self.chatgpt_connection_page.setEnabled(bool(enabled))
        self.local_mcp_panel.setEnabled(bool(enabled))
        self._refresh_chatgpt_tunnel_controls()

    def _persist_chatgpt_tunnel_settings(self) -> None:
        self.settings.set(
            "automation_control.tunnel_binary",
            self.chatgpt_tunnel_path_input.text().strip(),
        )
        self.settings.set(
            "automation_control.tunnel_id",
            self.chatgpt_tunnel_id_input.text().strip(),
        )
        self.settings.set("automation_control.profile_initialized", True)
        self._refresh_chatgpt_saved_key_status()

    def _refresh_chatgpt_saved_key_status(self) -> None:
        from .services.chatgpt_tunnel import read_saved_profile

        tunnel_id = self.chatgpt_tunnel_id_input.text().strip()
        try:
            profile = read_saved_profile()
        except Exception:
            profile = None
        self._saved_chatgpt_profile = profile
        has_key = bool(
            profile
            and profile.get("id") == tunnel_id
            and profile.get("key")
        )
        if has_key:
            self.chatgpt_saved_key_label.setText(
                "Runtime API key saved securely for this tunnel — leave blank to reuse, enter a new key to replace."
            )
        else:
            self.chatgpt_saved_key_label.setText(
                "No saved Runtime API key for this tunnel ID. Enter a key when connecting."
            )

    def _browse_chatgpt_tunnel_binary(self) -> None:
        current = self.chatgpt_tunnel_path_input.text().strip()
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select tunnel-client.exe",
            current,
            "Executable (*.exe);;All files (*)",
        )
        if path:
            self.chatgpt_tunnel_path_input.setText(path)
            self._persist_chatgpt_tunnel_settings()

    def _auto_connect_chatgpt_tunnel(self) -> None:
        """Reconnect only when automation is enabled and a matching saved key exists."""
        if getattr(self, "_tunnel_path_autofilled", False):
            # Installing/discovering a binary is not a request to connect it.
            return
        if not hasattr(self, "automation_enabled") or not self.automation_enabled.isChecked():
            return
        from .services.chatgpt_tunnel import (
            has_reusable_saved_profile,
            read_saved_profile,
        )

        binary = self.chatgpt_tunnel_path_input.text().strip()
        tunnel_id = self.chatgpt_tunnel_id_input.text().strip()
        try:
            saved_profile = read_saved_profile()
        except Exception as exc:
            self.chatgpt_tunnel_status_label.setText(
                f"Auto-connect unavailable: {type(exc).__name__}: {exc}"
            )
            return

        if not has_reusable_saved_profile(
            True, binary, tunnel_id, saved_profile
        ):
            self.chatgpt_tunnel_status_label.setText(
                "Auto-connect skipped · save a valid tunnel ID and matching Runtime API key."
            )
            return

        self.chatgpt_tunnel_status_label.setText("Reconnecting to ChatGPT tunnel…")
        self._connect_chatgpt_tunnel(silent=True)

    def _connect_chatgpt_tunnel(self, silent: bool = False) -> None:
        if self.chatgpt_tunnel_process.state() != QProcess.NotRunning:
            return
        from .services.chatgpt_tunnel import (
            build_mcp_command,
            build_tunnel_arguments,
            read_saved_profile,
            selected_saved_key,
            valid_tunnel_id,
            write_saved_profile,
        )

        try:
            binary_path = Path(self.chatgpt_tunnel_path_input.text().strip()).expanduser()
            if not binary_path.is_absolute() or not binary_path.is_file() or binary_path.is_symlink():
                raise FileNotFoundError("Select a valid absolute path to tunnel-client.exe.")
            binary = str(binary_path.resolve(strict=True))

            tunnel_id = self.chatgpt_tunnel_id_input.text().strip()
            if not valid_tunnel_id(tunnel_id):
                raise ValueError("Enter a valid OpenAI tunnel ID beginning with tunnel_.")

            entered_key = self.chatgpt_tunnel_key_input.text().strip()
            saved_profile = read_saved_profile()
            key = selected_saved_key(entered_key, tunnel_id, saved_profile)
            environment_only = False
            if not key:
                key = os.environ.get("CONTROL_PLANE_API_KEY", "").strip()
                environment_only = bool(key)
            if (
                not key
                or any(character in key for character in ("\r", "\n", "\0"))
                or key.startswith(("env:", "file:"))
            ):
                raise ValueError(
                    "Runtime API key is required. Enter a new key or use the securely saved key for this tunnel ID."
                )

            self.chatgpt_tunnel_path_input.setText(binary)
            self._persist_chatgpt_tunnel_settings()

            if entered_key or (saved_profile and saved_profile.get("id") == tunnel_id and saved_profile.get("key")):
                write_saved_profile(binary, tunnel_id, key)
                self._saved_chatgpt_profile = {
                    "binary": binary,
                    "id": tunnel_id,
                    "key": key,
                    "headless": False,
                }
                self._refresh_chatgpt_saved_key_status()
            elif environment_only:
                # Environment-provided credentials are intentionally not copied into the vault.
                pass

            runtime_root = application_data_dir() / "chatgpt-tunnel"
            runtime_root.mkdir(parents=True, exist_ok=True)
            runtime_dir = runtime_root / uuid.uuid4().hex
            runtime_dir.mkdir()
            self.chatgpt_tunnel_runtime_dir = runtime_dir
            (runtime_dir / "config.yaml").write_text(
                "config_version: 1\n",
                encoding="utf-8",
            )

            package_root = Path(__file__).resolve().parents[3]
            mcp_command = build_mcp_command(sys.executable)
            arguments = build_tunnel_arguments(tunnel_id, mcp_command, runtime_dir)

            # Keep the tunnel process environment narrow: pass only Windows runtime
            # variables needed by the client and Python MCP server, plus the tunnel key.
            environment = QProcessEnvironment()
            for variable in (
                "SystemRoot", "WINDIR", "PATH", "TEMP", "TMP", "USERPROFILE",
                "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH",
                "USERNAME", "COMSPEC", "PATHEXT", "OS",
                "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
            ):
                value = os.environ.get(variable)
                if value:
                    environment.insert(variable, value)
            environment.insert("CONTROL_PLANE_API_KEY", key)
            environment.insert("PYTHONPATH", str(package_root))
            environment.insert("PYTHONUTF8", "1")

            self.chatgpt_tunnel_process.setProcessEnvironment(environment)
            self.chatgpt_tunnel_process.setWorkingDirectory(str(package_root))
            self.chatgpt_tunnel_process.setProgram(binary)
            self.chatgpt_tunnel_process.setArguments(arguments)
            self.chatgpt_tunnel_status_label.setText("Connecting to ChatGPT…")
            self._refresh_chatgpt_tunnel_controls()
            self.chatgpt_tunnel_process.start()
            self.chatgpt_tunnel_key_input.clear()
            key = ""
        except Exception as exc:
            self._cleanup_chatgpt_tunnel_runtime()
            if silent:
                self.chatgpt_tunnel_status_label.setText(
                    f"Auto-connect failed: {type(exc).__name__}: {exc}"
                )
            else:
                QMessageBox.warning(self, "ChatGPT connection failed", str(exc))
            self._refresh_chatgpt_tunnel_controls()

    def _on_chatgpt_tunnel_started(self) -> None:
        diagnostic_event("mcp", "ChatGPT tunnel process started")
        # The child already inherited the launch environment; clear the key from
        # the QProcess object's retained environment after process creation.
        self.chatgpt_tunnel_process.setProcessEnvironment(QProcessEnvironment())
        self.chatgpt_tunnel_status_label.setText(
            "Tunnel process started · waiting for ChatGPT connection readiness."
        )
        self._refresh_chatgpt_tunnel_controls()

    def _drain_chatgpt_tunnel_output(self) -> None:
        # Do not mirror raw tunnel output into the UI or logs; it may contain identifiers.
        self.chatgpt_tunnel_process.readAllStandardOutput()

    def _on_chatgpt_tunnel_finished(self, exit_code: int, _exit_status) -> None:
        diagnostic_event("mcp", "ChatGPT tunnel exited with code %s", exit_code, level=40 if exit_code else 20)
        if exit_code == 0:
            self.chatgpt_tunnel_status_label.setText("Disconnected")
        else:
            self.chatgpt_tunnel_status_label.setText(
                f"Tunnel stopped with exit code {exit_code}."
            )
        self.chatgpt_tunnel_process.setProcessEnvironment(QProcessEnvironment())
        self._cleanup_chatgpt_tunnel_runtime()
        self._refresh_chatgpt_tunnel_controls()

    def _on_chatgpt_tunnel_error(self, _error) -> None:
        diagnostic_event("mcp", "ChatGPT tunnel could not start", level=40)
        self.chatgpt_tunnel_process.setProcessEnvironment(QProcessEnvironment())
        self.chatgpt_tunnel_status_label.setText(
            "Tunnel could not start: " + self.chatgpt_tunnel_process.errorString()
        )
        self._cleanup_chatgpt_tunnel_runtime()
        self._refresh_chatgpt_tunnel_controls()

    def _disconnect_chatgpt_tunnel(self) -> None:
        if self.chatgpt_tunnel_process.state() == QProcess.NotRunning:
            return
        self.chatgpt_tunnel_status_label.setText("Disconnecting…")
        self.chatgpt_tunnel_process.terminate()
        QTimer.singleShot(8000, self._force_stop_chatgpt_tunnel)
        self._refresh_chatgpt_tunnel_controls()

    def _force_stop_chatgpt_tunnel(self) -> None:
        if self.chatgpt_tunnel_process.state() != QProcess.NotRunning:
            self.chatgpt_tunnel_process.kill()

    def _refresh_chatgpt_tunnel_controls(self) -> None:
        if not hasattr(self, "chatgpt_connect_button"):
            return
        running = self.chatgpt_tunnel_process.state() != QProcess.NotRunning
        enabled = self.automation_enabled.isChecked()
        self.chatgpt_connect_button.setEnabled(enabled and not running)
        self.chatgpt_disconnect_button.setEnabled(enabled and running)

    def _cleanup_chatgpt_tunnel_runtime(self) -> None:
        runtime_dir = getattr(self, "chatgpt_tunnel_runtime_dir", None)
        self.chatgpt_tunnel_runtime_dir = None
        if runtime_dir is None:
            return
        try:
            if runtime_dir.exists():
                for child in runtime_dir.iterdir():
                    if child.is_file():
                        child.unlink(missing_ok=True)
                runtime_dir.rmdir()
        except OSError:
            pass

    def _install_project_bridge(self) -> None:
        controller = self._controller
        controller.project_context = self.project_context
        controller.navigate = self.navigate

        # A local MP4 export never edits the native timeline. Broadcasting a
        # replacement document on completion rebuilt every workspace (including
        # preview, media scans and FFmpeg capability checks) on the GUI thread.
        # Keep the original project refresh only for the production pipeline.
        for callback_name in ("on_pipeline_finished",):
            original_callback = getattr(controller, callback_name, None)
            if original_callback is None:
                continue

            def refresh_after_output(*args, _callback=original_callback, **kwargs):
                _callback(*args, **kwargs)
                if self.project_context.is_open:
                    self.project_context.replace_document(
                        self.project_context.document, persist=False
                    )

            setattr(controller, callback_name, refresh_after_output)
    def _install_job_tracking(self) -> None:
        if self.render_jobs is None or self._controller is None:
            return
        controller = self._controller

        def connect_worker(kind: str, operation: str, previous_thread) -> None:
            thread = getattr(controller, f"{kind}_thread", None)
            worker = getattr(controller, f"{kind}_worker", None)
            if thread is None or thread is previous_thread or worker is None or not thread.isRunning():
                return
            worker_root = getattr(worker, "project_folder", None)
            root = str(worker_root or self.project_context.root or "")
            job_id = self.render_jobs.create("ffmpeg", operation, root, status="running", message="Starting")
            self._active_render_jobs[kind] = job_id
            worker.progress.connect(lambda event, ident=job_id: self._record_worker_progress(ident, event))
            worker.failed.connect(lambda error, ident=job_id: self._record_worker_failure(ident, error))

        # These signals originate in the controller's GUI-thread slots, not
        # contextless callbacks connected directly to a background worker.
        controller._render_queue_managed = True
        controller.renderJobStarted.connect(self._local_render_started)
        controller.renderJobProgress.connect(self._local_render_progress)
        controller.renderJobSucceeded.connect(self._local_render_succeeded)
        controller.renderJobFailed.connect(self._local_render_failed)

        original_pipeline = controller.start_pipeline
        def start_pipeline(*_args, **kwargs):
            previous = getattr(controller, "pipeline_thread", None)
            result = original_pipeline(**kwargs)
            connect_worker("pipeline", "production pipeline", previous)
            return result
        controller.start_pipeline = start_pipeline
        if hasattr(controller, "pipeline_start_button"):
            try:
                controller.pipeline_start_button.clicked.disconnect()
            except RuntimeError:
                pass
            controller.pipeline_start_button.clicked.connect(start_pipeline)

        original_cancel = controller.cancel_pipeline
        def cancel_pipeline(*_args, **kwargs):
            job_id = self._active_render_jobs.get("pipeline")
            if job_id:
                self.render_jobs.update(job_id, status="cancelling", message="Cancellation requested")
            return original_cancel(**kwargs)
        controller.cancel_pipeline = cancel_pipeline
        if hasattr(controller, "pipeline_cancel_button"):
            try:
                controller.pipeline_cancel_button.clicked.disconnect()
            except RuntimeError:
                pass
            controller.pipeline_cancel_button.clicked.connect(cancel_pipeline)

        original_retry_transcripts = controller.retry_failed_transcripts
        def retry_transcripts(*_args, **kwargs):
            previous = getattr(controller, "transcript_recovery_thread", None)
            result = original_retry_transcripts(*_args, **kwargs)
            thread = getattr(controller, "transcript_recovery_thread", None)
            worker = getattr(controller, "transcript_recovery_worker", None)
            if thread is not None and thread is not previous and worker is not None:
                root = str(getattr(worker, "project_folder", self.project_context.root or ""))
                job_id = self.render_jobs.create(
                    "groq", "transcript recovery", root,
                    status="running", message="Retrying missing/failed narration transcripts",
                )
                self._active_render_jobs["transcript_recovery"] = job_id
                worker.progress.connect(
                    lambda event, ident=job_id: self._record_worker_progress(ident, event)
                )
                worker.failed.connect(
                    lambda error, ident=job_id: self._record_worker_failure(ident, error)
                )
                worker.finished.connect(
                    lambda result, ident=job_id: self._record_transcript_recovery_success(ident, result)
                )
            return result
        controller.retry_failed_transcripts = retry_transcripts
        if hasattr(controller, "retry_transcripts_button"):
            try:
                controller.retry_transcripts_button.clicked.disconnect()
            except RuntimeError:
                pass
            controller.retry_transcripts_button.clicked.connect(retry_transcripts)

        original_cancel_transcripts = controller.cancel_transcript_recovery
        def cancel_transcripts(*_args, **kwargs):
            job_id = self._active_render_jobs.get("transcript_recovery")
            if job_id:
                self.render_jobs.update(
                    job_id, status="cancelling", message="Transcript recovery cancellation requested"
                )
            return original_cancel_transcripts(*_args, **kwargs)
        controller.cancel_transcript_recovery = cancel_transcripts
        if hasattr(controller, "cancel_transcript_retry_button"):
            try:
                controller.cancel_transcript_retry_button.clicked.disconnect()
            except RuntimeError:
                pass
            controller.cancel_transcript_retry_button.clicked.connect(cancel_transcripts)

        original_preview = controller.open_export_preview
        def open_export_preview(result, preview_file, final_file, completion=None):
            kind = "pipeline" if self._active_render_jobs.get("pipeline") else "render"
            job_id = self._active_render_jobs.get(kind)
            if job_id:
                self._record_preview_ready(job_id)
            def completed(accepted, exported_path=None):
                if job_id:
                    self.render_jobs.update(
                        job_id,
                        status="completed" if accepted else "cancelled",
                        progress=100 if accepted else None,
                        message="Export completed" if accepted else "Preview declined; export cancelled",
                        output_path=str(exported_path or ""),
                    )
                    if self._active_render_jobs.get(kind) == job_id:
                        self._active_render_jobs.pop(kind, None)
                if completion:
                    completion(accepted, exported_path)
            return original_preview(result, preview_file, final_file, completed)
        controller.open_export_preview = open_export_preview

    @Slot(str, str, bool)
    def _local_render_started(self, root: str, output: str, native: bool) -> None:
        job_id = self.render_jobs.create(
            "ffmpeg", "native render" if native else "render", root,
            status="running", message="Starting",
        )
        self._active_render_jobs["render"] = job_id
        self.render_jobs.update(job_id, output_path=output)

    @Slot(dict)
    def _local_render_progress(self, event) -> None:
        if job_id := self._active_render_jobs.get("render"):
            self._record_worker_progress(job_id, event)

    @Slot(dict)
    def _local_render_succeeded(self, result) -> None:
        if job_id := self._active_render_jobs.get("render"):
            self._record_render_success(job_id, result)

    @Slot(str)
    def _local_render_failed(self, error: str) -> None:
        if job_id := self._active_render_jobs.get("render"):
            self._record_worker_failure(job_id, error)

    def _record_worker_progress(self, job_id: str, event) -> None:
        if not isinstance(event, dict):
            return
        done, total = event.get("done"), event.get("total")
        progress = None
        if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0:
            progress = max(0.0, min(99.0, float(done) * 100.0 / float(total)))
        message = " · ".join(str(value) for value in (event.get("stage"), event.get("status"), event.get("message")) if value)
        changes = {"message": message or "Rendering"}
        if progress is not None:
            changes["progress"] = progress
        for field in ("fps", "speed", "frame", "elapsed_seconds", "remaining_seconds"):
            if field in event:
                changes[field] = event.get(field)
        self.render_jobs.update(job_id, **changes)

    def _record_worker_failure(self, job_id: str, error: str) -> None:
        status = "cancelled" if "cancel" in str(error).casefold() else "failed"
        job = self.render_jobs.get(job_id)
        if job is not None and job.engine == "groq":
            message = "Transcript recovery cancelled" if status == "cancelled" else "Transcript recovery failed"
        elif status == "cancelled":
            message = "Render cancelled"
        elif job is not None and job.operation == "production pipeline":
            message = "Production pipeline failed"
        else:
            message = "FFmpeg render failed"
        self.render_jobs.update(job_id, status=status, error=str(error), message=message)
        if job is not None:
            active_key = (
                "transcript_recovery" if job.engine == "groq"
                else "pipeline" if job.operation == "production pipeline"
                else "render" if job.engine == "ffmpeg"
                else None
            )
            if active_key and self._active_render_jobs.get(active_key) == job_id:
                self._active_render_jobs.pop(active_key, None)

    def _record_render_success(self, job_id: str, result) -> None:
        output_path = str(result.get("output_file") or "") if isinstance(result, dict) else ""
        self.render_jobs.update(
            job_id,
            status="completed",
            progress=100,
            message="Export completed",
            remaining_seconds=0,
            error="",
            output_path=output_path,
        )
        if self._active_render_jobs.get("render") == job_id:
            self._active_render_jobs.pop("render", None)

    def _record_transcript_recovery_success(self, job_id: str, result) -> None:
        summary = result.get("transcription_summary", {}) if isinstance(result, dict) else {}
        completed = int(summary.get("completed", 0))
        total = int(summary.get("total_sections", 0))
        failed = int(summary.get("failed", 0))
        self.render_jobs.update(
            job_id,
            status="completed",
            progress=100,
            message=f"Transcript recovery finished · {completed}/{total} sections ready · {failed} failed",
            output_path=str(result.get("transcript_file", "")) if isinstance(result, dict) else "",
        )
        if self._active_render_jobs.get("transcript_recovery") == job_id:
            self._active_render_jobs.pop("transcript_recovery", None)

    def _record_preview_ready(self, job_id: str) -> None:
        job = self.render_jobs.get(job_id)
        if job is not None and job.status not in {"failed", "cancelled"}:
            self.render_jobs.update(job_id, progress=100, message="Preview ready · awaiting export confirmation")
    def _on_project_updated(self, root, document) -> None:
        self._refresh_ffmpeg_capability(root)

    def _refresh_ffmpeg_capability(self, root=None) -> None:
        controller = self._controller
        if controller is None or not hasattr(controller, "render_button"):
            return
        project_root = Path(root) if root else self.project_context.root
        native_project = bool(
            project_root and (Path(project_root) / "hyperfame.project.json").is_file()
        )
        if project_root is None:
            ready, missing = False, ["active HyperFame project"]
        else:
            from .engines.video_renderer import check_render_capability
            ready, missing = check_render_capability(project_root)
        controller.render_button.setEnabled(bool(ready))
        if hasattr(controller, "render_status"):
            if ready and native_project:
                controller.render_status.setText(
                    "Ready · Native FFmpeg will render the saved timeline and its imported media. "
                    "Legacy narration/transcript pipeline files are not required."
                )
            elif ready:
                controller.render_status.setText(
                    "Ready · Original AI Video Studio pipeline export."
                )
            else:
                controller.render_status.setText("Not ready · " + ", ".join(missing))
        if native_project:
            controller.render_button.setToolTip(
                "Renders the active HyperFame timeline directly with native FFmpeg, including "
                "timeline media, text overlays and keyframes. Independent of the legacy pipeline, "
                "Scene Builder and HyperFrames."
            )
        else:
            controller.render_button.setToolTip(
                "Renders a legacy AI Video Studio project. It requires narration, transcript "
                "and pipeline media artifacts."
            )
    def set_active_project(self, root, document) -> None:
        if self._controller is None:
            return
        controller = self._controller
        if not root or not document:
            if hasattr(controller, "overview_project_label"):
                controller.overview_project_label.setText("No active project selected.")
            if hasattr(controller, "overview_queue_label"):
                controller.overview_queue_label.setText(f"{len(getattr(controller, 'queue_jobs', []))} jobs queued.")
            controller.folder.clear()
            controller.pipeline_project_path.clear()
            controller.render_project_path.clear()
            controller.folder.setReadOnly(True)
            controller.project_name.setReadOnly(True)
            self._refresh_ffmpeg_capability(None)
            return

        metadata = document.get("metadata", {})
        saved = metadata.get("ai_video_studio", {}) if isinstance(metadata, dict) else {}
        if not isinstance(saved, dict):
            saved = {}
        legacy_path = Path(root) / "project.json"
        if legacy_path.is_file():
            try:
                legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
                if isinstance(legacy, dict):
                    saved = {**saved, **legacy}
            except (OSError, ValueError):
                pass

        if hasattr(controller, "overview_project_label"):
            controller.overview_project_label.setText(f"{document.get('title') or Path(root).name}\n{root}")
        if hasattr(controller, "overview_queue_label"):
            controller.overview_queue_label.setText(f"{len(getattr(controller, 'queue_jobs', []))} jobs queued.")
        controller.project_name.setText(str(document.get("title") or Path(root).name))
        controller.project_name.setReadOnly(True)
        controller.folder.setText(str(root))
        controller.folder.setReadOnly(True)
        controller.script.setPlainText(str(saved.get("script") or ""))
        links = saved.get("youtube_links", [])
        controller.links.setPlainText("\n".join(str(item) for item in links) if isinstance(links, list) else "")
        for field_name, key in (("voice", "voice"), ("ratio", "aspect_ratio"), ("quality", "resolution")):
            combo = getattr(controller, field_name, None)
            value = str(saved.get(key) or "")
            if combo is not None and value:
                index = combo.findText(value)
                if index >= 0:
                    combo.setCurrentIndex(index)
        if hasattr(controller, "pipeline_project_path"):
            controller.pipeline_project_path.setText(str(root))
        if hasattr(controller, "render_project_path"):
            controller.render_project_path.setText(str(root))
        self._refresh_ffmpeg_capability(root)

    def navigate(self, index: int) -> None:
        if index in (0, 1, 2):
            self.studio_widget.setCurrentIndex(index)

    def closeEvent(self, event) -> None:
        if self.chatgpt_tunnel_process.state() != QProcess.NotRunning:
            self.chatgpt_tunnel_process.terminate()
            if not self.chatgpt_tunnel_process.waitForFinished(5000):
                self.chatgpt_tunnel_process.kill()
                self.chatgpt_tunnel_process.waitForFinished(2000)
            self._cleanup_chatgpt_tunnel_runtime()
        if self._controller is not None:
            controller = self._controller
            pipeline_thread = getattr(controller, "pipeline_thread", None)
            if pipeline_thread is not None and pipeline_thread.isRunning():
                cancel = getattr(controller, "cancel_pipeline", None)
                if callable(cancel):
                    cancel()
                QMessageBox.information(
                    self, "Production still running",
                    "Pipeline cancellation was requested. Wait for it to finish, then close HyperFame.",
                )
                event.ignore()
                return
            render_thread = getattr(controller, "render_thread", None)
            if render_thread is not None and render_thread.isRunning():
                QMessageBox.information(
                    self, "Render still running",
                    "The original FFmpeg render cannot be cancelled. Wait for it to finish, then close HyperFame.",
                )
                event.ignore()
                return
            if not controller.close():
                event.ignore()
                return
        super().closeEvent(event)
