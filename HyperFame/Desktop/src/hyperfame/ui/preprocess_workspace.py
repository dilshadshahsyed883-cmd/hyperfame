"""Horizontal launcher shell for preprocessing tools; individual apps are added incrementally."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget,
)


class PreProcessWorkspace(QWidget):
    """Pre-Process hub with horizontal app tabs and lightweight placeholders."""

    APPS = [
        ("Image Downloader", "Image Downloader"),
        ("Edge TTS", "Edge TTS"),
        ("Supporting Clips", "Supporting Clips Extractor"),
        ("B-Roll Extractor", "B-Roll Clips Extractor"),
        ("YouTube Downloader", "YouTube Downloader"),
        ("Media Inventory", "Media Inventory Report"),
    ]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 14)
        root.setSpacing(12)

        self.tabs_bar = QFrame()
        self.tabs_bar.setObjectName("PanelSubtle")
        tabs_layout = QHBoxLayout(self.tabs_bar)
        tabs_layout.setContentsMargins(8, 7, 8, 7)
        tabs_layout.setSpacing(6)

        self.tab_group = QButtonGroup(self)
        self.tab_group.setExclusive(True)
        self.pages = QStackedWidget()
        self.pages.setObjectName("PreProcessPages")
        self.tab_buttons: dict[str, QPushButton] = {}

        for index, (label, title) in enumerate(self.APPS):
            button = QPushButton(label)
            button.setObjectName("NavButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(34)
            button.clicked.connect(lambda checked=False, i=index: self.pages.setCurrentIndex(i))
            self.tab_group.addButton(button, index)
            self.tab_buttons[label] = button
            tabs_layout.addWidget(button)
            page = self._placeholder_page(title)
            self.pages.addWidget(page)

        tabs_layout.addStretch(1)
        root.addWidget(self.tabs_bar)
        root.addWidget(self.pages, 1)
        self.tab_group.button(0).setChecked(True)
        self.pages.setCurrentIndex(0)

    def _placeholder_page(self, title: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        heading = QLabel(title)
        heading.setStyleSheet("font-size: 17pt; font-weight: 750; color: #202123;")
        description = QLabel("Workspace reserved. This app will be implemented here in a later step.")
        description.setStyleSheet("font-size: 9pt; color: #6b7280;")
        description.setWordWrap(True)

        panel = QFrame()
        panel.setObjectName("PanelSubtle")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 18, 18, 18)
        panel_layout.setSpacing(8)
        panel_layout.addWidget(heading)
        panel_layout.addWidget(description)
        panel_layout.addStretch(1)
        layout.addWidget(panel, 1)
        return page
