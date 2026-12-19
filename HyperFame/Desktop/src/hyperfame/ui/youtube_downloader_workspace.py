"""Native YouTube Downloader workspace backed by yt-dlp."""
from __future__ import annotations

from pathlib import Path
from hyperfame.core.diagnostic_logs import event as diagnostic_event
import json

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QMessageBox, QProgressBar, QPushButton, QDialog, QDialogButtonBox,
    QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem,
    QTextEdit, QVBoxLayout, QWidget,
)

from hyperfame.modules.youtube_downloader import DownloadOptions, YouTubeDownloadJob, normalize_youtube_url, validate_options
from hyperfame.modules.youtube_downloader.queue import DownloadQueue, MODE_LABELS


class _DownloadWorker(QThread):
    """Single-source worker; the UI owns queue scheduling and persistence."""
    progress = Signal(dict)
    completed = Signal(dict)
    failed = Signal(str)

    def __init__(self, url, options, parent=None, metadata_only=False, item_id=None):
        super().__init__(parent)
        self.job = YouTubeDownloadJob(url, options)
        self.metadata_only = metadata_only
        self.item_id = item_id
        self.stop_queue = False

    def run(self):
        try:
            if self.metadata_only:
                self.completed.emit({"status": "metadata", "metadata": self.job.metadata()})
            else:
                result = self.job.run(progress=self.progress.emit)
                self.completed.emit(result or {"status": "cancelled"})
        except Exception as exc:
            self.failed.emit(str(exc))

    def cancel_current(self):
        self.job.cancel()

    def cancel(self):
        # Global Pre-Process cancel-all / close must stop the entire queue.
        self.stop_queue = True
        self.cancel_current()


class YouTubeDownloaderWorkspace(QWidget):
    """Download videos/audio and playlists the user is authorized to save."""

    def __init__(self, project_context, parent=None):
        super().__init__(parent)
        self.project_context = project_context
        self.worker: _DownloadWorker | None = None
        self.output_dir = Path(project_context.root).resolve() if project_context.root else None
        self._queue_project = None
        self._details = []
        self.model = None
        self._paused = False
        self._run_queue = False
        self._queue_error = False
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
        self.url.setFixedHeight(104)
        self.url.setAcceptRichText(False)
        self.url.setPlaceholderText("One authorized YouTube video URL per line")
        form.addRow(QLabel("YouTube URLs (one per line)"))
        form.addRow(self.url)

        self.mode = QComboBox()
        self.mode.addItem("Video Only", "video_only")
        self.mode.addItem("Full Video", "video")
        self.mode.addItem("Audio Only", "audio")

        self.quality = QComboBox()
        self.quality.addItems(["Best available", "4K · 2160p", "1440p", "1080p", "720p", "480p", "360p"])
        self.quality.setCurrentText("1080p")

        self.container = QComboBox()
        self.container.addItems(["MP4", "MKV", "WebM"])

        self.audio_format = QComboBox()
        self.audio_format.addItems(["MP3", "M4A", "WAV", "FLAC", "OPUS"])

        self.audio_quality = QComboBox()
        self.audio_quality.addItems(["Best", "128 kbps", "192 kbps", "256 kbps", "320 kbps"])

        formats = QHBoxLayout()
        formats.setSpacing(12)
        for label, control in (
            ("Mode", self.mode),
            ("Video quality", self.quality),
            ("Video format", self.container),
            ("Audio format", self.audio_format),
            ("Audio quality", self.audio_quality),
        ):
            column = QVBoxLayout()
            column.setSpacing(4)
            column.addWidget(QLabel(label))
            control.setMinimumWidth(120)
            column.addWidget(control)
            formats.addLayout(column)
        formats.addStretch(1)
        form.addRow(formats)

        self.output_label = QLabel(str(self.output_dir))
        self.output_label.setWordWrap(True)
        form.addRow("Save to project folder", self.output_label)

        self.start_button = QPushButton("Add to Queue & Start")
        self.start_button.setObjectName("PrimaryButton")
        self.start_button.clicked.connect(self._start)
        self.cancel_button = QPushButton("Cancel Current")
        self.cancel_button.clicked.connect(self._cancel_current)
        self.retry_failed_button = QPushButton("Retry Failed")
        self.retry_failed_button.clicked.connect(self._retry_failed)
        actions = QHBoxLayout()
        self.preview_button = QPushButton("Preview metadata")
        self.preview_button.clicked.connect(lambda: self._start(metadata_only=True))
        actions.addWidget(self.preview_button)
        actions.addWidget(self.start_button)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.retry_failed_button)
        actions.addStretch(1)
        form.addRow("", actions)

        root.addWidget(panel)
        queue_panel = QFrame()
        queue_panel.setObjectName("Panel")
        queue_layout = QVBoxLayout(queue_panel)
        queue_layout.setContentsMargins(12, 10, 12, 12)
        queue_layout.setSpacing(8)
        toolbar = QHBoxLayout()
        title = QLabel("Download Queue")
        title.setStyleSheet("font-weight: 650;")
        toolbar.addWidget(title)
        self.queue_summary = QLabel("0 sources")
        self.queue_summary.setObjectName("Muted")
        toolbar.addWidget(self.queue_summary)
        toolbar.addStretch(1)
        queue_layout.addLayout(toolbar)
        queue_actions = QHBoxLayout()

        self.pause_button = QPushButton("Pause after current")
        self.pause_button.setCheckable(True)
        self.pause_button.toggled.connect(self._pause)
        self.pause_button.setEnabled(False)
        self.resume_button = QPushButton("Resume pending")
        self.resume_button.clicked.connect(self._resume)
        self.retry_selected_button = QPushButton("Retry Selected")
        self.retry_selected_button.clicked.connect(self._retry_selected)
        self.clear_finished_button = QPushButton("Remove Completed")
        self.clear_finished_button.clicked.connect(self._clear_completed)
        self.details_button = QPushButton("Details")
        self.details_button.clicked.connect(self._show_details)
        for button in (self.pause_button, self.resume_button, self.retry_selected_button,
                       self.clear_finished_button, self.details_button):
            queue_actions.addWidget(button)
        queue_actions.addStretch(1)

        self.queue = QTableWidget(0, 7)
        self.queue.setHorizontalHeaderLabels(["Source", "Mode", "Status", "Progress", "Speed", "ETA", "File / Error"])
        self.queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.queue.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue.setAlternatingRowColors(True)
        self.queue.verticalHeader().setVisible(False)
        header = self.queue.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 6):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.queue.itemSelectionChanged.connect(self._refresh_controls)
        queue_layout.addWidget(self.queue, 1)
        queue_layout.addLayout(queue_actions)

        progress_row = QHBoxLayout()
        self.status = QLabel("Ready")
        self.status.setObjectName("Muted")
        self.status.setWordWrap(True)
        progress_row.addWidget(self.status, 2)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        progress_row.addWidget(self.progress, 1)
        queue_layout.addLayout(progress_row)
        root.addWidget(queue_panel, 1)

        self.mode.currentIndexChanged.connect(self._sync_mode)
        self._sync_mode()
        self.project_context.projectChanged.connect(self._project_changed)
        self.project_context.projectUpdated.connect(self._project_changed)
        self._project_changed()

    def _project_changed(self, *_args):
        root = self.project_context.root
        output = Path(root).expanduser().resolve() if root else None
        if output != self._queue_project:
            self._queue_project = self.output_dir = output
            self._paused = False
            self._run_queue = False
            self._queue_error = False
            self._details.clear()
            self.model = DownloadQueue(output) if output else None
            if self.model:
                try:
                    self.model.load()
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    self._queue_error = True
                    self.status.setText(f"Queue recovery failed: {exc}")
            self._render_rows()
            self.progress.setValue(0)
            if not self._queue_error:
                self.status.setText("Ready")
        self.output_label.setText(str(output) if output else "Open a project to set the output folder")
        self._refresh_controls()

    def _persist(self):
        if not self.model:
            return False
        try:
            self.model.save()
            return True
        except (OSError, ValueError, TypeError) as exc:
            self._queue_error = True
            self._paused = True
            diagnostic_event("preprocess.youtube-downloader", "Queue save failed: %s", exc, level=40)
            self.status.setText(f"Queue save failed: {exc}")
            self._refresh_controls()
            return False

    def _selected_ids(self):
        return {self.queue.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
                for index in self.queue.selectionModel().selectedRows() if self.queue.item(index.row(), 0)}

    def _refresh_controls(self, *_args):
        busy = self.worker is not None
        available = bool(self.model) and not self._queue_error
        items = self.model.items if self.model else []
        selected = self._selected_ids()
        self.start_button.setEnabled(available)
        self.preview_button.setEnabled(available and not busy)
        self.resume_button.setEnabled(available and not busy and any(i.status == "pending" for i in items))
        self.pause_button.setEnabled(available and busy and not self.worker.metadata_only)
        self.cancel_button.setEnabled(busy and not self.worker.metadata_only and not self.worker.job.cancel_event.is_set())
        self.clear_finished_button.setEnabled(available and any(i.status == "completed" for i in items))
        self.retry_failed_button.setEnabled(available and any(i.status == "failed" for i in items))
        self.retry_selected_button.setEnabled(available and any(i.id in selected and i.status in {"failed", "cancelled"} for i in items))
        self.details_button.setEnabled(bool(self._details) or any(i.detail for i in items))

    def _cell(self, row, column):
        item = self.queue.item(row, column)
        return item.text() if item else ""

    def _row(self, identifier):
        for row in range(self.queue.rowCount()):
            if self.queue.item(row, 0) and self.queue.item(row, 0).data(Qt.ItemDataRole.UserRole) == identifier:
                return row
        return -1

    def _set_row(self, row, **values):
        if not 0 <= row < self.queue.rowCount():
            return
        columns = {"source": 0, "mode": 1, "status": 2, "progress": 3, "speed": 4, "eta": 5, "detail": 6}
        for key, value in values.items():
            item = QTableWidgetItem(str(value))
            item.setToolTip(str(value))
            self.queue.setItem(row, columns[key], item)

    def _append_row(self, item):
        row = self.queue.rowCount()
        self.queue.insertRow(row)
        self._set_row(row, source=item.url, mode=MODE_LABELS[item.options.mode],
                      status="Downloading" if item.status == "running" else item.status.title(),
                      progress="100%" if item.status == "completed" else "0%",
                      speed="—", eta="—", detail=item.detail)
        self.queue.item(row, 0).setData(Qt.ItemDataRole.UserRole, item.id)

    def _render_rows(self):
        self.queue.blockSignals(True)
        self.queue.setRowCount(0)
        if self.model:
            for item in self.model.items:
                self._append_row(item)
        self.queue.blockSignals(False)
        self._update_summary()
        self._refresh_controls()

    def _update_summary(self):
        from collections import Counter
        counts = Counter(i.status for i in self.model.items) if self.model else {}
        self.queue_summary.setText(f"{self.queue.rowCount()} sources" +
            "".join(f" · {counts[state]} {state}" for state in
                    ("pending", "running", "completed", "failed", "cancelled") if counts.get(state)))

    def _clear_completed(self):
        if not self.model:
            return
        self.model.clear_completed()
        if self._persist():
            # Remove terminal rows only; preserve live progress and stable IDs.
            for row in reversed(range(self.queue.rowCount())):
                if self._cell(row, 2) == "Completed":
                    self.queue.removeRow(row)
            self._update_summary()
            self._refresh_controls()

    def _show_details(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Download details")
        dialog.resize(760, 480)
        layout = QVBoxLayout(dialog)
        details = QTextEdit()
        details.setReadOnly(True)
        details.setPlainText("\n\n".join(self._details + [f"{item.url} · {MODE_LABELS[item.options.mode]} · {item.detail}" for item in self.model.items if item.detail]))
        layout.addWidget(details)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _pause(self, checked):
        self._paused = checked
        self.pause_button.setText("Resume queue" if checked else "Pause after current")
        self.status.setText("Pause requested · finishing current source" if checked else "Queue resumed")
        if not checked:
            self._start_next()

    def _sync_mode(self):
        audio = self.mode.currentData() == "audio"
        self.quality.setEnabled(not audio)
        self.container.setEnabled(not audio)
        self.audio_format.setEnabled(audio)
        self.audio_quality.setEnabled(audio)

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
            # Advanced options use the backend defaults; no extra UI controls.
        )

    def _authorize(self):
        return QMessageBox.question(self, "Authorized media",
            "Download only media you own or have permission to save. Continue?") == QMessageBox.StandardButton.Yes

    def _resume(self):
        if self.model and self.model.next() and self._authorize():
            self._unpause()
            self._start_next()

    def _unpause(self):
        self._run_queue = True
        self._paused = False
        self.pause_button.blockSignals(True)
        self.pause_button.setChecked(False)
        self.pause_button.setText("Pause after current")
        self.pause_button.blockSignals(False)

    def _retry_failed(self):
        if self.model:
            self._retry({item.id for item in self.model.items if item.status == "failed"})

    def _retry_selected(self):
        self._retry(self._selected_ids())

    def _retry(self, identifiers):
        if not self.model or not identifiers or not self._authorize():
            return
        if self.model.retry(identifiers):
            if not self._persist():
                return
            for item in self.model.items:
                if item.id in identifiers and item.status == "pending":
                    self._set_row(self._row(item.id), status="Pending", progress="0%", speed="—", eta="—", detail="")
            self._update_summary()
            self._unpause()
            self._refresh_controls()
            self._start_next()

    def _start(self, checked=False, metadata_only=False):
        if not self.model or self._queue_error:
            return
        urls = [line.strip() for line in self.url.toPlainText().splitlines() if line.strip()]
        if not urls:
            QMessageBox.information(self, "YouTube Downloader", "Paste a YouTube URL first.")
            return
        try:
            options = validate_options(self._options())
            urls = [normalize_youtube_url(url, options.playlist) for url in urls]
            if metadata_only:
                if self.worker or len(urls) != 1:
                    raise ValueError("Preview one URL at a time when the queue is idle.")
                self.status.setText("Fetching metadata…")
                self._launch(_DownloadWorker(urls[0], options, self, metadata_only=True))
                return
            if not self._authorize():
                return
            added = self.model.append(urls, options)
            if not added:
                self.status.setText("These sources with the same settings are already queued.")
                return
            if not self._persist():
                return
            for item in added:
                self._append_row(item)
            self.url.clear()
            self._unpause()
            self._update_summary()
            self._refresh_controls()
            self._start_next()
        except (TypeError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "Invalid download settings", str(exc))

    def _start_next(self):
        if self.worker or self._paused or not self._run_queue or self._queue_error or not self.model:
            return
        item = self.model.next()
        if not item:
            self._run_queue = False
            self._update_summary()
            self._refresh_controls()
            return
        item.status = "running"
        if not self._persist():
            item.status = "pending"
            return
        self._set_row(self._row(item.id), status="Downloading", progress="0%", speed="—", eta="—", detail="")
        self.progress.setValue(0)
        self.status.setText("Starting download…")
        self._update_summary()
        self._launch(_DownloadWorker(item.url, item.options, self, item_id=item.id))

    def _launch(self, worker):
        self.worker = worker
        worker.progress.connect(self._on_progress)
        worker.completed.connect(self._on_completed)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(self._worker_finished)
        self._refresh_controls()
        worker.start()

    def _active_item(self):
        if self.worker and self.model:
            return next((i for i in self.model.items if i.id == self.worker.item_id), None)
        return None

    def _on_progress(self, event):
        item = self._active_item()
        if not item:
            return
        row = self._row(item.id)
        status = event.get("status")
        if status == "downloading":
            total = event.get("total_bytes") or event.get("total_bytes_estimate")
            downloaded = event.get("downloaded_bytes")
            fraction = min(.99, downloaded / total) if total and downloaded is not None else None
            if fraction is not None:
                self.progress.setValue(int(100 * fraction))
            speed, eta = event.get("speed"), event.get("eta")
            filename = Path(event.get("filename") or "media").name
            self.status.setText(f"Downloading · {filename}")
            self._set_row(row, status="Downloading", progress=f"{fraction * 100:.1f}%" if fraction is not None else "—",
                          speed=f"{speed / 1024 / 1024:.1f} MB/s" if speed else "—",
                          eta=f"{int(eta)} s" if eta is not None else "—", detail=filename)
        elif status == "finished":
            self.status.setText("Processing downloaded media…")
            self._set_row(row, status="Processing", speed="—", eta="—")

    def _on_completed(self, result):
        if result.get("status") == "metadata":
            self._details.append(json.dumps(result["metadata"], ensure_ascii=False, indent=2))
            self.status.setText("Metadata ready")
            self._refresh_controls()
            self._show_details()
            return
        self._finish_item(result.get("status", "failed"), result.get("error") or "")

    def _on_failed(self, message):
        if self.worker and self.worker.metadata_only:
            self._details.append(message)
            self.status.setText("Metadata request failed.")
            diagnostic_event("preprocess.youtube-downloader", "%s", message, level=40)
            self._refresh_controls()
        else:
            self._finish_item("failed", message)

    def _finish_item(self, status, detail):
        item = self._active_item()
        if not item:
            return
        item.status = status if status in {"completed", "cancelled", "failed"} else "failed"
        row = self._row(item.id)
        item.detail = detail or (self._cell(row, 6) if row >= 0 and status == "completed" else "")
        self._set_row(row, status=item.status.title(), progress="100%" if item.status == "completed" else self._cell(row, 3),
                      speed="—", eta="—", detail=item.detail)
        diagnostic_event("preprocess.youtube-downloader", "%s · %s: %s", MODE_LABELS[item.options.mode],
                         item.status, item.detail, level=40 if item.status == "failed" else 20)
        if item.status == "completed":
            self.progress.setValue(100)
        self.status.setText(item.status.title())
        self._persist()
        self._update_summary()
        self._refresh_controls()

    def _worker_finished(self):
        worker = self.worker
        if not worker:
            return
        if worker.item_id and self._active_item() and self._active_item().status == "running":
            self._finish_item("cancelled" if worker.job.cancel_event.is_set() else "failed", "Worker ended without a result")
        if worker.stop_queue:
            self._paused = True
            self._run_queue = False
        self.worker = None
        worker.deleteLater()
        if self._paused:
            self.status.setText("Queue paused · resume pending sources")
        self._refresh_controls()
        self._start_next()

    def _cancel_current(self):
        if self.worker:
            self.worker.cancel_current()
            self.status.setText("Cancelling current source…")
            self._refresh_controls()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            event.ignore()
            return
        super().closeEvent(event)
