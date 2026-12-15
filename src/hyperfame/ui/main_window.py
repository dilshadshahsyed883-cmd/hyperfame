"""HyperFame desktop workspace shell and initial project/media workflows."""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QInputDialog,
    QPushButton,
    QPlainTextEdit,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from hyperfame.core.editorial_planner import build_visual_plan, plan_to_dict
from hyperfame.core.media_library import MediaAsset, scan_media_folder
from hyperfame.core.project import (
    PROJECT_FILENAME,
    create_project,
    load_project,
    save_project,
)
from hyperfame.core.settings import SettingsStore
from hyperfame.core.transcript import parse_subtitles
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineError
from hyperfame.core.timeline_ops import (
    add_clip,
    add_track,
    move_clip,
    remove_clip,
    split_clip,
    trim_clip,
)
from hyperfame.integrations.hyperframes.feature import HyperFramesFeature
from hyperfame.integrations.hyperframes.project_sync import sync_project
from hyperfame.integrations.hyperframes.render_config import HyperFramesRenderConfig
from hyperfame.modules.ai_video_studio.host import AIStudioHost


class MainWindow(QMainWindow):
    def __init__(self, settings: SettingsStore) -> None:
        super().__init__()
        self.settings = settings
        self.hyperframes = HyperFramesFeature(settings)
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._read_stdout)
        self.process.readyReadStandardError.connect(self._read_stderr)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)
        self.current_project_root: Path | None = None
        self.current_project: dict | None = None
        self.media_assets: list[MediaAsset] = []
        self.transcript_cues = []
        self.visual_plan = []

        self.setWindowTitle("HyperFame Studio")
        self.resize(1240, 820)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.tabs.addTab(self._home_page(), "Home")
        self.tabs.addTab(self._projects_page(), "Projects")
        self.tabs.addTab(self._media_page(), "Media Library")
        self.tabs.addTab(self._narration_page(), "Narration")
        self.tabs.addTab(self._visual_plan_page(), "Visual Plan")
        self.tabs.addTab(self._timeline_page(), "Timeline")
        self.ai_studio_host = AIStudioHost()
        self.tabs.addTab(self.ai_studio_host, "AI Video Studio")
        self.tabs.addTab(self._planned_page("C Builder"), "C Builder")
        self.tabs.addTab(self._mcp_module_page(), "PowerShell MCP")
        self.tabs.addTab(self._hyperframes_page(), "HyperFrames")
        self._refresh_hyperframes_status()
        self._refresh_project_status()

    def _home_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        title = QLabel("HyperFame Studio")
        title.setStyleSheet("font-size: 26px; font-weight: 600;")
        layout.addWidget(title)
        layout.addWidget(
            QLabel(
                "A modular documentary-production desktop application. "
                "Project, media, narration and timeline foundations are independent "
                "of optional rendering integrations."
            )
        )
        self.home_project_status = QLabel("No project open.")
        layout.addWidget(self.home_project_status)
        layout.addWidget(
            QLabel(
                "AI Video Studio, C Builder and PowerShell MCP are shown as "
                "integration targets until their original source modules are ported."
            )
        )
        layout.addStretch(1)
        return page

    def _projects_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Project Management"))

        form = QFormLayout()
        self.project_title = QLineEdit("Untitled Documentary")
        self.project_parent = QLineEdit()
        browse_parent = QPushButton("Choose folder…")
        browse_parent.clicked.connect(self._browse_project_parent)
        parent_row = QHBoxLayout()
        parent_row.addWidget(self.project_parent, 1)
        parent_row.addWidget(browse_parent)
        form.addRow("Project title", self.project_title)
        form.addRow("Create inside", parent_row)

        self.project_width = QSpinBox()
        self.project_width.setRange(320, 7680)
        self.project_width.setValue(1920)
        self.project_height = QSpinBox()
        self.project_height.setRange(240, 4320)
        self.project_height.setValue(1080)
        self.project_fps = QDoubleSpinBox()
        self.project_fps.setRange(1.0, 240.0)
        self.project_fps.setDecimals(3)
        self.project_fps.setValue(30.0)
        form.addRow("Width", self.project_width)
        form.addRow("Height", self.project_height)
        form.addRow("Frame rate", self.project_fps)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        create_button = QPushButton("Create Project")
        open_button = QPushButton("Open Project…")
        create_button.clicked.connect(self._create_project)
        open_button.clicked.connect(self._open_project)
        buttons.addWidget(create_button)
        buttons.addWidget(open_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.project_status = QLabel("No project open.")
        self.project_status.setWordWrap(True)
        layout.addWidget(self.project_status)
        layout.addStretch(1)
        return page

    def _media_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Non-destructive media inventory"))
        buttons = QHBoxLayout()
        scan_button = QPushButton("Scan Media Folder…")
        add_button = QPushButton("Add Scan Results to Current Project")
        timeline_button = QPushButton("Add Selected Asset to Timeline")
        scan_button.clicked.connect(self._scan_media)
        add_button.clicked.connect(self._add_media_to_project)
        timeline_button.clicked.connect(self._add_selected_media_to_timeline)
        buttons.addWidget(scan_button)
        buttons.addWidget(add_button)
        buttons.addWidget(timeline_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.media_status = QLabel("Choose a folder to inventory video, image and audio assets.")
        layout.addWidget(self.media_status)
        self.media_table = QTableWidget(0, 6)
        self.media_table.setHorizontalHeaderLabels(
            ["Filename", "Type", "Duration", "Dimensions", "Size", "Relative path"]
        )
        self.media_table.setSortingEnabled(True)
        self.media_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.media_table, 1)
        return page

    def _narration_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Narration transcript import"))
        buttons = QHBoxLayout()
        import_button = QPushButton("Import SRT / WebVTT…")
        import_button.clicked.connect(self._import_transcript)
        buttons.addWidget(import_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.transcript_status = QLabel("No transcript imported.")
        layout.addWidget(self.transcript_status)
        self.transcript_table = QTableWidget(0, 4)
        self.transcript_table.setHorizontalHeaderLabels(
            ["#", "Start", "End", "Narration text"]
        )
        self.transcript_table.setSortingEnabled(False)
        self.transcript_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.transcript_table, 1)
        return page

    def _visual_plan_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Narration-driven media shortlist"))
        controls = QHBoxLayout()
        self.video_mix = QDoubleSpinBox()
        self.video_mix.setRange(0.0, 100.0)
        self.video_mix.setDecimals(1)
        self.video_mix.setValue(70.0)
        generate = QPushButton("Generate Visual Plan")
        apply_plan = QPushButton("Apply Plan to Timeline")
        generate.clicked.connect(self._generate_visual_plan)
        apply_plan.clicked.connect(self._apply_visual_plan_to_timeline)
        controls.addWidget(QLabel("Video share (%)"))
        controls.addWidget(self.video_mix)
        controls.addWidget(QLabel("Image share (%)"))
        self.image_mix_label = QLabel("30.0%")
        self.video_mix.valueChanged.connect(
            lambda value: self.image_mix_label.setText(f"{100.0 - value:.1f}%")
        )
        controls.addWidget(self.image_mix_label)
        controls.addWidget(generate)
        controls.addWidget(apply_plan)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.visual_plan_status = QLabel(
            "Import a transcript and scan a media folder before generating a visual plan."
        )
        layout.addWidget(self.visual_plan_status)
        self.visual_plan_table = QTableWidget(0, 6)
        self.visual_plan_table.setHorizontalHeaderLabels(
            ["Cue", "Start", "Media type", "Selected asset", "Match", "Keywords"]
        )
        self.visual_plan_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.visual_plan_table, 1)
        return page

    def _timeline_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Application-owned timeline model"))
        self.timeline_status = QLabel(
            "Add media from the Media Library, manage tracks and remove clips. "
            "Full drag-and-drop editing is a later module."
        )
        layout.addWidget(self.timeline_status)
        self.timeline_table = QTableWidget(0, 6)
        self.timeline_table.setHorizontalHeaderLabels(
            ["Clip", "Track", "Kind", "Start", "Duration", "End"]
        )
        self.timeline_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.timeline_table, 1)
        timeline_actions = QHBoxLayout()
        add_track_button = QPushButton("Add Track")
        move_clip_button = QPushButton("Move Clip")
        trim_clip_button = QPushButton("Trim Duration")
        split_clip_button = QPushButton("Split at Time")
        remove_clip_button = QPushButton("Remove Selected Clip")
        refresh = QPushButton("Refresh Timeline")
        add_track_button.clicked.connect(self._add_timeline_track)
        move_clip_button.clicked.connect(self._move_selected_timeline_clip)
        trim_clip_button.clicked.connect(self._trim_selected_timeline_clip)
        split_clip_button.clicked.connect(self._split_selected_timeline_clip)
        remove_clip_button.clicked.connect(self._remove_selected_timeline_clip)
        refresh.clicked.connect(self._refresh_timeline)
        for button in (add_track_button, move_clip_button, trim_clip_button, split_clip_button, remove_clip_button, refresh):
            timeline_actions.addWidget(button)
        timeline_actions.addStretch(1)
        layout.addLayout(timeline_actions)
        return page

    def _mcp_module_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("PowerShell MCP — Windows automation"))
        layout.addWidget(
            QLabel(
                "The supplied merged source includes the PowerShell MCP server and "
                "its manual Start/Stop, DPAPI key and tunnel controls inside the "
                "AI Video Studio workspace."
            )
        )
        open_button = QPushButton("Open integrated Windows MCP controls")
        open_button.clicked.connect(self._open_integrated_mcp_controls)
        layout.addWidget(open_button)
        layout.addStretch(1)
        return page

    def _open_integrated_mcp_controls(self) -> None:
        self.tabs.setCurrentWidget(self.ai_studio_host)
        workspace = self.ai_studio_host.workspace
        if workspace is not None:
            # The imported merged workspace places Windows MCP at navigation index 5.
            workspace.navigate(5)

    def _planned_page(self, name: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(name))
        layout.addWidget(
            QLabel(
                "Source integration pending. This is a navigation placeholder, "
                "not a claim that the original module has been ported."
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
        self.hf_project_path = QLineEdit(
            str(self.settings.get("hyperframes.last_project", "") or "")
        )
        self.hf_project_path.setPlaceholderText("Choose a HyperFrames project folder")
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
        for button in (
            self.check_button, self.preview_button, self.stop_button, self.render_button
        ):
            actions.addWidget(button)
        layout.addLayout(actions)

        self.hf_output = QPlainTextEdit()
        self.hf_output.setReadOnly(True)
        self.hf_output.setPlaceholderText("HyperFrames CLI output will appear here.")
        layout.addWidget(self.hf_output, 1)
        return page

    def _browse_project_parent(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose parent folder")
        if folder:
            self.project_parent.setText(folder)

    def _create_project(self) -> None:
        parent_text = self.project_parent.text().strip()
        title = self.project_title.text().strip()
        if not parent_text or not title:
            QMessageBox.information(self, "Project", "Enter a project title and choose a folder.")
            return
        folder_name = re.sub(r"[^A-Za-z0-9._ -]+", "", title).strip(" .") or "Untitled Project"
        root = Path(parent_text).expanduser() / folder_name
        try:
            document = create_project(
                root,
                title,
                width=self.project_width.value(),
                height=self.project_height.value(),
                fps=self.project_fps.value(),
            )
            self._set_current_project(root, document)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Project", str(exc))

    def _open_project(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open HyperFame project", "", f"HyperFame Project ({PROJECT_FILENAME})"
        )
        if not filename:
            return
        try:
            root, document = load_project(filename)
            self._set_current_project(root, document)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Project", str(exc))

    def _set_current_project(self, root: Path, document: dict) -> None:
        self.current_project_root = root
        self.current_project = document
        self.project_status.setText(f"Open project: {document.get('title', root.name)}\n{root}")
        self._refresh_project_status()
        self._refresh_timeline()

    def _refresh_project_status(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            message = "No project open."
        else:
            message = (
                f"Current project: {self.current_project.get('title', self.current_project_root.name)} "
                f"— {self.current_project_root}"
            )
        if hasattr(self, "project_status"):
            self.project_status.setText(message)
        if hasattr(self, "home_project_status"):
            self.home_project_status.setText(message)

    def _scan_media(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose media folder")
        if not folder:
            return
        try:
            self.media_assets = scan_media_folder(folder)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Media Library", str(exc))
            return
        self.media_table.setSortingEnabled(False)
        self.media_table.setRowCount(len(self.media_assets))
        for row, asset in enumerate(self.media_assets):
            duration = f"{asset.duration:.3f}s" if asset.duration is not None else "—"
            dimensions = (
                f"{asset.width} × {asset.height}"
                if asset.width and asset.height else "—"
            )
            values = [
                asset.filename,
                asset.media_type,
                duration,
                dimensions,
                self._format_size(asset.size_bytes),
                asset.relative_path,
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, asset.asset_id)
                self.media_table.setItem(row, column, cell)
        self.media_table.setSortingEnabled(True)
        self.media_status.setText(
            f"Found {len(self.media_assets)} supported media files in {folder}. "
            "Original files were not modified."
        )

    def _add_media_to_project(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "Media Library", "Open a project first.")
            return
        if not self.media_assets:
            QMessageBox.information(self, "Media Library", "Scan a media folder first.")
            return
        existing = {
            item.get("asset_id") for item in self.current_project.get("assets", [])
            if isinstance(item, dict)
        }
        added = 0
        for asset in self.media_assets:
            if asset.asset_id not in existing:
                self.current_project.setdefault("assets", []).append(asset.to_dict())
                existing.add(asset.asset_id)
                added += 1
        try:
            save_project(self.current_project_root, self.current_project)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Media Library", str(exc))
            return
        self.media_status.setText(
            f"Added {added} new assets. Project now contains "
            f"{len(self.current_project.get('assets', []))} media assets."
        )

    def _add_selected_media_to_timeline(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "Timeline", "Open a project first.")
            return
        row = self.media_table.currentRow()
        if row < 0 or self.media_table.item(row, 0) is None:
            QMessageBox.information(self, "Timeline", "Select a media asset first.")
            return
        asset_id = self.media_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        asset = next((item for item in self.media_assets if item.asset_id == asset_id), None)
        if asset is None:
            QMessageBox.warning(self, "Timeline", "The selected media asset is no longer in the scan.")
            return
        try:
            timeline = TimelineDocument.from_dict(self.current_project.get("timeline", {}))
            track = next(
                (item for item in timeline.tracks if item.kind == asset.media_type),
                None,
            )
            if track is None:
                track = add_track(timeline, f"{asset.media_type.title()} 1", kind=asset.media_type)
            duration = asset.duration if asset.duration and asset.duration > 0 else 5.0
            clip = TimelineClip(
                asset_id=asset.asset_id,
                track_id=track.track_id,
                start=timeline.duration,
                duration=duration,
                kind=asset.media_type,
                label=asset.filename,
            )
            add_clip(timeline, clip)
            self.current_project["timeline"] = timeline.to_dict()
            save_project(self.current_project_root, self.current_project)
            self._refresh_timeline()
            self.timeline_status.setText(
                f"Added {asset.filename} to {track.name} at {self._format_time(clip.start)}."
            )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Timeline", str(exc))

    def _add_timeline_track(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "Timeline", "Open a project first.")
            return
        name, accepted = QInputDialog.getText(self, "Add Track", "Track name:")
        if not accepted or not name.strip():
            return
        try:
            timeline = TimelineDocument.from_dict(self.current_project.get("timeline", {}))
            add_track(timeline, name)
            self.current_project["timeline"] = timeline.to_dict()
            save_project(self.current_project_root, self.current_project)
            self._refresh_timeline()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Timeline", str(exc))

    def _selected_timeline_clip_id(self) -> str | None:
        row = self.timeline_table.currentRow()
        if row < 0 or self.timeline_table.item(row, 0) is None:
            return None
        value = self.timeline_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        return str(value) if value else None

    def _move_selected_timeline_clip(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "Timeline", "Open a project first.")
            return
        clip_id = self._selected_timeline_clip_id()
        if not clip_id:
            QMessageBox.information(self, "Timeline", "Select a clip first.")
            return
        value, accepted = QInputDialog.getDouble(
            self, "Move Clip", "New timeline start (seconds):",
            0.0, 0.0, 100000.0, 3,
        )
        if not accepted:
            return
        self._edit_timeline_clip(
            clip_id, lambda timeline: move_clip(timeline, clip_id, start=value)
        )

    def _trim_selected_timeline_clip(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "Timeline", "Open a project first.")
            return
        clip_id = self._selected_timeline_clip_id()
        if not clip_id:
            QMessageBox.information(self, "Timeline", "Select a clip first.")
            return
        value, accepted = QInputDialog.getDouble(
            self, "Trim Clip", "New visible duration (seconds):",
            5.0, 0.001, 100000.0, 3,
        )
        if not accepted:
            return
        self._edit_timeline_clip(
            clip_id, lambda timeline: trim_clip(timeline, clip_id, duration=value)
        )

    def _split_selected_timeline_clip(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "Timeline", "Open a project first.")
            return
        clip_id = self._selected_timeline_clip_id()
        if not clip_id:
            QMessageBox.information(self, "Timeline", "Select a clip first.")
            return
        value, accepted = QInputDialog.getDouble(
            self, "Split Clip", "Absolute timeline time (seconds):",
            1.0, 0.0, 100000.0, 3,
        )
        if not accepted:
            return
        self._edit_timeline_clip(
            clip_id, lambda timeline: split_clip(timeline, clip_id, at_time=value)
        )

    def _edit_timeline_clip(self, clip_id: str, operation) -> None:
        try:
            timeline = TimelineDocument.from_dict(self.current_project.get("timeline", {}))
            operation(timeline)
            self.current_project["timeline"] = timeline.to_dict()
            save_project(self.current_project_root, self.current_project)
            self._refresh_timeline()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Timeline", str(exc))

    def _remove_selected_timeline_clip(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "Timeline", "Open a project first.")
            return
        row = self.timeline_table.currentRow()
        if row < 0 or self.timeline_table.item(row, 0) is None:
            QMessageBox.information(self, "Timeline", "Select a clip first.")
            return
        clip_id = self.timeline_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        try:
            timeline = TimelineDocument.from_dict(self.current_project.get("timeline", {}))
            remove_clip(timeline, str(clip_id))
            self.current_project["timeline"] = timeline.to_dict()
            save_project(self.current_project_root, self.current_project)
            self._refresh_timeline()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Timeline", str(exc))

    def _import_transcript(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Import transcript", "", "Subtitles (*.srt *.vtt);;All files (*)"
        )
        if not filename:
            return
        try:
            cues = parse_subtitles(filename)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Narration", str(exc))
            return
        self.transcript_cues = cues
        self.transcript_table.setRowCount(len(cues))
        for row, cue in enumerate(cues):
            values = [
                str(cue.index),
                self._format_time(cue.start),
                self._format_time(cue.end),
                cue.text,
            ]
            for column, value in enumerate(values):
                self.transcript_table.setItem(row, column, QTableWidgetItem(value))
        if self.current_project is not None and self.current_project_root is not None:
            self.current_project.setdefault("metadata", {})["transcript"] = {
                "source_name": Path(filename).name,
                "cues": [cue.to_dict() for cue in cues],
            }
            try:
                save_project(self.current_project_root, self.current_project)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Narration", f"Transcript loaded but not saved: {exc}")
        self.transcript_status.setText(f"Imported {len(cues)} transcript cues from {filename}")

    def _generate_visual_plan(self) -> None:
        if not self.transcript_cues:
            QMessageBox.information(self, "Visual Plan", "Import a transcript first.")
            return
        if not self.media_assets:
            QMessageBox.information(self, "Visual Plan", "Scan a media folder first.")
            return
        video_percent = self.video_mix.value()
        image_percent = 100.0 - video_percent
        try:
            items = build_visual_plan(
                self.transcript_cues,
                self.media_assets,
                video_percent=video_percent,
                image_percent=image_percent,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Visual Plan", str(exc))
            return
        self.visual_plan = plan_to_dict(items)
        self.visual_plan_table.setRowCount(len(items))
        missing = 0
        for row, item in enumerate(items):
            if item.asset_id is None:
                missing += 1
            values = [
                str(item.cue_index),
                self._format_time(item.start),
                item.media_type or "Needs visual",
                Path(item.asset_path).name if item.asset_path else "No match",
                f"{item.match_score:.0%}" if item.asset_id else "—",
                ", ".join(item.keywords),
            ]
            for column, value in enumerate(values):
                self.visual_plan_table.setItem(row, column, QTableWidgetItem(value))
        if self.current_project is not None and self.current_project_root is not None:
            self.current_project.setdefault("metadata", {})["visual_plan"] = self.visual_plan
            try:
                save_project(self.current_project_root, self.current_project)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Visual Plan", f"Plan generated but not saved: {exc}")
        self.visual_plan_status.setText(
            f"Created {len(items)} visual slots; {missing} need manual visual selection. "
            "This is deterministic filename/keyword matching, not AI-generated editorial judgment."
        )

    def _apply_visual_plan_to_timeline(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "Visual Plan", "Open a project first.")
            return
        if not self.visual_plan:
            QMessageBox.information(self, "Visual Plan", "Generate a visual plan first.")
            return
        assets = {asset.asset_id: asset for asset in self.media_assets}
        try:
            timeline = TimelineDocument.from_dict(self.current_project.get("timeline", {}))
            # Re-applying a plan replaces only clips generated by the prior visual plan.
            timeline.clips = [
                clip for clip in timeline.clips
                if clip.properties.get("generated_by") != "visual_plan"
            ]
            timeline.duration = max(
                (clip.end for clip in timeline.clips), default=0.0
            )
            tracks = {track.kind: track for track in timeline.tracks}
            added = 0
            for item in self.visual_plan:
                asset = assets.get(item.get("asset_id"))
                if asset is None:
                    continue
                track = tracks.get(asset.media_type)
                if track is None:
                    track = add_track(
                        timeline,
                        f"{asset.media_type.title()} 1",
                        kind=asset.media_type,
                    )
                    tracks[asset.media_type] = track
                clip = TimelineClip(
                    asset_id=asset.asset_id,
                    track_id=track.track_id,
                    start=float(item["start"]),
                    duration=float(item["duration"]),
                    kind=asset.media_type,
                    label=asset.filename,
                    properties={
                        "generated_by": "visual_plan",
                        "cue_index": item.get("cue_index"),
                    },
                )
                add_clip(timeline, clip)
                added += 1
            self.current_project["timeline"] = timeline.to_dict()
            save_project(self.current_project_root, self.current_project)
            self._refresh_timeline()
            self.timeline_status.setText(
                f"Applied {added} planned visuals to the timeline. "
                "Unmatched narration cues remain available for manual coverage."
            )
        except (OSError, KeyError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Visual Plan", str(exc))

    def _refresh_timeline(self) -> None:
        if self.current_project is None:
            self.timeline_table.setRowCount(0)
            self.timeline_status.setText("Open a project to inspect its timeline.")
            return
        raw = self.current_project.get("timeline", {})
        try:
            timeline = TimelineDocument.from_dict(raw)
        except (TimelineError, TypeError, ValueError) as exc:
            self.timeline_status.setText(f"Timeline data needs attention: {exc}")
            return
        tracks = {track.track_id: track.name for track in timeline.tracks}
        self.timeline_table.setRowCount(len(timeline.clips))
        for row, clip in enumerate(sorted(timeline.clips, key=lambda item: item.start)):
            values = [
                clip.label or clip.clip_id[:8],
                tracks.get(clip.track_id, clip.track_id),
                clip.kind,
                self._format_time(clip.start),
                self._format_time(clip.duration),
                self._format_time(clip.end),
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, clip.clip_id)
                self.timeline_table.setItem(row, column, cell)
        self.timeline_status.setText(
            f"{len(timeline.tracks)} tracks · {len(timeline.clips)} clips · "
            f"{self._format_time(timeline.duration)} declared duration"
        )

    @staticmethod
    def _format_size(size: int) -> str:
        value = float(size)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if value < 1024 or unit == "TB":
                return f"{value:.1f} {unit}"
            value /= 1024
        return f"{value:.1f} TB"

    @staticmethod
    def _format_time(seconds: float) -> str:
        total_ms = max(0, round(seconds * 1000))
        hours, remainder = divmod(total_ms, 3_600_000)
        minutes, remainder = divmod(remainder, 60_000)
        secs, millis = divmod(remainder, 1000)
        return f"{hours:02}:{minutes:02}:{secs:02}.{millis:03}"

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
            self.stop_button.setEnabled(
                self.process.state() != QProcess.ProcessState.NotRunning
            )

    def _sync_hyperframes_project(self) -> None:
        if self.current_project is None or self.current_project_root is None:
            QMessageBox.information(self, "HyperFrames", "Open a native HyperFame project first.")
            return
        try:
            result = sync_project(self.current_project_root, self.current_project)
            project_settings = self.current_project.get("settings", {})
            if isinstance(project_settings, dict) and project_settings.get("fps"):
                self.hf_fps.setValue(float(project_settings["fps"]))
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

    def _selected_hf_project(self) -> Path:
        project = self.hyperframes.adapter.project_directory(self.hf_project_path.text())
        self.settings.set("hyperframes.last_project", str(project))
        return project

    def _check_project(self) -> None:
        try:
            command, project = self.hyperframes.adapter.check_command(
                self._selected_hf_project()
            )
            self._start_cli(command, project)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "HyperFrames", str(exc))

    def _start_preview(self) -> None:
        try:
            command, project = self.hyperframes.adapter.preview_command(
                self._selected_hf_project()
            )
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
                extension = render_format
                output, _ = QFileDialog.getSaveFileName(
                    self,
                    "Render HyperFrames project",
                    str(render_directory / f"video.{extension}"),
                    filters[render_format],
                )
                if output and Path(output).suffix.lower() != f".{extension}":
                    output = f"{output}.{extension}"
            if not output:
                return
            command, working_directory = self.hyperframes.adapter.render_command(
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
            self.hyperframes.adapter.stop_process_tree(int(self.process.processId()))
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
