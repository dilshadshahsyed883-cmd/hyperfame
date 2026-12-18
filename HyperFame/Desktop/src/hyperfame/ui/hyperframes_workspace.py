"""Dedicated HyperFrames navigation, project selection and render queue."""
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker, QItemSelectionModel
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMessageBox,
    QTabWidget, QVBoxLayout, QWidget, QAbstractItemView, QHeaderView, QTableWidgetItem,
)

from hyperfame.core.project import load_project
from hyperfame.integrations.hyperframes.segments import discover_segments
from hyperfame.ui.render_jobs import RenderJobsPanel
from hyperfame.ui.components import ActionButton, Panel, SectionHeading, muted, page_header
from hyperfame.ui.pages import _table
from hyperfame.ui.chrome_launcher import find_chrome_executable, launch_local_chrome


class HyperFramesPage(QWidget):
    def __init__(self, context, engine, parent=None):
        super().__init__(parent)
        self.context, self.engine = context, engine
        self._preview_request = None
        self._segments_root = None
        self.workspace_tabs = QTabWidget(self)
        self.workspace_tabs.setDocumentMode(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.workspace_tabs)

        projects = QWidget()
        projects_layout = QVBoxLayout(projects)
        projects_layout.setContentsMargins(24, 22, 24, 24)
        projects_layout.setSpacing(16)
        refresh = ActionButton("Refresh Projects", "ghost")
        refresh.clicked.connect(self.refresh_projects)
        projects_layout.addWidget(page_header(
            "Projects", "Select a Studio project containing HyperFrames segments.", [refresh]
        ))

        active = Panel()
        self.active_project_details = QLabel()
        self.active_project_details.setWordWrap(True)
        active.layout_box.addWidget(SectionHeading("Active project"))
        active.layout_box.addWidget(self.active_project_details)
        self.open_button = ActionButton("Open Segments", "primary")
        self.open_button.setStyleSheet("QPushButton:disabled { color: #9ca3af; background: #f9fafb; border: 1px solid #e5e7eb; }")
        self.open_button.clicked.connect(lambda: self.open_project(self.context.root))
        active.layout_box.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignLeft)
        projects_layout.addWidget(active)

        recent = Panel()
        recent.layout_box.addWidget(SectionHeading("Recent projects"))
        self.projects = _table(
            ["PROJECT", "RESOLUTION", "FRAME RATE", "FOLDER", "SEGMENTS", "ACTIONS"], [], 240
        )
        self.projects.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.projects.horizontalHeader().setStretchLastSection(False)
        self.projects.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.projects.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.projects.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        for column, width in ((0, 200), (1, 125), (2, 105), (4, 100), (5, 120)):
            self.projects.setColumnWidth(column, width)
        self.projects.itemActivated.connect(self._activate_project_row)
        self.projects_empty = muted("No recent projects have been opened yet.")
        recent.layout_box.addWidget(self.projects)
        recent.layout_box.addWidget(self.projects_empty)
        projects_layout.addWidget(recent)
        projects_layout.addStretch(1)
        self.workspace_tabs.addTab(projects, "1. Projects")

        segments = QWidget()
        segment_layout = QVBoxLayout(segments)
        segment_layout.setContentsMargins(24, 22, 24, 24)
        segment_layout.setSpacing(16)
        self.preview_button = ActionButton("Open in Chrome", "primary")
        self.preview_button.setStyleSheet("QPushButton:disabled { color: #9ca3af; background: #f9fafb; border: 1px solid #e5e7eb; }")
        self.preview_button.clicked.connect(self.open_preview)
        refresh_segments = ActionButton("Refresh Segments", "ghost")
        refresh_segments.clicked.connect(self.refresh_segments)
        segment_layout.addWidget(page_header("Segments", "", [refresh_segments, self.preview_button]))

        panel = Panel()
        self.segment_title = QLabel("Select a HyperFrames project")
        self.segment_title.setObjectName("SectionTitle")
        panel.layout_box.addWidget(self.segment_title)
        self.segment_details = muted("")
        panel.layout_box.addWidget(self.segment_details)
        controls = QHBoxLayout()
        self.select_all_button = ActionButton("Select All", "ghost")
        self.clear_selection_button = ActionButton("Clear Selection", "ghost")
        self.select_all_button.clicked.connect(lambda: self.segments.selectAll())
        self.clear_selection_button.clicked.connect(lambda: self.segments.clearSelection())
        controls.addWidget(self.select_all_button)
        controls.addWidget(self.clear_selection_button)
        controls.addStretch()
        self.selection_label = muted("0 selected")
        controls.addWidget(self.selection_label)
        panel.layout_box.addLayout(controls)
        self.segments = _table(["SEGMENT", "START", "END", "DURATION", "STATUS"], [], 180)
        self.segments.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.segments.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 120), (2, 120), (3, 120), (4, 150)):
            self.segments.setColumnWidth(column, width)
        self.segments.itemSelectionChanged.connect(self._update_selection)
        panel.layout_box.addWidget(self.segments)
        self.segments_empty = muted("No HyperFrames segments in the active project.")
        panel.layout_box.addWidget(self.segments_empty)
        segment_layout.addWidget(panel)

        render_panel = Panel()
        render_panel.layout_box.addWidget(SectionHeading("Render settings"))
        self.render_status = muted("")
        render_panel.layout_box.addWidget(self.render_status)
        render_panel.layout_box.addWidget(engine.settings_panel)
        # Keep the existing engine controls and dialogs; only their layout changes.
        render_panel.layout_box.addWidget(muted("HyperFrames workspace"))
        engine.render_button.setObjectName("PrimaryButton")
        engine.render_button.setStyleSheet("QPushButton:disabled { color: #9ca3af; background: #f9fafb; border: 1px solid #e5e7eb; }")
        render_panel.layout_box.addWidget(engine)
        engine.show()
        segment_layout.addWidget(render_panel)
        segment_layout.addStretch(1)
        engine.render_button.clicked.connect(self.render_selected)
        engine.previewReady.connect(self.preview_ready)
        engine.previewError.connect(self.preview_error)
        self.workspace_tabs.addTab(segments, "2. Segments")

        queue = QWidget()
        queue_layout = QVBoxLayout(queue)
        self.queue = RenderJobsPanel(engine.render_jobs, queue)
        self.queue.cancelRequested.connect(engine.cancel_segment_job)
        self.queue.cancelAllRequested.connect(engine._stop_process)
        self.queue.clearFinishedRequested.connect(engine.render_jobs.clear_finished)
        queue_layout.addWidget(self.queue)
        queue_layout.addStretch()
        self.workspace_tabs.addTab(queue, "3. Render Queue")
        context.projectChanged.connect(self._clear_preview_request)
        context.projectChanged.connect(self.refresh_projects)
        context.projectChanged.connect(self.refresh_segments)
        context.projectUpdated.connect(self._clear_preview_request)
        context.projectUpdated.connect(self.refresh_segments)
        context.projectUpdated.connect(self.refresh_projects)
        engine.previewAvailabilityChanged.connect(self.refresh_segments)
        self.workspace_tabs.currentChanged.connect(self._refresh_project_tab)
        self.refresh_projects()
        self.refresh_segments()

    def _refresh_project_tab(self, index):
        if index == 0:
            self.refresh_projects()
        elif index == 1:
            self.refresh_segments()

    def refresh_projects(self, *_):
        active_root = self.context.root
        active_document = self.context.document
        paths = list(dict.fromkeys(([str(active_root)] if active_root else []) + self.context.recent_projects()))
        self.projects.setRowCount(0)
        active_count = 0
        seen = set()
        for path in paths:
            available = True
            try:
                root, document = load_project(path)
                if root == active_root and active_document is not None:
                    document = active_document
                segments = discover_segments(root, document)
                settings = document.get("settings", {})
                values = [
                    str(document.get("title") or root.name),
                    f"{settings.get('width', '?')} × {settings.get('height', '?')}",
                    f"{settings.get('fps', '?')} fps",
                    str(root), str(len(segments)), "",
                ]
            except (OSError, ValueError, KeyError):
                root, segments, available = Path(path), [], False
                values = [root.name or str(path), "Unavailable", "—", str(path), "—", ""]
            if root in seen:
                continue
            seen.add(root)
            enabled = available and bool(segments)
            if root == active_root:
                active_count = len(segments)
            row = self.projects.rowCount()
            self.projects.insertRow(row)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, str(root))
                if column == 4:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not enabled:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled & ~Qt.ItemFlag.ItemIsSelectable)
                    item.setForeground(QColor("#9ca3af"))
                self.projects.setItem(row, column, item)
            actions = QWidget(self.projects)
            action_layout = QHBoxLayout(actions)
            action_layout.setContentsMargins(4, 4, 4, 4)
            button = ActionButton("Open", "primary" if enabled else "secondary")
            button.setFixedSize(96, 34)
            button.setEnabled(enabled)
            button.setToolTip("Open HyperFrames segments" if enabled else
                              "No HyperFrames segments" if available else "Project unavailable")
            button.clicked.connect(lambda _checked=False, target=root: self.open_project(target))
            action_layout.addWidget(button, 0, Qt.AlignmentFlag.AlignCenter)
            self.projects.setCellWidget(row, 5, actions)
            self.projects.setRowHeight(row, 56)

        has_projects = self.projects.rowCount() > 0
        self.projects.setVisible(has_projects)
        self.projects_empty.setVisible(not has_projects)
        self.projects.setMaximumHeight(max(240, min(460, 44 + self.projects.rowCount() * 56)))
        if active_root and active_document:
            settings = active_document.get("settings", {})
            self.active_project_details.setText(
                f"{active_document.get('title', active_root.name)}\n{active_root}\n"
                f"{settings.get('width', '?')} × {settings.get('height', '?')} · "
                f"{settings.get('fps', '?')} fps · {active_count} HyperFrames segment{'s' if active_count != 1 else ''}"
            )
        else:
            self.active_project_details.setText("No project is open.")
        self.open_button.setEnabled(active_count > 0)

    def _activate_project_row(self, item):
        if item is not None and item.flags() & Qt.ItemFlag.ItemIsEnabled:
            first = self.projects.item(item.row(), 0)
            if first:
                self.open_project(first.data(Qt.ItemDataRole.UserRole))

    def open_project(self, path):
        if not path:
            return
        try:
            root, document = load_project(path)
            if self.context.root == root and self.context.document is not None:
                document = self.context.document
            # Recheck on activation in case files changed after populating the table.
            if not discover_segments(root, document):
                self.refresh_projects()
                return
            if self.context.root != root:
                self.context.open(root)
            self.refresh_segments()
            self.workspace_tabs.setCurrentIndex(1)
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Open Project", str(exc))

    def _selected_segments(self):
        return [self.segments.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
                for index in self.segments.selectionModel().selectedRows(0)]

    def _update_selection(self):
        selected = len(self._selected_segments())
        self.selection_label.setText(f"{selected} of {self.segments.rowCount()} selected")
        self.select_all_button.setEnabled(self.segments.rowCount() > 0)
        self.clear_selection_button.setEnabled(selected > 0)

    def refresh_segments(self, *_):
        root, document = self.context.root, self.context.document
        selected = set(self._selected_segments()) if root == self._segments_root else set()
        self._segments_root = root
        segments = discover_segments(root, document) if root and document else []
        self.segment_title.setText(document.get("title", root.name) if root and document else "No active project")
        settings = document.get("settings", {}) if document else {}
        self.segment_details.setText(
            f"{settings.get('width', '?')} × {settings.get('height', '?')} · "
            f"{settings.get('fps', '?')} fps · {len(segments)} segment{'s' if len(segments) != 1 else ''}"
            if document else ""
        )
        timeline = (document or {}).get("timeline", {})
        tracks = {track["track_id"]: track for track in timeline.get("tracks", [])}
        inserted = {clip.get("properties", {}).get("hyperframes_segment"): tracks.get(clip["track_id"], {})
                    for clip in timeline.get("clips", []) if clip.get("properties", {}).get("hyperframes_segment")}
        with QSignalBlocker(self.segments):
            self.segments.setRowCount(0)
            for row, segment in enumerate(segments):
                self.segments.insertRow(row)
                values = (segment.composition_id, f"{segment.start:.2f}s",
                          f"{segment.start + segment.duration:.2f}s", f"{segment.duration:.2f}s",
                          ("On timeline" if inserted[segment.composition_id].get("visible", True)
                           else "Disabled") if segment.composition_id in inserted else "Not inserted")
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    if column == 0:
                        item.setData(Qt.ItemDataRole.UserRole, segment)
                    if column == 4 and value == "On timeline":
                        item.setForeground(QColor("#15803d"))
                    self.segments.setItem(row, column, item)
                self.segments.setRowHeight(row, 46)
                if segment in selected:
                    self.segments.selectionModel().select(self.segments.model().index(row, 0),
                        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        self.segments.setVisible(bool(segments))
        self.segments_empty.setVisible(not segments)
        self.segments.setMaximumHeight(max(180, min(460, 44 + len(segments) * 46)))
        status = self.engine.feature.status()
        self.render_status.setText(status.message)
        self.preview_button.setEnabled(bool(segments) and self._preview_request is None)
        self._update_selection()

    def render_selected(self):
        selected = self._selected_segments()
        if not selected:
            QMessageBox.information(self, "HyperFrames", "Select one or more segments first.")
            return
        self.engine.render_segments(selected)
        self.workspace_tabs.setCurrentIndex(2)

    def _clear_preview_request(self, *_):
        self._preview_request = None
        self.preview_button.setText("Open in Chrome")
        self.preview_button.setEnabled(self.segments.rowCount() > 0)

    def open_preview(self):
        if self._preview_request or not self.context.root or not self.segments.rowCount():
            return
        status = self.engine.feature.status()
        if not status.installed:
            QMessageBox.warning(self, "HyperFrames Preview", "The official HyperFrames CLI or Node.js runtime is unavailable. Configure it before previewing.")
            return
        executable = find_chrome_executable()
        if not executable:
            QMessageBox.warning(self, "Open in Chrome", "Google Chrome could not be found. Install Chrome or add it to PATH.")
            return
        if not status.enabled:
            answer = QMessageBox.question(self, "HyperFrames Preview", "Enable HyperFrames and open the project in Chrome?")
            if answer != QMessageBox.StandardButton.Yes:
                return
            self.engine.enable_hyperframes.setChecked(True)
        # Preserve an already-authored index. Generate a workspace only when the root is absent.
        workspace = self.context.root / ".hyperfame" / "hyperframes"
        if not (workspace / "index.html").is_file():
            if not self.engine._sync_hyperframes_project():
                return
        self._preview_request = (self.context.root, executable)
        self.preview_button.setText("Opening Chrome…")
        self.preview_button.setEnabled(False)
        if not self.engine.start_embedded_preview() and self._preview_request:
            self.preview_error("The official HyperFrames preview could not be started.")

    def preview_ready(self, url):
        request = self._preview_request
        if not request:
            return
        self._clear_preview_request()
        root, executable = request
        if root != self.context.root or root != self.engine.current_project_root:
            return
        try:
            if not launch_local_chrome(url, executable):
                raise RuntimeError("Google Chrome could not be launched.")
        except (ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Open in Chrome", str(exc))

    def preview_error(self, message):
        if self._preview_request:
            self._clear_preview_request()
            QMessageBox.warning(self, "HyperFrames Preview", message)

    def showEvent(self, event):
        self.refresh_projects()
        self.refresh_segments()
        super().showEvent(event)
