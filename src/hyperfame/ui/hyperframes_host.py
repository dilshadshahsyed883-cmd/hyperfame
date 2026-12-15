"""Isolated HyperFrames engine workspace hosted by the HyperFame UI shell."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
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
from hyperfame.integrations.hyperframes.feature import HyperFramesFeature
from hyperfame.integrations.hyperframes.project_sync import sync_project
from hyperfame.integrations.hyperframes.render_config import HyperFramesRenderConfig


class HyperFramesWorkspace(QWidget):
    """Own HyperFrames project sync and CLI lifecycle without replacing MainWindow."""

    def __init__(self, settings: SettingsStore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.feature = HyperFramesFeature(settings)
        self.current_project_root: Path | None = None
        self.current_project: dict | None = None
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._read_stdout)
        self.process.readyReadStandardError.connect(self._read_stderr)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 22)
        layout.setSpacing(12)

        heading = QLabel("HyperFrames — Official Rendering Engine")
        heading.setStyleSheet("font-size: 19px; font-weight: 700;")
        layout.addWidget(heading)
        layout.addWidget(QLabel(
            "Synchronize a native HyperFame timeline into the official HyperFrames "
            "workspace, then check, preview or render it. The upstream engine remains optional."
        ))

        project_row = QHBoxLayout()
        self.native_project_status = QLabel("No native HyperFame project selected.")
        self.native_project_status.setWordWrap(True)
        project_row.addWidget(self.native_project_status, 1)
        open_project = QPushButton("Open HyperFame Project…")
        open_project.clicked.connect(self._open_native_project)
        project_row.addWidget(open_project)
        layout.addLayout(project_row)

        self.enable_hyperframes = QCheckBox("Enable HyperFrames feature")
        self.enable_hyperframes.setChecked(self.feature.enabled())
        self.enable_hyperframes.toggled.connect(self._toggle_hyperframes)
        layout.addWidget(self.enable_hyperframes)

        self.hyperframes_status = QLabel()
        self.hyperframes_status.setWordWrap(True)
        layout.addWidget(self.hyperframes_status)

        path_row = QHBoxLayout()
        self.hf_project_path = QLineEdit(
            str(settings.get("hyperframes.last_project", "") or "")
        )
        self.hf_project_path.setPlaceholderText("Choose or synchronize a HyperFrames project folder")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_hf_project)
        path_row.addWidget(self.hf_project_path, 1)
        path_row.addWidget(browse)
        layout.addLayout(path_row)

        sync_row = QHBoxLayout()
        sync_button = QPushButton("Sync Current HyperFame Project")
        sync_button.clicked.connect(self._sync_hyperframes_project)
        sync_row.addWidget(sync_button)
        sync_row.addStretch(1)
        layout.addLayout(sync_row)

        render_form = QFormLayout()
        self.hf_format = QComboBox()
        self.hf_format.addItems(["mp4", "webm", "mov", "gif", "png-sequence", "hls"])
        self.hf_quality = QComboBox()
        self.hf_quality.addItems(["looks", "draft", "delivery", "standard", "high"])
        self.hf_fps = QDoubleSpinBox()
        self.hf_fps.setRange(1.0, 240.0)
        self.hf_fps.setDecimals(3)
        self.hf_fps.setValue(30.0)
        self.hf_workers = QSpinBox()
        self.hf_workers.setRange(0, 64)
        self.hf_workers.setSpecialValueText("Auto")
        self.hf_browser_gpu = QCheckBox("Disable browser GPU acceleration")
        render_form.addRow("Output format", self.hf_format)
        render_form.addRow("Quality", self.hf_quality)
        render_form.addRow("Frame rate", self.hf_fps)
        render_form.addRow("Render workers", self.hf_workers)
        render_form.addRow("Browser capture", self.hf_browser_gpu)
        layout.addLayout(render_form)

        actions = QHBoxLayout()
        self.check_button = QPushButton("Check Project")
        self.preview_button = QPushButton("Start Preview")
        self.stop_button = QPushButton("Stop Process")
        self.render_button = QPushButton("Render…")
        self.check_button.clicked.connect(self._check_project)
        self.preview_button.clicked.connect(self._start_preview)
        self.stop_button.clicked.connect(self._stop_process)
        self.render_button.clicked.connect(self._render_project)
        for button in (self.check_button, self.preview_button, self.stop_button, self.render_button):
            actions.addWidget(button)
        layout.addLayout(actions)

        self.hf_output = QPlainTextEdit()
        self.hf_output.setReadOnly(True)
        self.hf_output.setPlaceholderText("HyperFrames CLI output will appear here.")
        layout.addWidget(self.hf_output, 1)
        self._refresh_hyperframes_status()

    def _open_native_project(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open HyperFame project", "",
            f"HyperFame Project ({PROJECT_FILENAME});;JSON files (*.json)",
        )
        if not filename:
            return
        try:
            root, document = load_project(filename)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "HyperFrames", str(exc))
            return
        self.current_project_root = root
        self.current_project = document
        self.native_project_status.setText(
            f"Current project: {document.get('title', root.name)} — {root}"
        )
        saved = document.get("metadata", {}).get("hyperframes", {})
        workspace = saved.get("workspace") if isinstance(saved, dict) else None
        if workspace:
            self.hf_project_path.setText(str(root / workspace))
        self.hf_output.appendPlainText(f"[Opened native project: {root}]")

    def _toggle_hyperframes(self, enabled: bool) -> None:
        self.feature.set_enabled(enabled)
        self._refresh_hyperframes_status()

    def _refresh_hyperframes_status(self) -> None:
        status = self.feature.status()
        self.hyperframes_status.setText(status.message)
        can_run = status.enabled and status.installed
        for button in (
            getattr(self, "check_button", None),
            getattr(self, "preview_button", None),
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

    def _browse_hf_project(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select HyperFrames project")
        if folder:
            self.hf_project_path.setText(folder)
            self.settings.set("hyperframes.last_project", folder)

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

    def _start_preview(self) -> None:
        try:
            command, project = self.feature.adapter.preview_command(self._selected_hf_project())
            self._start_cli(command, project)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "HyperFrames", str(exc))

    def _render_project(self) -> None:
        try:
            project = self._selected_hf_project()
            render_format = self.hf_format.currentText()
            render_directory = project / "renders"
            render_directory.mkdir(parents=True, exist_ok=True)
            if render_format in {"png-sequence", "hls"}:
                output = QFileDialog.getExistingDirectory(
                    self, "Choose render output directory", str(render_directory)
                )
            else:
                filters = {
                    "mp4": "MP4 Video (*.mp4)",
                    "webm": "WebM Video (*.webm)",
                    "mov": "QuickTime MOV (*.mov)",
                    "gif": "Animated GIF (*.gif)",
                }
                output, _ = QFileDialog.getSaveFileName(
                    self, "Render HyperFrames project",
                    str(render_directory / f"video.{render_format}"),
                    filters[render_format],
                )
                if output and Path(output).suffix.lower() != f".{render_format}":
                    output = f"{output}.{render_format}"
            if not output:
                return
            command, working_directory = self.feature.adapter.render_command(
                project, output, config=self._hyperframes_render_config()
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
        self._refresh_hyperframes_status()

    def _read_stdout(self) -> None:
        data = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if data:
            self.hf_output.appendPlainText(data.rstrip())

    def _read_stderr(self) -> None:
        data = bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace")
        if data:
            self.hf_output.appendPlainText(data.rstrip())

    def _process_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        self.hf_output.appendPlainText(f"[Process finished: exit code {exit_code}]")
        self._refresh_hyperframes_status()

    def _process_error(self, _error: QProcess.ProcessError) -> None:
        self.hf_output.appendPlainText(f"[Process error: {self.process.errorString()}]")
        self._refresh_hyperframes_status()
