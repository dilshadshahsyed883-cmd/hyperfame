"""Horizontal launcher shell for preprocessing tools; individual apps are added incrementally."""

from __future__ import annotations

from PySide6.QtCore import Qt, QThread
from hyperfame.ui.preprocess_jobs import PreProcessJobsPanel
from pathlib import Path
import sys


from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QTabWidget, QVBoxLayout, QWidget,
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
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Match Studio's native numbered QTabWidget navigation and styling.
        self.pages = QTabWidget(self)
        self.pages.setDocumentMode(True)
        self.pages.setObjectName("PreProcessTabs")

        for index, (label, title) in enumerate(self.APPS):
            if label == "Image Downloader":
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
            self.pages.addTab(page, f"{index + 1}. {label}")

        root.addWidget(self.pages, 1)
        self.jobs = PreProcessJobsPanel(self.pages, [label for label, _ in self.APPS], self)
        root.addWidget(self.jobs)
        self.project_context.switch_guard = self.has_active_jobs

    def has_active_jobs(self) -> bool:
        return self.jobs.has_active_jobs()

    def _image_downloader_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            from hyperfame.ui.image_downloader_workspace import ImageDownloaderWorkspace
            layout.addWidget(ImageDownloaderWorkspace(self.project_context, page), 1)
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
            from hyperfame.ui.edge_tts_workspace import EdgeTTSWorkspace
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
            layout.addWidget(YouTubeDownloaderWorkspace(self.project_context, page), 1)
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
            layout.addWidget(SupportingClipsWorkspace(self.project_context, page), 1)
        except Exception as exc:
            return self._placeholder_page("Supporting Clips · unavailable", str(exc))
        return page

    def _b_roll_extractor_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            from hyperfame.ui.b_roll_extractor_workspace import BRollExtractorWorkspace
            layout.addWidget(BRollExtractorWorkspace(self.project_context, page), 1)
        except Exception as exc:
            return self._placeholder_page("B-Roll Extractor · unavailable", str(exc))
        return page

    def _media_inventory_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            from hyperfame.ui.media_inventory_workspace import MediaInventoryWorkspace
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

