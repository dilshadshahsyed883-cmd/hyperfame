"""Native YouTube Downloader workspace backed by yt-dlp."""
from __future__ import annotations

from pathlib import Path
import threading
import json
from dataclasses import asdict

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

    def __init__(self, url: str, options: DownloadOptions, parent=None, metadata_only=False):
        super().__init__(parent)
        self.urls = [u.strip() for u in url.splitlines() if u.strip()]
        self.options = options
        self.job = YouTubeDownloadJob(self.urls[0], options)
        self.cancelled = threading.Event()
        self.metadata_only = metadata_only

    def _save_queue(self, pending, results):
        # Project-local recovery state; never launches a job automatically.
        path=Path(self.options.output_dir)/".youtube-queue.json"
        if path.is_symlink():
            raise ValueError("Unsafe queue state path")
        temp=path.with_suffix(".tmp")
        temp.write_text(json.dumps({"pending":pending,"results":results,"options":asdict(self.options)},indent=2),encoding="utf-8")
        temp.replace(path)

    def run(self):
        try:
            if self.metadata_only:
                self.completed.emit({"status":"metadata", "metadata":self.job.metadata()})
                return
            results = []
            pending=list(self.urls)
            self._save_queue(pending,results)
            for index, url in enumerate(self.urls, 1):
                if self.cancelled.is_set():
                    break
                self.job = YouTubeDownloadJob(url, self.options)
                try:
                    result = self.job.run(progress=lambda event: self.progress.emit(dict(event, queue_index=index, queue_total=len(self.urls))))
                    results.append(dict(result or {"status":"cancelled"},url=url))
                    if results[-1]["status"]=="completed":pending.remove(url)
                except Exception as exc:
                    results.append({"status":"failed","url":url,"error":str(exc)})
                self._save_queue(pending,results)
            completed=sum(r["status"]=="completed" for r in results)
            state="cancelled" if self.cancelled.is_set() else "completed" if completed==len(self.urls) else "partial" if completed else "failed"
            self.completed.emit({"status":state,"completed":completed,"total":len(self.urls),"results":results})
        except Exception as exc:
            self.failed.emit(str(exc))

    def cancel(self):
        self.cancelled.set()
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

        self.url = QTextEdit()
        self.url.setMaximumHeight(82)
        self.url.setPlaceholderText("One authorized YouTube video or playlist URL per line")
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

        self.subtitle_languages = QLineEdit("en")
        form.addRow("Subtitle languages", self.subtitle_languages)
        self.format_selector = QLineEdit()
        self.format_selector.setPlaceholderText("Optional format ID from preview")
        form.addRow("Format ID", self.format_selector)
        self.playlist_start = QSpinBox(); self.playlist_start.setRange(1,100000)
        self.playlist_end = QSpinBox(); self.playlist_end.setRange(0,100000)
        self.playlist_end.setSpecialValueText("All")
        bounds = QHBoxLayout(); bounds.addWidget(self.playlist_start); bounds.addWidget(self.playlist_end)
        form.addRow("Playlist range", bounds)
        self.retries = QSpinBox(); self.retries.setRange(0, 20); self.retries.setValue(10)
        form.addRow("Retries", self.retries)
        self.archive = QCheckBox("Skip previously downloaded IDs")
        form.addRow("",self.archive)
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
        self.preview_button = QPushButton("Preview metadata")
        self.preview_button.clicked.connect(lambda: self._start(metadata_only=True))
        actions.addWidget(self.preview_button)
        actions.addWidget(self.start_button)
        self.resume_button=QPushButton("Resume pending")
        self.resume_button.clicked.connect(self._resume)
        actions.addWidget(self.resume_button)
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
        busy=bool(self.worker and self.worker.isRunning())
        self.start_button.setEnabled(bool(self.output_dir) and not busy)
        self.preview_button.setEnabled(bool(self.output_dir) and not busy)
        self.resume_button.setEnabled(bool(self.output_dir and (self.output_dir/".youtube-queue.json").is_file()) and not busy)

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
            auto_subtitles=self.auto_subtitles.isChecked() and self.subtitles.isChecked(),
            embed_subtitles=self.embed_subtitles.isChecked() and self.subtitles.isChecked() and self.mode.currentData()=="video",
            subtitle_languages=tuple(x.strip() for x in self.subtitle_languages.text().split(",") if x.strip()),
            format_selector=self.format_selector.text().strip(),
            playlist_start=self.playlist_start.value(), playlist_end=self.playlist_end.value(),
            retries=self.retries.value(), fragment_retries=self.retries.value(),
            download_archive=str(self.output_dir / ".youtube-download-archive.txt") if self.archive.isChecked() else "",
            embed_thumbnail=self.thumbnail.isChecked(),
            write_thumbnail=self.thumbnail.isChecked(),
            embed_metadata=self.metadata.isChecked(),
            embed_chapters=self.chapters.isChecked(),
            write_info_json=self.info_json.isChecked(),
            concurrent_fragments=self.fragments.value(),
            rate_limit=self.rate_limit.text().strip(),
        )

    def _resume(self):
        if not self.output_dir:return
        try:
            state=json.loads((self.output_dir/".youtube-queue.json").read_text(encoding="utf-8"))
            pending=state["pending"]
            if not pending:
                self.status.setText("No pending sources.")
                return
            options=DownloadOptions(**state["options"])
            options.output_dir=str(self.output_dir)
            options.ffmpeg_location=""
            if options.download_archive:
                options.download_archive=str(self.output_dir/".youtube-download-archive.txt")
            self.url.setPlainText("\n".join(pending))
            self._start(resume_options=options)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            QMessageBox.warning(self,"Resume queue",str(exc))

    def _start(self, checked=False, metadata_only=False, resume_options=None):
        if self.worker and self.worker.isRunning():
            return
        if not self.output_dir:
            QMessageBox.information(self, "YouTube Downloader", "Open a project first.")
            return
        url = self.url.toPlainText().strip()
        if not url:
            QMessageBox.information(self, "YouTube Downloader", "Paste a YouTube URL first.")
            return
        try:
            options = resume_options or self._options()
            from hyperfame.modules.youtube_downloader import validate_options, normalize_youtube_url
            validate_options(options)
            urls=url.splitlines()
            if metadata_only and len(urls)!=1:
                raise ValueError("Preview one URL at a time.")
            for item in urls:
                if item.strip():normalize_youtube_url(item.strip(), allow_playlist=options.playlist)
        except (TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Invalid download settings", str(exc))
            return
        if not metadata_only and QMessageBox.question(self, "Authorized media", "Download only media you own or have permission to save. Continue?") != QMessageBox.StandardButton.Yes:
            return
        self.progress.setValue(0)
        self.log.clear()
        self.status.setText("Starting download…")
        self.start_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.resume_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.worker = _DownloadWorker(url, options, self, metadata_only)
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
                fraction=min(0.99,downloaded/total)
                self.progress.setValue(int(100*(event.get("queue_index",1)-1+fraction)/event.get("queue_total",1)))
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
        if state == "metadata":
            import json
            self.log.setPlainText(json.dumps(result["metadata"], indent=2, ensure_ascii=False))
            self.status.setText("Metadata ready")
            return
        self.progress.setValue(100 if state == "completed" else 0)
        self.status.setText(f"{state.title()} · {result.get('completed',0)}/{result.get('total',0)} sources")
        self.log.append(str(result))
    
    def _on_failed(self, message):
        self.status.setText("Download failed.")
        self.log.append(message)

    def _worker_finished(self):
        self.cancel_button.setEnabled(False)
        if self.worker:self.worker.deleteLater()
        self.worker=None
        self._project_changed()

    def _cancel(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.status.setText("Cancelling…")

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            event.ignore()
            return
        super().closeEvent(event)

