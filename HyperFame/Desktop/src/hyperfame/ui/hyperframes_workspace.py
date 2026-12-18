"""Dedicated HyperFrames navigation, project selection and render queue."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QTabWidget, QVBoxLayout, QWidget, QAbstractItemView, QHeaderView, QTableWidgetItem,
)

from hyperfame.core.project import load_project
from hyperfame.integrations.hyperframes.segments import discover_segments
from hyperfame.ui.render_jobs import RenderJobsPanel
from hyperfame.ui.components import ActionButton, Panel, SectionHeading, muted, page_header
from hyperfame.ui.pages import _table


class HyperFramesPage(QWidget):
    def __init__(self, context, engine, parent=None):
        super().__init__(parent)
        self.context, self.engine = context, engine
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
        self.segment_title = QLabel("Select a HyperFrames project")
        segment_layout.addWidget(self.segment_title)
        self.segments = QListWidget()
        self.segments.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        segment_layout.addWidget(self.segments, 1)
        controls = QHBoxLayout()
        select_all = QPushButton("Select All")
        select_all.clicked.connect(self.segments.selectAll)
        controls.addWidget(select_all)
        refresh_segments = QPushButton("Refresh Segments")
        refresh_segments.clicked.connect(self.refresh_segments)
        controls.addWidget(refresh_segments)
        controls.addStretch()
        self.preview_button = QPushButton("Open HyperFrames Studio")
        self.preview_button.clicked.connect(self.open_preview)
        controls.addWidget(self.preview_button)
        segment_layout.addLayout(controls)
        segment_layout.addWidget(engine)
        engine.show()
        engine.render_button.clicked.connect(self.render_selected)
        engine.previewReady.connect(self.preview_ready)
        engine.previewError.connect(lambda message: QMessageBox.warning(self, "HyperFrames Preview", message) if self.isVisible() else None)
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
        context.projectChanged.connect(self.refresh_projects)
        context.projectChanged.connect(self.refresh_segments)
        context.projectUpdated.connect(self.refresh_segments)
        context.projectUpdated.connect(self.refresh_projects)
        engine.previewAvailabilityChanged.connect(self.refresh_segments)
        self.workspace_tabs.currentChanged.connect(self._refresh_project_tab)
        self.refresh_projects()
        self.refresh_segments()

    def _refresh_project_tab(self, index):
        if index == 0:
            self.refresh_projects()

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

    def refresh_segments(self, *_):
        selected = {item.data(Qt.ItemDataRole.UserRole) for item in self.segments.selectedItems()}
        self.segments.clear()
        root, document = self.context.root, self.context.document
        segments = discover_segments(root, document) if root and document else []
        self.segment_title.setText(document["title"] if segments else "No HyperFrames segments in the active project")
        for segment in segments:
            item = QListWidgetItem(f"{segment.composition_id}  ·  {segment.start:.2f}s – {segment.start + segment.duration:.2f}s")
            item.setData(Qt.ItemDataRole.UserRole, segment)
            self.segments.addItem(item)
            item.setSelected(segment in selected)
        self.preview_button.setEnabled(self.engine.can_preview())

    def render_selected(self):
        selected = [item.data(Qt.ItemDataRole.UserRole) for item in self.segments.selectedItems()]
        if not selected:
            QMessageBox.information(self, "HyperFrames", "Select one or more segments first.")
            return
        self.engine.render_segments(selected)
        self.workspace_tabs.setCurrentIndex(2)

    def open_preview(self):
        if not self.engine.start_embedded_preview():
            QMessageBox.warning(self, "HyperFrames", "Enable and sync HyperFrames in Settings first.")

    def preview_ready(self, url):
        if self.isVisible():
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl(url))

    def showEvent(self, event):
        self.refresh_projects()
        self.refresh_segments()
        super().showEvent(event)
