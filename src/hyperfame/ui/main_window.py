"""Premium navigation shell for HyperFame Studio.

Optional engine workspaces are hosted as isolated pages; the other shell pages
remain independent of background render and automation processes.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QSizeGrip, QStackedWidget, QTabWidget,
    QVBoxLayout, QWidget
)

from hyperfame.ui.pages import build_page
from hyperfame.ui.theme import APP_STYLESHEET
from hyperfame.modules.ai_video_studio.host import AIStudioHost
from hyperfame.core.settings import SettingsStore


class MainWindow(QMainWindow):
    NAVIGATION = [
        ("Home", "⌂", "OVERVIEW"),
        ("Projects", "▦", "OVERVIEW"),
        ("AI Video Studio", "✧", "CREATE"),
        ("C Builder", "◫", "CREATE"),
        ("HyperFrames", "◇", "CREATE"),
        ("PowerShell MCP", "⌘", "AUTOMATION"),
        ("Media Library", "▧", "PRODUCTION"),
        ("Narration & Script", "≋", "PRODUCTION"),
        ("Timeline Editor", "▤", "PRODUCTION"),
        ("Render & Export", "⇧", "PRODUCTION"),
        ("Settings", "⚙", "SYSTEM"),
        ("Logs", "≡", "SYSTEM"),
    ]

    def __init__(self, settings=None) -> None:
        super().__init__()
        self.settings = settings if settings is not None else SettingsStore()
        self.setWindowTitle("HyperFame Studio")
        self.setMinimumSize(1120, 740)
        self.resize(1600, 980)
        self.setStyleSheet(APP_STYLESHEET)
        self._nav_buttons: dict[str, QPushButton] = {}
        self._pages: dict[str, QWidget] = {}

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
        self.navigate("Home")

    def _topbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("Topbar")
        bar.setFixedHeight(66)
        row = QHBoxLayout(bar)
        row.setContentsMargins(20, 0, 14, 0)
        row.setSpacing(13)

        mark = QLabel("H")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(34, 34)
        mark.setStyleSheet(
            "background: #7657ed; color: white; border-radius: 10px; "
            "font-size: 17pt; font-weight: 800;"
        )
        brand = QVBoxLayout()
        brand.setSpacing(0)
        name = QLabel("HyperFame")
        name.setStyleSheet("font-size: 12pt; font-weight: 750; color: #f4f3ff;")
        edition = QLabel("STUDIO  /  DESKTOP")
        edition.setStyleSheet("font-size: 7pt; letter-spacing: 1px; color: #858da5;")
        brand.addWidget(name)
        brand.addWidget(edition)
        row.addWidget(mark)
        row.addLayout(brand)
        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.VLine)
        separator.setStyleSheet("color: #2a3043;")
        row.addWidget(separator)

        project_label = QLabel("PROJECT")
        project_label.setStyleSheet("font-size: 8pt; color: #7f89a2; font-weight: 700;")
        row.addWidget(project_label)
        self.project_selector = QComboBox()
        self.project_selector.setMinimumWidth(205)
        self.project_selector.addItems([
            "The Last Render", "Wild Earth Stories", "Beyond the Signal", "No project selected",
        ])
        row.addWidget(self.project_selector)
        row.addStretch(1)

        api_keys = QPushButton("Key  API Keys")
        api_keys.setObjectName("GhostButton")
        api_keys.clicked.connect(self._show_api_keys)
        extensions = QPushButton("◇  Extensions")
        extensions.setObjectName("GhostButton")
        extensions.clicked.connect(self._show_extensions)
        settings = QPushButton("⚙")
        settings.setToolTip("Settings")
        settings.setObjectName("GhostButton")
        settings.setFixedWidth(38)
        settings.clicked.connect(lambda: self.navigate("Settings"))
        row.addWidget(api_keys)
        row.addWidget(extensions)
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
                control.setStyleSheet("QPushButton:hover { background: #522b3b; color: #ffb7c4; }")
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
                    "color: #69738c; padding: 13px 10px 4px;"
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
        state = QLabel("●  UI shell ready")
        state.setStyleSheet("font-size: 9pt; color: #65d8a6; font-weight: 650;")
        bottom_layout.addWidget(state)
        detail = QLabel("AI Video Studio + PowerShell MCP available")
        detail.setStyleSheet("font-size: 8pt; color: #858da5;")
        bottom_layout.addWidget(detail)
        layout.addWidget(bottom)
        return sidebar

    def _statusbar(self) -> QWidget:
        footer = QFrame()
        footer.setStyleSheet("background: #0e111a; border-top: 1px solid #22283a;")
        footer.setFixedHeight(27)
        row = QHBoxLayout(footer)
        row.setContentsMargins(16, 0, 12, 0)
        row.addWidget(QLabel("●"))
        row.itemAt(0).widget().setStyleSheet("color: #58d6a0; font-size: 8pt;")
        status = QLabel("Ready  ·  UI preview mode  ·  No background processes running")
        status.setStyleSheet("font-size: 8pt; color: #858da5;")
        row.addWidget(status)
        row.addStretch(1)
        version = QLabel("HYPERFAME  0.2  ·  DESKTOP")
        version.setStyleSheet("font-size: 7pt; letter-spacing: 1px; color: #606a82;")
        row.addWidget(version)
        row.addWidget(QSizeGrip(footer))
        return footer

    def navigate(self, page_name: str) -> None:
        if page_name in {"AI Video Studio", "PowerShell MCP"}:
            # Preserve the original production workspace and manual MCP controls
            # inside the redesigned shell instead of substituting sample-only pages.
            host = getattr(self, "_ai_studio_host", None)
            if host is None:
                host = AIStudioHost()
                self._ai_studio_host = host
                self._pages["AI Video Studio"] = host
                self._pages["PowerShell MCP"] = host
                self.stack.addWidget(host)
            # Both navigation destinations share one embedded workspace; select the
            # appropriate original inner page on every navigation event.
            host.navigate(0 if page_name == "AI Video Studio" else 5)
        elif page_name == "C Builder":
            # Load the full native C Builder workspace only when selected.
            host = self._pages.get(page_name)
            if host is None:
                from hyperfame.modules.c_builder.host import CBuilderHost
                host = CBuilderHost(self.settings)
                self._pages[page_name] = host
                self.stack.addWidget(host)
        elif page_name not in self._pages:
            if page_name == "HyperFrames":
                # The official engine is optional and starts only from its own page.
                from hyperfame.ui.hyperframes_host import HyperFramesWorkspace
                page = HyperFramesWorkspace(self.settings)
            elif page_name == "Render & Export":
                # Keep the existing export UI and expose the original GPU worker
                # as a dedicated tab within the same production destination.
                tabs = QTabWidget()
                tabs.addTab(build_page(page_name, self.navigate), "Export Settings")
                from hyperfame.ui.gpu_worker_host import GPUWorkerWorkspace
                self._gpu_worker_host = GPUWorkerWorkspace(self.settings)
                tabs.addTab(self._gpu_worker_host, "Scene Builder GPU Worker")
                page = tabs
            else:
                page = build_page(page_name, self.navigate)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            scroll.setWidget(page)
            self._pages[page_name] = scroll
            self.stack.addWidget(scroll)
        self.stack.setCurrentWidget(self._pages[page_name])
        for name, button in self._nav_buttons.items():
            button.setChecked(name == page_name)
        self.setWindowTitle(f"{page_name}  ·  HyperFame Studio")

    def _show_api_keys(self) -> None:
        QMessageBox.information(
            self,
            "API Keys",
            "Credential management will be connected in a later integration phase. "
            "This UI shell does not request, store or expose API keys.",
        )

    def _show_extensions(self) -> None:
        QMessageBox.information(
            self,
            "Extensions",
            "The extension manager is a UI placeholder. Optional engines and plugins "
            "will be registered in a later phase.",
        )

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
