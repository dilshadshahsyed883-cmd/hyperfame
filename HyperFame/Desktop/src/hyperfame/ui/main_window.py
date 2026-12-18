"""Single-window HyperFame shell with one shared Studio workspace."""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QPushButton, QScrollArea, QSizeGrip,
    QStackedWidget, QVBoxLayout, QWidget, QInputDialog
)

from hyperfame.core.project_context import ProjectContext
from hyperfame.core.settings import SettingsStore
from hyperfame.core.project import ProjectError
from hyperfame.core.storage import new_project_directory, storage_root
from hyperfame.ui.pages import build_logs_page, build_projects_page, build_settings_page
from hyperfame.ui.preprocess_workspace import PreProcessWorkspace
from hyperfame.ui.studio_workspace import StudioWorkspace
from hyperfame.ui.hyperframes_workspace import HyperFramesPage
from hyperfame.ui.theme import APP_STYLESHEET


class MainWindow(QMainWindow):
    """One native window; all creative tools live inside the Studio destination."""

    NAVIGATION = [
        ("Projects", "▦", "WORKSPACE"),
        ("Pre-Process", "⇥", "WORKSPACE"),
        ("Studio", "✧", "WORKSPACE"),
        ("HyperFrame", "▧", "WORKSPACE"),
        ("Settings", "⚙", "SYSTEM"),
        ("Logs", "≡", "SYSTEM"),
    ]

    def __init__(self, settings=None) -> None:
        super().__init__()
        self.settings = settings if settings is not None else SettingsStore()
        self.storage_root = storage_root()
        self.project_context = ProjectContext(self.settings, self)
        self._pages: dict[str, QWidget] = {}
        self._nav_buttons: dict[str, QPushButton] = {}
        self._studio_workspace: StudioWorkspace | None = None

        self.setWindowTitle("HyperFame Studio")
        self.setMinimumSize(1120, 740)
        self.resize(1600, 980)
        self.setStyleSheet(APP_STYLESHEET)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._topbar())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._sidebar())
        self.stack = QStackedWidget()
        self.stack.setObjectName("PageStack")
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)
        root.addWidget(self._statusbar())

        self.project_context.projectChanged.connect(self._refresh_project_selector)
        self.project_context.projectUpdated.connect(self._refresh_project_selector)
        last_project = str(self.settings.get("projects.last_project", "") or "").strip()
        if last_project and Path(last_project).exists():
            try:
                self.project_context.open(last_project)
            except (OSError, ValueError):
                pass
        self._refresh_project_selector()
        self.navigate("Studio")

    def _topbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("Topbar")
        bar.setFixedHeight(66)
        row = QHBoxLayout(bar)
        row.setContentsMargins(20, 0, 14, 0)
        row.setSpacing(12)

        mark = QLabel("H")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(34, 34)
        mark.setStyleSheet(
            "background: #2f6fda; color: white; border-radius: 10px; "
            "font-size: 17pt; font-weight: 800;"
        )
        brand = QVBoxLayout()
        brand.setSpacing(0)
        name = QLabel("HyperFame")
        name.setStyleSheet("font-size: 12pt; font-weight: 750; color: #202123;")
        edition = QLabel("STUDIO  /  DESKTOP")
        edition.setStyleSheet("font-size: 7pt; letter-spacing: 1px; color: #6b7280;")
        brand.addWidget(name)
        brand.addWidget(edition)
        row.addWidget(mark)
        row.addLayout(brand)

        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.VLine)
        separator.setStyleSheet("color: #e5e7eb;")
        row.addWidget(separator)
        project_label = QLabel("ACTIVE PROJECT")
        project_label.setStyleSheet("font-size: 8pt; color: #6b7280; font-weight: 700;")
        row.addWidget(project_label)

        self.project_selector = QComboBox()
        self.project_selector.setMinimumWidth(230)
        self.project_selector.currentIndexChanged.connect(self._select_recent_project)
        row.addWidget(self.project_selector)

        new_project = QPushButton("+ New")
        new_project.setObjectName("PrimaryButton")
        new_project.clicked.connect(self.create_project)
        open_project = QPushButton("Open Project")
        open_project.setObjectName("GhostButton")
        open_project.clicked.connect(self.open_project)
        row.addWidget(new_project)
        row.addWidget(open_project)
        row.addStretch(1)

        settings = QPushButton("⚙")
        settings.setToolTip("Settings")
        settings.setObjectName("GhostButton")
        settings.setFixedWidth(38)
        settings.clicked.connect(lambda: self.navigate("Settings"))
        row.addWidget(settings)

        for glyph, action, tooltip in [
            ("—", self.showMinimized, "Minimize"),
            ("□", self._toggle_maximize, "Maximize / restore"),
            ("×", self.close, "Close"),
        ]:
            control = QPushButton(glyph)
            control.setObjectName("GhostButton")
            control.setFixedSize(34, 32)
            control.setToolTip(tooltip)
            if glyph == "×":
                control.setStyleSheet("QPushButton:hover { background: #fee2e2; color: #b91c1c; }")
            control.clicked.connect(action)
            row.addWidget(control)
        return bar

    def _sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(222)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(12, 18, 12, 14)
        layout.setSpacing(5)

        section = None
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for key, glyph, group in self.NAVIGATION:
            if group != section:
                section = group
                heading = QLabel(group)
                heading.setStyleSheet(
                    "font-size: 7pt; font-weight: 750; letter-spacing: 1.2px; "
                    "color: #6b7280; padding: 13px 10px 4px;"
                )
                layout.addWidget(heading)
            button = QPushButton(f"  {glyph}     {key}")
            button.setObjectName("NavButton")
            button.setCheckable(True)
            button.setMinimumHeight(39)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda checked=False, target=key: self.navigate(target))
            self.nav_group.addButton(button)
            self._nav_buttons[key] = button
            layout.addWidget(button)

        layout.addStretch(1)
        bottom = QFrame()
        bottom.setObjectName("PanelSubtle")
        bottom_layout = QVBoxLayout(bottom)
        bottom_layout.setContentsMargins(11, 10, 11, 10)
        bottom_layout.setSpacing(4)
        bottom_layout.addWidget(QLabel("WORKSPACE STATUS"))
        self.workspace_state = QLabel("●  Studio ready")
        self.workspace_state.setStyleSheet("font-size: 9pt; color: #15803d; font-weight: 650;")
        bottom_layout.addWidget(self.workspace_state)
        self.workspace_detail = QLabel("One shared project · one preview")
        self.workspace_detail.setStyleSheet("font-size: 8pt; color: #6b7280;")
        self.workspace_detail.setWordWrap(True)
        bottom_layout.addWidget(self.workspace_detail)
        layout.addWidget(bottom)
        return sidebar

    def _statusbar(self) -> QWidget:
        footer = QFrame()
        footer.setObjectName("StatusBar")
        footer.setFixedHeight(27)
        row = QHBoxLayout(footer)
        row.setContentsMargins(16, 0, 12, 0)
        dot = QLabel("●")
        dot.setStyleSheet("color: #16a34a; font-size: 8pt;")
        row.addWidget(dot)
        self.status_label = QLabel("Ready · no background services auto-started")
        self.status_label.setStyleSheet("font-size: 8pt; color: #6b7280;")
        row.addWidget(self.status_label)
        row.addStretch(1)
        version = QLabel("HYPERFAME  ·  DESKTOP")
        version.setStyleSheet("font-size: 7pt; letter-spacing: 1px; color: #9ca3af;")
        row.addWidget(version)
        row.addWidget(QSizeGrip(footer))
        return footer

    def _refresh_project_selector(self, *_args) -> None:
        blocker = QSignalBlocker(self.project_selector)
        self.project_selector.clear()
        self.project_selector.addItem("No project selected", "")
        selected = str(self.project_context.root) if self.project_context.root else ""
        for value in self.project_context.recent_projects():
            try:
                from hyperfame.core.project import load_project
                root, document = load_project(value)
                self.project_selector.addItem(str(document.get("title") or root.name), str(root))
            except (OSError, ValueError):
                continue
        index = self.project_selector.findData(selected)
        self.project_selector.setCurrentIndex(index if index >= 0 else 0)
        del blocker
        if selected:
            title = self.project_context.document.get("title", Path(selected).name)
            self.workspace_detail.setText(str(title))
            self.status_label.setText(f"Active project · {title}")
        else:
            self.workspace_detail.setText("One shared project · one preview")
            self.status_label.setText("Ready · no active project")

    def _select_recent_project(self, index: int) -> None:
        if index < 0:
            return
        value = self.project_selector.itemData(index)
        if not value:
            return
        if self.project_context.root and str(self.project_context.root) == str(value):
            return
        try:
            self.project_context.open(value)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Open Project", str(exc))
            self._refresh_project_selector()

    def open_project(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Open HyperFame Project", str(self.storage_root))
        if not folder:
            return
        try:
            self.project_context.open(folder)
            self.navigate("Studio")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Open Project", str(exc))

    def create_project(self) -> None:
        title, ok = QInputDialog.getText(self, "New HyperFame Project", "Project name:")
        if not ok or not title.strip():
            return
        folder = new_project_directory(title.strip())
        try:
            self.project_context.create(folder, title.strip())
            self.navigate("Studio")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Create Project", str(exc))

    def _ensure_studio(self) -> StudioWorkspace:
        if self._studio_workspace is None:
            self._studio_workspace = StudioWorkspace(self.settings, self.project_context, self)
        return self._studio_workspace

    def navigate(self, page_name: str) -> None:
        if page_name not in {"Projects", "Pre-Process", "Studio", "HyperFrame", "Settings", "Logs"}:
            page_name = "Projects"
        if page_name in self._pages and page_name != "Projects":
            self.stack.setCurrentWidget(self._pages[page_name])
            for name, button in self._nav_buttons.items():
                button.setChecked(name == page_name)
            self.setWindowTitle(f"{page_name}  ·  HyperFame Studio")
            return

        if page_name == "Studio":
            page = self._ensure_studio()
        elif page_name == "HyperFrame":
            page = HyperFramesPage(self.project_context, self._ensure_studio().hyperframes, self)
        elif page_name == "Pre-Process":
            page = PreProcessWorkspace(self.settings, self.project_context, self)
        elif page_name == "Projects":
            page = build_projects_page(self.navigate, self.project_context)
        elif page_name == "Settings":
            studio = self._ensure_studio()
            page = build_settings_page(
                automation_panel=studio.automation_control_widget,
                ai_settings_panel=studio.ai_video_studio_settings_widget,
                hyperframes_settings_panel=studio.hyperframes.settings_panel,
            )
        else:
            page = build_logs_page()

        old = self._pages.get(page_name)
        if old is not None:
            self.stack.removeWidget(old)
            old.deleteLater()
        if page_name in {"Projects", "Settings", "Logs"}:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            scroll.setWidget(page)
            page = scroll
        self._pages[page_name] = page
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        for name, button in self._nav_buttons.items():
            button.setChecked(name == page_name)
        self.setWindowTitle(f"{page_name}  ·  HyperFame Studio")
    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def closeEvent(self, event) -> None:
        preprocess = self._pages.get("Pre-Process")
        if preprocess is not None and preprocess.has_active_jobs():
            QMessageBox.information(self, "Pre-Process jobs", "Wait for or cancel active Pre-Process jobs before closing HyperFame.")
            event.ignore()
            return
        if self._studio_workspace is not None:
            if not self._studio_workspace.close():
                event.ignore()
                return
        event.accept()

