"""Initial HyperFame desktop shell with an isolated HyperFrames feature page."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from hyperfame.core.feature_registry import FeatureInfo, FeatureRegistry, FeatureState
from hyperfame.core.settings import SettingsStore
from hyperfame.integrations.hyperframes.feature import HyperFramesFeature


class MainWindow(QMainWindow):
    def __init__(self, settings: SettingsStore) -> None:
        super().__init__()
        self.settings = settings
        self.hyperframes = HyperFramesFeature(settings)
        self.registry = FeatureRegistry()
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._read_stdout)
        self.process.readyReadStandardError.connect(self._read_stderr)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)

        self.setWindowTitle("HyperFame Studio")
        self.resize(1120, 760)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.tabs.addTab(self._home_page(), "Home")
        self.tabs.addTab(self._planned_page("AI Video Studio"), "AI Video Studio")
        self.tabs.addTab(self._planned_page("C Builder"), "C Builder")
        self.tabs.addTab(self._planned_page("PowerShell MCP"), "PowerShell MCP")
        self.tabs.addTab(self._hyperframes_page(), "HyperFrames")

        self._refresh_hyperframes_status()

    def _home_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        title = QLabel("HyperFame Studio")
        title.setStyleSheet("font-size: 26px; font-weight: 600;")
        layout.addWidget(title)
        layout.addWidget(
            QLabel(
                "Modular Python desktop foundation. Optional integrations are "
                "kept separate so the base application does not depend on them."
            )
        )
        layout.addWidget(
            QLabel(
                "This repository currently contains the application shell and "
                "integration foundation. Existing production modules must be "
                "imported from their source archives before they can be activated."
            )
        )
        layout.addStretch(1)
        return page

    def _planned_page(self, name: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(name))
        layout.addWidget(
            QLabel(
                "Module integration pending. This page is a navigation placeholder, "
                "not a claim that the original module has been ported."
            )
            )
        )
        layout.addStretch(1)
        return page

    def _hyperframes_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        heading = QLabel("HyperFrames — Optional Module")
        heading.setStyleSheet("font-size: 20px; font-weight: 600;")
        layout.addWidget(heading)

        self.enable_hyperframes = QCheckBox("Enable HyperFrames feature")
        self.enable_hyperframes.setChecked(self.hyperframes.enabled())
        self.enable_hyperframes.toggled.connect(self._toggle_hyperframes)
        layout.addWidget(self.enable_hyperframes)

        self.hyperframes_status = QLabel()
        self.hyperframes_status.setWordWrap(True)
        layout.addWidget(self.hyperframes_status)

        path_row = QHBoxLayout()
        self.project_path = QLineEdit(
            str(self.settings.get("hyperframes.last_project", "") or "")
        )
        self.project_path.setPlaceholderText("Choose a HyperFrames project folder")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_project)
        path_row.addWidget(self.project_path, 1)
        path_row.addWidget(browse)
        layout.addLayout(path_row)

        actions = QHBoxLayout()
        self.check_button = QPushButton("Check Project")
        self.preview_button = QPushButton("Start Preview")
        self.stop_button = QPushButton("Stop Process")
        self.render_button = QPushButton("Render…")
        self.check_button.clicked.connect(self._check_project)
        self.preview_button.clicked.connect(self._start_preview)
        self.stop_button.clicked.connect(self._stop_process)
        self.render_button.clicked.connect(self._render_project)
        for button in (
            self.check_button,
            self.preview_button,
            self.stop_button,
            self.render_button,
        ):
            actions.addWidget(button)
        layout.addLayout(actions)

        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("HyperFrames CLI output will appear here.")
        layout.addWidget(self.output, 1)
        return page

    def _toggle_hyperframes(self, enabled: bool) -> None:
        self.hyperframes.set_enabled(enabled)
        self._refresh_hyperframes_status()

    def _refresh_hyperframes_status(self) -> None:
        status = self.hyperframes.status()
        if hasattr(self, "hyperframes_status"):
            self.hyperframes_status.setText(status.message)
        if hasattr(self, "check_button"):
            can_run = status.enabled and status.installed
            self.check_button.setEnabled(can_run)
            self.preview_button.setEnabled(can_run)
            self.render_button.setEnabled(can_run)
            self.stop_button.setEnabled(self.process.state() != QProcess.ProcessState.NotRunning)

    def _browse_project(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select HyperFrames project")
        if folder:
            self.project_path.setText(folder)
            self.settings.set("hyperframes.last_project", folder)

    def _start_cli(self, command: list[str], working_directory: Path) -> None:
        if self.process.state() != QProcess.ProcessState.NotRunning:
            QMessageBox.information(self, "HyperFrames", "A HyperFrames process is already running.")
            return
        self.output.appendPlainText(f"> {Path(command[0]).name} {' '.join(command[1:])}")
        self.process.setWorkingDirectory(str(working_directory))
        self.process.setProgram(command[0])
        self.process.setArguments(command[1:])
        self.process.start()
        self._refresh_hyperframes_status()

    def _selected_project(self) -> Path:
        project = self.hyperframes.adapter.project_directory(self.project_path.text())
        self.settings.set("hyperframes.last_project", str(project))
        return project

    def _check_project(self) -> None:
        try:
            command, project = self.hyperframes.adapter.check_command(self._selected_project())
            self._start_cli(command, project)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "HyperFrames", str(exc))

    def _start_preview(self) -> None:
        try:
            command, project = self.hyperframes.adapter.preview_command(self._selected_project())
            self._start_cli(command, project)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "HyperFrames", str(exc))

    def _render_project(self) -> None:
        try:
            project = self._selected_project()
            output, _ = QFileDialog.getSaveFileName(
                self,
                "Render HyperFrames project",
                str(project / "renders" / "video.mp4"),
                "MP4 Video (*.mp4);;WebM Video (*.webm);;MOV Video (*.mov)",
            )
            if not output:
                return
            command, working_directory = self.hyperframes.adapter.render_command(
                project, output
            )
            self._start_cli(command, working_directory)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "HyperFrames", str(exc))

    def _stop_process(self) -> None:
        if self.process.state() == QProcess.ProcessState.NotRunning:
            return
        self.process.terminate()
        if not self.process.waitForFinished(2500):
            self.process.kill()
        self.output.appendPlainText("[HyperFrames process stopped]")
        self._refresh_hyperframes_status()

    def _read_stdout(self) -> None:
        data = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if data:
            self.output.appendPlainText(data.rstrip())

    def _read_stderr(self) -> None:
        data = bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace")
        if data:
            self.output.appendPlainText(data.rstrip())

    def _process_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        self.output.appendPlainText(f"[Process finished: exit code {exit_code}]")
        self._refresh_hyperframes_status()

    def _process_error(self, _error: QProcess.ProcessError) -> None:
        self.output.appendPlainText(f"[Process error: {self.process.errorString()}]")
        self._refresh_hyperframes_status()
