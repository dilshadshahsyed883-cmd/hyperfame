"""Dedicated HyperFrames navigation, project selection and render queue."""
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, quote, urlsplit, urlunsplit

from PySide6.QtCore import Qt, QSignalBlocker, QItemSelectionModel
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMessageBox, QComboBox, QFileDialog,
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
        self._preview_buttons = {}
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
        refresh_segments = ActionButton("Refresh Segments", "ghost")
        refresh_segments.clicked.connect(self.refresh_segments)
        self.authoring_mode = QComboBox()
        self.authoring_mode.setObjectName("HyperFramesAuthoringMode")
        self.authoring_mode.addItem("MCP", "mcp")
        self.authoring_mode.addItem("CLI / JSON", "cli")
        self.authoring_mode.setToolTip("Choose how compositions are authored. Both modes share the same HyperFrames renderer.")
        mode = engine.settings.get("hyperframes.authoring_mode", "mcp")
        self.authoring_mode.setCurrentIndex(1 if mode == "cli" else 0)
        self.import_json_button = ActionButton("Import JSON", "ghost")
        self.import_json_button.setToolTip("Import one or more trusted HyperFrames JSON files without MCP.")
        self.import_json_button.clicked.connect(self.import_json)
        self.authoring_mode.currentIndexChanged.connect(self._authoring_mode_changed)
        segment_layout.addWidget(page_header("Segments", "", [self.authoring_mode, self.import_json_button, refresh_segments]))
        self._refresh_authoring_controls()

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
        self.segments = _table(["SEGMENT", "START", "END", "DURATION", "STATUS", "ACTIONS"], [], 116)
        self.segments.setShowGrid(False)
        self.segments.setWordWrap(False)
        self.segments.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.segments.horizontalHeader()
        header.setStretchLastSection(False)
        # Keep logical indexes stable for selection/status, but place preview next to the name.
        header.moveSection(header.visualIndex(5), 1)
        header.setSectionsMovable(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 260), (1, 105), (2, 105), (3, 110), (5, 176)):
            self.segments.setColumnWidth(column, width)
        for column in (0, 4):
            self.segments.horizontalHeaderItem(column).setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.segments.itemSelectionChanged.connect(self._update_selection)
        panel.layout_box.addWidget(self.segments)
        self.segments_empty = muted("No HyperFrames segments in the active project.")
        panel.layout_box.addWidget(self.segments_empty)
        # Render action belongs to the same panel; engine diagnostics remain in its tooltip.
        engine.render_button.setObjectName("PrimaryButton")
        engine.render_button.setStyleSheet("QPushButton:disabled { color: #9ca3af; background: #f9fafb; border: 1px solid #e5e7eb; }")
        panel.layout_box.addWidget(engine)
        engine.show()
        segment_layout.addWidget(panel)
        segment_layout.addStretch(1)
        engine.render_button.clicked.connect(self.render_selected)
        engine.previewReady.connect(self.preview_ready)
        engine.previewError.connect(self.preview_error)
        self.workspace_tabs.addTab(segments, "2. Segments")

        queue = QWidget()
        queue_layout = QVBoxLayout(queue)
        queue_layout.addWidget(engine.render_settings_button, 0, Qt.AlignmentFlag.AlignRight)
        engine.render_settings_button.show()
        self.queue = RenderJobsPanel(engine.render_jobs, queue)
        self.queue.cancelRequested.connect(engine.cancel_segment_job)
        self.queue.retryRequested.connect(engine.retry_segment_job)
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

    def _refresh_authoring_controls(self):
        cli = self.authoring_mode.currentData() == "cli"
        self.import_json_button.setVisible(cli)
        self.import_json_button.setEnabled(cli and bool(self.context.root and self.context.document))

    def _authoring_mode_changed(self, *_):
        self.engine.settings.set("hyperframes.authoring_mode", self.authoring_mode.currentData())
        self._refresh_authoring_controls()

    def import_json(self):
        if self.authoring_mode.currentData() != "cli" or not self.context.root or not self.context.document:
            return
        from PySide6.QtCore import QProcess
        if self.engine.process.state() != QProcess.ProcessState.NotRunning or self.engine._pending_segments or self.engine._segment_target:
            QMessageBox.information(self, "HyperFrames", "Wait for the current render before importing a composition.")
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Import HyperFrames JSON", "", "JSON (*.json)")
        if not paths:
            return
        from hyperfame.integrations.hyperframes.json_cli import import_batch, read_batch
        requests, failures = read_batch(paths)
        if requests and QMessageBox.question(
            self, "Import trusted compositions",
            f"Import {len(requests)} composition(s) from {len(paths)} file(s)? Only import HTML/CSS/JavaScript from trusted sources.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        if requests:
            self.engine.stop_embedded_preview()
        result = import_batch(self.context.root, self.context.document, requests,
                              settings=self.engine.settings, failures=failures)
        if result["imported"]:
            self.engine.ensure_engine_enabled()
            self.engine._refresh_hyperframes_status()
            self.refresh_projects()
            self.refresh_segments()
        summary = (f"{len(result['imported'])} imported · "
                   f"{len(result['skipped'])} duplicates skipped · "
                   f"{len(result['failed'])} failed")
        details = [f"{entry['source']}: {entry.get('compositionId', '')} — {entry['error']}"
                   for entry in result["skipped"] + result["failed"]]
        dialog = QMessageBox(self)
        dialog.setWindowTitle("HyperFrames JSON Import")
        dialog.setText(summary)
        dialog.setIcon(QMessageBox.Icon.Warning if details else QMessageBox.Icon.Information)
        if details:
            dialog.setDetailedText("\n".join(details))
        self.engine.hf_output.appendPlainText(f"[JSON import: {summary}]")
        for line in details:
            self.engine.hf_output.appendPlainText(line)
        dialog.exec()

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
        self._refresh_authoring_controls()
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
            self._preview_buttons.clear()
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
                    if column in (1, 2, 3):
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if column == 4 and value == "On timeline":
                        item.setForeground(QColor("#15803d"))
                    self.segments.setItem(row, column, item)
                actions = QWidget(self.segments)
                action_layout = QHBoxLayout(actions)
                action_layout.setContentsMargins(6, 6, 6, 6)
                button = ActionButton("Open in Chrome", "ghost")
                button.setStyleSheet("QPushButton { padding: 0px 10px; min-height: 32px; max-height: 32px; }")
                button.setFixedSize(160, 34)
                button.setToolTip(f"Preview {segment.composition_id} in Chrome")
                button.clicked.connect(lambda _checked=False, target=segment: self.open_preview(target))
                action_layout.addWidget(button, 0, Qt.AlignmentFlag.AlignCenter)
                self.segments.setCellWidget(row, 5, actions)
                self._preview_buttons[segment.composition_id] = button
                self.segments.setRowHeight(row, 54)
                if segment in selected:
                    self.segments.selectionModel().select(self.segments.model().index(row, 0),
                        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        self.segments.setVisible(bool(segments))
        self.segments_empty.setVisible(not segments)
        self.segments.setFixedHeight(max(116, min(460, 62 + len(segments) * 54)))
        status = self.engine.ensure_engine_enabled() if segments else self.engine.feature.status()
        self.engine.render_button.setToolTip(status.message)
        self._update_preview_buttons()
        self._update_selection()

    def render_selected(self):
        selected = self._selected_segments()
        if not selected:
            QMessageBox.information(self, "HyperFrames", "Select one or more segments first.")
            return
        self.engine.render_segments(selected)
        self.workspace_tabs.setCurrentIndex(2)

    def _update_preview_buttons(self):
        pending = self._preview_request[2] if self._preview_request else None
        for name, button in self._preview_buttons.items():
            button.setText("Opening Chrome…" if name == pending else "Open in Chrome")
            button.setEnabled(pending is None)

    def _clear_preview_request(self, *_):
        self._preview_request = None
        self._update_preview_buttons()

    def open_preview(self, segment):
        root, document = self.context.root, self.context.document
        if self._preview_request or not root or not document:
            return
        if segment not in discover_segments(root, document):
            self.refresh_segments()
            QMessageBox.warning(self, "HyperFrames Preview", "The segment changed. Select its updated row.")
            return
        status = self.engine.ensure_engine_enabled()
        if not status.installed:
            QMessageBox.warning(self, "HyperFrames Preview", "The official HyperFrames CLI or Node.js runtime is unavailable. Configure it before previewing.")
            return
        executable = find_chrome_executable()
        if not executable:
            QMessageBox.warning(self, "Open in Chrome", "Google Chrome could not be found. Install Chrome or add it to PATH.")
            return
        if not self.engine.ensure_preview_workspace():
            return
        self._preview_request = (root, executable, segment.composition_id)
        self._update_preview_buttons()
        if not self.engine.start_embedded_preview() and self._preview_request:
            self.preview_error("The official HyperFrames preview could not be started.")

    @staticmethod
    def _segment_preview_url(url, composition_id):
        """Use the pinned official Studio's hash-route composition parameter."""
        parts = urlsplit(url)
        route, _, query = parts.fragment.partition("?")
        if not route.startswith("project/"):
            route = "project/" + quote("hyperframes", safe="")
        params = dict(parse_qsl(query, keep_blank_values=True))
        params.update(v="1", comp=f"compositions/{composition_id}.html", t="0")
        return urlunsplit(parts._replace(fragment=route + "?" + urlencode(params)))

    def preview_ready(self, url):
        request = self._preview_request
        if not request:
            return
        self._clear_preview_request()
        root, executable, composition_id = request
        if root != self.context.root or root != self.engine.current_project_root:
            return
        try:
            if not launch_local_chrome(self._segment_preview_url(url, composition_id), executable):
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
