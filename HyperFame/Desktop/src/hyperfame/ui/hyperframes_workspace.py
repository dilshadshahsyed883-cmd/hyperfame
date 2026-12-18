"""Dedicated HyperFrames navigation, project selection and render queue."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QTabWidget, QVBoxLayout, QWidget, QAbstractItemView,
)

from hyperfame.core.project import load_project
from hyperfame.integrations.hyperframes.segments import discover_segments
from hyperfame.ui.render_jobs import RenderJobsPanel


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
        self.projects = QListWidget()
        projects_layout.addWidget(QLabel("Studio projects"))
        projects_layout.addWidget(self.projects)
        refresh = QPushButton("Refresh Projects")
        refresh.clicked.connect(self.refresh_projects)
        projects_layout.addWidget(refresh)
        self.projects.itemActivated.connect(self.open_project)
        self.open_button = QPushButton("Open Selected Project")
        self.open_button.clicked.connect(lambda: self.open_project(self.projects.currentItem()))
        self.projects.currentItemChanged.connect(lambda item, _old: self.open_button.setEnabled(
            bool(item and item.flags() & Qt.ItemFlag.ItemIsEnabled)))
        projects_layout.addWidget(self.open_button)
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
        engine.previewAvailabilityChanged.connect(self.refresh_segments)
        self.refresh_projects()
        self.refresh_segments()

    def refresh_projects(self, *_):
        self.projects.clear()
        paths = list(dict.fromkeys(([str(self.context.root)] if self.context.root else []) + self.context.recent_projects()))
        for path in paths:
            try:
                root, document = load_project(path)
                segments = discover_segments(root, document)
                label = f'{document["title"]}  ·  {len(segments)} segments'
            except (OSError, ValueError, KeyError):
                root, segments, label = Path(path), [], f"{Path(path).name}  ·  Unavailable"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, str(root))
            item.setToolTip(str(root))
            if not segments:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled & ~Qt.ItemFlag.ItemIsSelectable)
            self.projects.addItem(item)
        self.open_button.setEnabled(False)

    def open_project(self, item):
        if item is None or not item.flags() & Qt.ItemFlag.ItemIsEnabled:
            return
        try:
            path = item.data(Qt.ItemDataRole.UserRole)
            if self.context.root != Path(path):
                self.context.open(path)
            self.refresh_segments()
            self.workspace_tabs.setCurrentIndex(1)
        except (OSError, ValueError) as exc:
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
