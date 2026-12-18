"""Native YouTube Downloader workspace backed by yt-dlp."""
from __future__ import annotations

from pathlib import Path
import threading

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QSpinBox,
    QTextEdit, QVBoxLayout, QWidget,
)

from hyperfame.modules.youtube_downloader import DownloadOptions, YouTubeDownloadJob


class _DownloadWorker(QThread):
    progress = Signal(dict)
    completed = Signal(dict)
    failed = Signal(str)

    def __init__(self, url: str, options: DownloadOptions, parent=None):
        super().__init__(parent)
        self.job = YouTubeDownloadJob(url, options)

    def run(self):
        try:
            result = self.job.run(progress=self.progress.emit)
            self.completed.emit(result or {"status": "cancelled"})
        except Exception as exc:
            self.failed.emit(str(exc))

    def cancel(self):
        self.job.cancel()


class YouTubeDownloaderWorkspace(QWidget):
    """Download videos/audio and playlists the user is authorized to save."""

    def __init__(self, project_context, parent=None):
        super().__init__(parent)
        self.project_context = project_context
        self.worker: _DownloadWorker | None = None
        self.output_dir = Path(project_context.root).resolve() if project_context.root else None
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(12)

        panel = QFrame()
        panel.setObjectName("Panel")
        form = QFormLayout(panel)
        form.setContentsMargins(18, 16, 18, 16)
        form.setVerticalSpacing(10)

        self.url = QLineEdit()
        self.url.setPlaceholderText("Paste a YouTube video or playlist URL")
        form.addRow("YouTube URL", self.url)

        self.mode = QComboBox()
        self.mode.addItem("Video", "video")
        self.mode.addItem("Audio only", "audio")
        form.addRow("Download type", self.mode)

        self.quality = QComboBox()
        self.quality.addItems(["Best available", "4K · 2160p", "1440p", "1080p", "720p", "480p", "360p"])
        form.addRow("Video quality", self.quality)

        self.container = QComboBox()
        self.container.addItems(["MP4", "MKV", "WebM"])
        form.addRow("Video format", self.container)

        self.audio_format = QComboBox()
        self.audio_format.addItems(["MP3", "M4A", "WAV", "FLAC", "OPUS"])
        form.addRow("Audio format", self.audio_format)

        self.audio_quality = QComboBox()
        self.audio_quality.addItems(["Best", "128 kbps", "192 kbps", "256 kbps", "320 kbps"])
        form.addRow("Audio quality", self.audio_quality)

        self.playlist = QCheckBox("Download playlist")
        self.subtitles = QCheckBox("Download subtitles")
        self.auto_subtitles = QCheckBox("Include automatic subtitles")
        self.embed_subtitles = QCheckBox("Embed subtitles in video")
        self.thumbnail = QCheckBox("Embed thumbnail")
        self.metadata = QCheckBox("Embed metadata")
        self.metadata.setChecked(True)
        self.chapters = QCheckBox("Preserve chapters")
        self.chapters.setChecked(True)
        self.info_json = QCheckBox("Save info JSON")
        options_row = QVBoxLayout()
        for control in (self.playlist, self.subtitles, self.auto_subtitles,
                        self.embed_subtitles, self.thumbnail, self.metadata,
                        self.chapters, self.info_json):
            options_row.addWidget(control)
        form.addRow("Extra options", options_row)

        self.fragments = QSpinBox()
        self.fragments.setRange(1, 16)
        self.fragments.setValue(4)
        form.addRow("Concurrent fragments", self.fragments)

        self.rate_limit = QLineEdit()
        self.rate_limit.setPlaceholderText("No limit · e.g. 5M")
        form.addRow("Speed limit", self.rate_limit)

        self.output_label = QLabel(str(self.output_dir))
        self.output_label.setWordWrap(True)
        form.addRow("Save to project folder", self.output_label)

        self.start_button = QPushButton("Download")
        self.start_button.setObjectName("PrimaryButton")
        self.start_button.clicked.connect(self._start)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("GhostButton")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel)
        actions = QHBoxLayout()
        actions.addWidget(self.start_button)
        actions.addWidget(self.cancel_button)
        actions.addStretch(1)
        form.addRow("", actions)

        root.addWidget(panel)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        root.addWidget(self.progress)
        self.status = QLabel("Ready · powered by yt-dlp")
        self.status.setObjectName("Muted")
        root.addWidget(self.status)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Download activity and errors appear here.")
        root.addWidget(self.log, 1)

        self.mode.currentIndexChanged.connect(self._sync_mode)
        self.subtitles.toggled.connect(self._sync_subtitle_options)
        self.auto_subtitles.toggled.connect(self._auto_subtitles_changed)
        self._sync_mode()
        self.project_context.projectChanged.connect(self._project_changed)
        self.project_context.projectUpdated.connect(self._project_changed)
        self._project_changed()

    def _project_changed(self, *_args):
        root = self.project_context.root
        self.output_dir = Path(root).expanduser().resolve() if root else None
        self.output_label.setText(str(self.output_dir) if self.output_dir else "Open a project to set the output folder")
        self.start_button.setEnabled(bool(self.output_dir))

    def _sync_mode(self):
        audio = self.mode.currentData() == "audio"
        self.quality.setEnabled(not audio)
        self.container.setEnabled(not audio)
        self.audio_format.setEnabled(audio)
        self.audio_quality.setEnabled(audio)
        self.subtitles.setEnabled(True)
        self.auto_subtitles.setEnabled(True)
        self.embed_subtitles.setEnabled(not audio and self.subtitles.isChecked())

    def _sync_subtitle_options(self, enabled):
        self.embed_subtitles.setEnabled(enabled and self.mode.currentData() == "video")

    def _auto_subtitles_changed(self, enabled):
        if enabled and not self.subtitles.isChecked():
            self.subtitles.setChecked(True)

    def _options(self):
        quality_map = {
            "Best available": "best", "4K · 2160p": "2160p",
            "1440p": "1440p", "1080p": "1080p", "720p": "720p",
            "480p": "480p", "360p": "360p",
        }
        audio_quality_map = {"Best": "0", "128 kbps": "5", "192 kbps": "2",
                             "256 kbps": "1", "320 kbps": "0"}
        return DownloadOptions(
            output_dir=str(self.output_dir),
            mode=str(self.mode.currentData()),
            quality=quality_map[self.quality.currentText()],
            container=self.container.currentText().lower(),
            audio_format=self.audio_format.currentText().lower(),
            audio_quality=audio_quality_map[self.audio_quality.currentText()],
            playlist=self.playlist.isChecked(),
            subtitles=self.subtitles.isChecked(),
            auto_subtitles=self.auto_subtitles.isChecked(),
            embed_subtitles=self.embed_subtitles.isChecked(),
            embed_thumbnail=self.thumbnail.isChecked(),
            write_thumbnail=self.thumbnail.isChecked(),
            embed_metadata=self.metadata.isChecked(),
            embed_chapters=self.chapters.isChecked(),
            write_info_json=self.info_json.isChecked(),
            concurrent_fragments=self.fragments.value(),
            rate_limit=self.rate_limit.text().strip(),
        )

    def _start(self):
        if self.worker and self.worker.isRunning():
            return
        if not self.output_dir:
            QMessageBox.information(self, "YouTube Downloader", "Open a project first.")
            return
        url = self.url.text().strip()
        if not url:
            QMessageBox.information(self, "YouTube Downloader", "Paste a YouTube URL first.")
            return
        try:
            options = self._options()
            from hyperfame.modules.youtube_downloader import validate_options, normalize_youtube_url
            validate_options(options)
            normalize_youtube_url(url, allow_playlist=options.playlist)
        except (TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Invalid download settings", str(exc))
            return
        self.progress.setValue(0)
        self.log.clear()
        self.status.setText("Starting download…")
        self.start_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.worker = _DownloadWorker(url, options, self)
        self.worker.progress.connect(self._on_progress)
        self.worker.completed.connect(self._on_completed)
        self.worker.failed.connect(self._on_failed)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _on_progress(self, event):
        status = event.get("status", "")
        if status == "downloading":
            total = event.get("total_bytes") or event.get("total_bytes_estimate")
            downloaded = event.get("downloaded_bytes")
            if total and downloaded:
                self.progress.setValue(max(0, min(99, int(downloaded * 100 / total))))
            speed = event.get("speed")
            eta = event.get("eta")
            detail = f"Downloading · {Path(event.get('filename', 'media')).name}"
            if speed:
                detail += f" · {speed / 1024 / 1024:.1f} MB/s"
            if eta is not None:
                detail += f" · ETA {int(eta)}s"
            self.status.setText(detail)
        elif status == "finished":
            self.status.setText("Processing downloaded media…")
        elif status:
            self.status.setText(str(status).replace("_", " ").title())

    def _on_completed(self, result):
        state = result.get("status", "completed")
        self.progress.setValue(100 if state == "completed" else 0)
        self.status.setText("Download complete." if state == "completed" else "Download cancelled.")
        self.log.append(str(result))
    
    def _on_failed(self, message):
        self.status.setText("Download failed.")
        self.log.append(message)

    def _worker_finished(self):
        self.start_button.setEnabled(True)
        self.cancel_button.setEnabled(False)

    def _cancel(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.status.setText("Cancelling…")

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(3000)
        super().closeEvent(event)
