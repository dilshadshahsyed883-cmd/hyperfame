"""Horizontal launcher shell for preprocessing tools; individual apps are added incrementally."""

from __future__ import annotations

from PySide6.QtCore import Qt
from pathlib import Path
import sys

from hyperfame.ui.edge_tts_workspace import EdgeTTSWorkspace
from hyperfame.ui.media_inventory_workspace import MediaInventoryWorkspace

from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget,
)


class PreProcessWorkspace(QWidget):
    """Pre-Process hub with horizontal app tabs and lightweight placeholders."""

    APPS = [
        ("Image Downloader", "Image Downloader"),
        ("Edge TTS", "Edge TTS Studio"),
        ("Supporting Clips", "Supporting Clips Extractor"),
        ("B-Roll Extractor", "B-Roll Clips Extractor"),
        ("YouTube Downloader", "YouTube Downloader"),
        ("Media Inventory", "Media Inventory Report"),
    ]

    def __init__(self, settings, project_context, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.project_context = project_context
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
            if index == 0:
                page = self._image_downloader_page()
            elif label == "Edge TTS":
                page = self._edge_tts_page()
            elif label == "Supporting Clips":
                page = self._supporting_clips_page()
            elif label == "B-Roll Extractor":
                page = self._b_roll_extractor_page()
            elif label == "YouTube Downloader":
                page = self._youtube_downloader_page()
            elif label == "Media Inventory":
                page = self._media_inventory_page()
            else:
                page = self._placeholder_page(title)
            self.pages.addWidget(page)

        tabs_layout.addStretch(1)
        root.addWidget(self.tabs_bar)
        root.addWidget(self.pages, 1)
        self.tab_group.button(0).setChecked(True)
        self.pages.setCurrentIndex(0)

    def _image_downloader_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            from hyperfame.ui.image_downloader_workspace import ImageDownloaderWorkspace
            layout.addWidget(ImageDownloaderWorkspace(page), 1)
        except Exception as exc:
            return self._placeholder_page(
                "Image Downloader · unavailable",
                f"Could not load the integrated downloader: {exc}"
            )
        return page

    def _edge_tts_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            layout.addWidget(EdgeTTSWorkspace(self.settings, self.project_context, page), 1)
        except Exception as exc:
            return self._placeholder_page("Edge TTS · unavailable", str(exc))
        return page

    def _youtube_downloader_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            from hyperfame.ui.youtube_downloader_workspace import YouTubeDownloaderWorkspace
            layout.addWidget(YouTubeDownloaderWorkspace(page), 1)
        except Exception as exc:
            return self._placeholder_page(
                "YouTube Downloader · unavailable",
                f"Could not load the integrated downloader: {exc}"
            )
        return page

    def _supporting_clips_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            from hyperfame.ui.supporting_clips_workspace import SupportingClipsWorkspace
            layout.addWidget(SupportingClipsWorkspace(page), 1)
        except Exception as exc:
            return self._placeholder_page("Supporting Clips · unavailable", str(exc))
        return page

    def _b_roll_extractor_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            from hyperfame.ui.b_roll_extractor_workspace import BRollExtractorWorkspace
            layout.addWidget(BRollExtractorWorkspace(page), 1)
        except Exception as exc:
            return self._placeholder_page("B-Roll Extractor · unavailable", str(exc))
        return page

    def _media_inventory_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            layout.addWidget(MediaInventoryWorkspace(self.project_context, page), 1)
        except Exception as exc:
            return self._placeholder_page("Media Inventory · unavailable", str(exc))
        return page

    def _placeholder_page(self, title: str, description: str | None = None) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        heading = QLabel(title)
        heading.setStyleSheet("font-size: 17pt; font-weight: 750; color: #202123;")
        description = QLabel(description or "Workspace reserved. This app will be implemented here in a later step.")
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
