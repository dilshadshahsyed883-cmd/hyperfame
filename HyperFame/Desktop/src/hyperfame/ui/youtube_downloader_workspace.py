"""Native YouTube Downloader workspace backed by yt-dlp."""
from __future__ import annotations

from pathlib import Path
from hyperfame.core.diagnostic_logs import event as diagnostic_event
import threading
import tempfile
import json
from dataclasses import asdict

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QMessageBox, QProgressBar, QPushButton, QDialog, QDialogButtonBox,
    QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem,
    QTextEdit, QVBoxLayout, QWidget,
)

from hyperfame.modules.youtube_downloader import DownloadOptions, YouTubeDownloadJob


class _DownloadWorker(QThread):
    progress = Signal(dict)
    completed = Signal(dict)
    failed = Signal(str)
    item_started = Signal(int)
    item_finished = Signal(int, dict)
    queue_state = Signal(str)

    def __init__(self, url: str, options: DownloadOptions, parent=None, metadata_only=False):
        super().__init__(parent)
        self.urls = [u.strip() for u in url.splitlines() if u.strip()]
        self.options = options
        self.job = YouTubeDownloadJob(self.urls[0], options)
        self.cancelled = threading.Event()
        self.paused = threading.Event()
        self.metadata_only = metadata_only

    def _save_queue(self, pending, results):
        # Project-local recovery state; never launches a job automatically.
        path=Path(self.options.output_dir)/".youtube-queue.json"
        if path.is_symlink():
            raise ValueError("Unsafe queue state path")
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=".youtube-queue-", suffix=".tmp", delete=False) as handle:
                temp = Path(handle.name)
                json.dump({"pending": pending, "results": results, "options": asdict(self.options)}, handle, indent=2)
            temp.replace(path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def run(self):
        try:
            if self.metadata_only:
                self.completed.emit({"status":"metadata", "metadata":self.job.metadata()})
                return
            results = []
            pending=list(self.urls)
            self._save_queue(pending,results)
            for index, url in enumerate(self.urls, 1):
                if self.paused.is_set() and not self.cancelled.is_set():
                    self.queue_state.emit("Paused · resume to continue pending sources")
                    while self.paused.is_set() and not self.cancelled.wait(0.15):
                        pass
                if self.cancelled.is_set():
                    break
                self.job = YouTubeDownloadJob(url, self.options)
                if self.cancelled.is_set():
                    self.job.cancel()
                    break
                self.item_started.emit(index - 1)
                try:
                    result = self.job.run(progress=lambda event: self.progress.emit(dict(event, queue_index=index, queue_total=len(self.urls))))
                    results.append(dict(result or {"status":"cancelled"},url=url))
                    if results[-1]["status"]=="completed":pending.remove(url)
                except Exception as exc:
                    results.append({"status":"failed","url":url,"error":str(exc)})
                self.item_finished.emit(index - 1, results[-1])
                self._save_queue(pending,results)
            completed=sum(r["status"]=="completed" for r in results)
            state="cancelled" if self.cancelled.is_set() else "completed" if completed==len(self.urls) else "partial" if completed else "failed"
            self.completed.emit({"status":state,"completed":completed,"total":len(self.urls),"results":results})
        except Exception as exc:
            self.failed.emit(str(exc))

    def pause(self, checked):
        if checked:
            self.paused.set()
        else:
            self.paused.clear()

    def cancel(self):
        self.cancelled.set()
        self.paused.clear()
        self.job.cancel()


class YouTubeDownloaderWorkspace(QWidget):
    """Download videos/audio and playlists the user is authorized to save."""

    def __init__(self, project_context, parent=None):
        super().__init__(parent)
        self.project_context = project_context
        self.worker: _DownloadWorker | None = None
        self.output_dir = Path(project_context.root).resolve() if project_context.root else None
        self._queue_project = None
        self._details = []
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
        self.mode.addItem("Video", "video")
        self.mode.addItem("Audio only", "audio")

        self.quality = QComboBox()
        self.quality.addItems(["Best available", "4K · 2160p", "1440p", "1080p", "720p", "480p", "360p"])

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

        self.start_button = QPushButton("Download")
        self.start_button.setObjectName("PrimaryButton")
        self.start_button.clicked.connect(self._start)
        actions = QHBoxLayout()
        self.preview_button = QPushButton("Preview metadata")
        self.preview_button.clicked.connect(lambda: self._start(metadata_only=True))
        actions.addWidget(self.preview_button)
        actions.addWidget(self.start_button)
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

        self.pause_button = QPushButton("Pause after current")
        self.pause_button.setCheckable(True)
        self.pause_button.toggled.connect(self._pause)
        self.pause_button.setEnabled(False)
        self.resume_button = QPushButton("Resume pending")
        self.resume_button.clicked.connect(self._resume)
        self.cancel_button = QPushButton("Cancel queue")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel)
        self.clear_finished_button = QPushButton("Clear completed")
        self.clear_finished_button.clicked.connect(self._clear_completed)
        self.details_button = QPushButton("Details")
        self.details_button.clicked.connect(self._show_details)
        for button in (self.pause_button, self.resume_button, self.cancel_button,
                       self.clear_finished_button, self.details_button):
            toolbar.addWidget(button)
        queue_layout.addLayout(toolbar)

        self.queue = QTableWidget(0, 6)
        self.queue.setHorizontalHeaderLabels(["Source", "Status", "Progress", "Speed", "ETA", "File / Error"])
        self.queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue.setAlternatingRowColors(True)
        self.queue.verticalHeader().setVisible(False)
        header = self.queue.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        queue_layout.addWidget(self.queue, 1)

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
        self.output_dir = Path(root).expanduser().resolve() if root else None
        self.output_label.setText(str(self.output_dir) if self.output_dir else "Open a project to set the output folder")
        if self.output_dir != self._queue_project:
            self._queue_project = self.output_dir
            self._restore_queue()
        self._refresh_controls()

    def _saved_queue(self):
        if not self.output_dir:
            return {}
        path = self.output_dir / ".youtube-queue.json"
        if path.is_symlink() or not path.is_file():
            return {}
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            return state if isinstance(state, dict) else {}
        except (OSError, ValueError):
            return {}

    def _refresh_controls(self):
        busy = self.worker is not None
        self.start_button.setEnabled(bool(self.output_dir) and not busy)
        self.preview_button.setEnabled(bool(self.output_dir) and not busy)
        self.resume_button.setEnabled(bool(self._saved_queue().get("pending")) and not busy)
        self.pause_button.setEnabled(busy and not self.worker.metadata_only and not self.worker.cancelled.is_set())
        self.cancel_button.setEnabled(busy and not self.worker.cancelled.is_set())
        self.clear_finished_button.setEnabled(not busy and any(
            self._cell(row, 1) == "Completed" for row in range(self.queue.rowCount())))
        self.details_button.setEnabled(bool(self._details))

    def _cell(self, row, column):
        item = self.queue.item(row, column)
        return item.text() if item else ""

    def _set_row(self, row, **values):
        if not 0 <= row < self.queue.rowCount():
            return
        columns = {"source": 0, "status": 1, "progress": 2, "speed": 3, "eta": 4, "detail": 5}
        for key, value in values.items():
            item = QTableWidgetItem(str(value))
            item.setToolTip(str(value))
            self.queue.setItem(row, columns[key], item)

    def _add_row(self, source, status="Pending", progress="0%", detail=""):
        row = self.queue.rowCount()
        self.queue.insertRow(row)
        self._set_row(row, source=source, status=status, progress=progress,
                      speed="—", eta="—", detail=detail)

    def _update_summary(self):
        from collections import Counter
        counts = Counter(self._cell(row, 1) for row in range(self.queue.rowCount()))
        self.queue_summary.setText(f"{self.queue.rowCount()} sources" +
            "".join(f" · {counts[state]} {state.lower()}" for state in
                    ("Pending", "Downloading", "Processing", "Completed", "Failed", "Cancelled")
                    if counts[state]))

    def _restore_queue(self):
        self.queue.setRowCount(0)
        self._details.clear()
        self.progress.setValue(0)
        self.status.setText("Ready")
        state = self._saved_queue()
        pending = list(state.get("pending", [])) if isinstance(state.get("pending"), list) else []
        for result in state.get("results", []) if isinstance(state.get("results"), list) else []:
            if not isinstance(result, dict):
                continue
            source = str(result.get("url", ""))
            status = str(result.get("status", "failed")).title()
            self._add_row(source, status, "100%" if status == "Completed" else "0%",
                          str(result.get("error", "")))
            self._details.append(json.dumps(result, ensure_ascii=False, indent=2))
            if status != "Completed" and source in pending:
                pending.remove(source)
        for url in pending:
            self._add_row(str(url))
        self._update_summary()

    def _clear_completed(self):
        if self.worker:
            return
        for row in reversed(range(self.queue.rowCount())):
            if self._cell(row, 1) == "Completed":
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
        details.setPlainText("\n\n".join(self._details))
        layout.addWidget(details)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _pause(self, checked):
        if self.worker and not self.worker.metadata_only:
            self.worker.pause(checked)
            self.pause_button.setText("Resume queue" if checked else "Pause after current")
            self.status.setText("Pause requested · finishing current source" if checked else "Queue resumed")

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

    def _resume(self):
        if not self.output_dir:return
        try:
            state=self._saved_queue()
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
        if self.worker is not None:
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
        self._details.clear()
        if not metadata_only:
            self.queue.setRowCount(0)
            for item in url.splitlines():
                if item.strip():
                    self._add_row(item.strip())
            self._update_summary()
        self.status.setText("Fetching metadata…" if metadata_only else "Starting download…")
        self.pause_button.blockSignals(True)
        self.pause_button.setChecked(False)
        self.pause_button.setText("Pause after current")
        self.pause_button.blockSignals(False)
        self.worker = _DownloadWorker(url, options, self, metadata_only)
        self.worker.progress.connect(self._on_progress)
        self.worker.item_started.connect(self._on_item_started)
        self.worker.item_finished.connect(self._on_item_finished)
        self.worker.queue_state.connect(self.status.setText)
        self.worker.completed.connect(self._on_completed)
        self.worker.failed.connect(self._on_failed)
        self.worker.finished.connect(self._worker_finished)
        self._refresh_controls()
        self.worker.start()

    def _on_item_started(self, row):
        self._set_row(row, status="Downloading")
        self._update_summary()

    def _on_item_finished(self, row, result):
        state = str(result.get("status", "failed")).title()
        diagnostic_event("preprocess.youtube-downloader", "Source %s: %s %s", row + 1, state, result.get("error", ""), level=40 if state == "Failed" else 20)
        self._set_row(row, status=state, progress="100%" if state == "Completed" else self._cell(row, 2),
                      speed="—", eta="—", detail=result.get("error") or self._cell(row, 5))
        self._details.append(json.dumps(result, ensure_ascii=False, indent=2))
        self._update_summary()
        self.details_button.setEnabled(True)

    def _on_progress(self, event):
        status = event.get("status", "")
        row = event.get("queue_index", 1) - 1
        if status == "downloading":
            total = event.get("total_bytes") or event.get("total_bytes_estimate")
            downloaded = event.get("downloaded_bytes")
            fraction = None
            if total and downloaded is not None:
                fraction=min(0.99,downloaded/total)
                self.progress.setValue(int(100*(event.get("queue_index",1)-1+fraction)/event.get("queue_total",1)))
            speed = event.get("speed")
            eta = event.get("eta")
            detail = f"Downloading · {Path(event.get('filename') or 'media').name}"
            if speed:
                detail += f" · {speed / 1024 / 1024:.1f} MB/s"
            if eta is not None:
                detail += f" · ETA {int(eta)}s"
            self.status.setText(detail)
            changed = self._cell(row, 1) != "Downloading"
            self._set_row(row, status="Downloading",
                          progress=f"{fraction*100:.1f}%" if fraction is not None else "—",
                          speed=f"{speed/1024/1024:.1f} MB/s" if speed else "—",
                          eta=f"{int(eta)} s" if eta is not None else "—",
                          detail=Path(event.get("filename") or "media").name)
            if changed:
                self._update_summary()
        elif status == "finished":
            self.status.setText("Processing downloaded media…")
            self._set_row(row, status="Processing", speed="—", eta="—")
            self._update_summary()
        elif status:
            self.status.setText(str(status).replace("_", " ").title())

    def _on_completed(self, result):
        state = result.get("status", "completed")
        if state == "metadata":
            self._details.append(json.dumps(result["metadata"], indent=2, ensure_ascii=False))
            self.status.setText("Metadata ready")
            self.details_button.setEnabled(True)
            self._show_details()
            return
        complete = result.get("completed", 0)
        total = result.get("total", 0)
        self.progress.setValue(round(100 * complete / total) if total else 0)
        self.status.setText(f"{state.title()} · {complete}/{total} sources")
        self._update_summary()
    
    def _on_failed(self, message):
        diagnostic_event("preprocess.youtube-downloader", "%s", message, level=40)
        self.status.setText("Download failed.")
        self._details.append(message)
        if self.worker and not self.worker.metadata_only:
            for row in range(self.queue.rowCount()):
                if self._cell(row, 1) in {"Downloading", "Processing"}:
                    self._set_row(row, status="Failed", detail=message, speed="—", eta="—")
        self._update_summary()
        self.details_button.setEnabled(True)

    def _worker_finished(self):
        if self.worker:
            self.worker.deleteLater()
        self.worker = None
        self.pause_button.blockSignals(True)
        self.pause_button.setChecked(False)
        self.pause_button.setText("Pause after current")
        self.pause_button.blockSignals(False)
        self._project_changed()

    def _cancel(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.status.setText("Cancelling…")
            self._refresh_controls()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            event.ignore()
            return
        super().closeEvent(event)
