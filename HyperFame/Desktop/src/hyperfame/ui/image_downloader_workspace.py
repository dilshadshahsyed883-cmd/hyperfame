"""Native PySide6 Image Downloader panel using the staged, audited backend."""
from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import os
import re
import sys
import threading

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QProgressBar, QPushButton, QSpinBox,
    QPlainTextEdit, QVBoxLayout, QWidget,
)


class _ImageDownloadWorker(QThread):
    log = Signal(str)
    finished_result = Signal(dict)

    def __init__(self, keywords: list[str], output: str, count: int,
                 workers: int, safe_search: bool, parent=None):
        super().__init__(parent)
        self.keywords = keywords
        self.output = output
        self.count = count
        self.workers = workers
        self.safe_search = safe_search
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def _emit_capture(self, buffer: StringIO):
        value = buffer.getvalue()
        if value:
            for line in value.splitlines():
                self.log.emit(line)

    def run(self):
        backend = Path(__file__).resolve().parents[3] / "apps" / "ImageDownloader"
        backend_path = str(backend)
        if backend_path not in sys.path:
            sys.path.insert(0, backend_path)
        import crawler
        import downloader
        os.makedirs(self.output, exist_ok=True)
        saved = []
        completed = 0
        failures = []
        try:
            for keyword in self.keywords:
                if self._cancel.is_set():
                    break
                self.log.emit(f"Searching Bing Images: {keyword}")
                buffer = StringIO()
                try:
                    with redirect_stdout(buffer):
                        batches = crawler.iter_bing_image_batches(
                            keyword, safe_mode=self.safe_search, max_pages=30
                        )
                        for batch_no, batch in enumerate(batches, 1):
                            if self._cancel.is_set() or completed >= self.count:
                                break
                            self.log.emit(f"Downloading batch {batch_no} for: {keyword}")
                            remaining = self.count - completed
                            safe_prefix = re.sub(r"[^A-Za-z0-9._-]+", "_", keyword).strip("._")[:48] or "image"
                            completed += downloader.download_images(
                                image_urls=batch,
                                dst_dir=self.output,
                                file_prefix=safe_prefix,
                                concurrency=self.workers,
                                timeout=15,
                                target=remaining,
                                saved_paths=saved,
                            )
                            self._emit_capture(buffer)
                            buffer = StringIO()
                            self.log.emit(f"Progress: {completed}/{self.count} images")
                            if completed >= self.count:
                                break
                except Exception as exc:
                    failures.append(f"{keyword}: {exc}")
                    self.log.emit(f"Search failed for '{keyword}': {exc}")
                finally:
                    self._emit_capture(buffer)
            self.finished_result.emit({
                "downloaded": completed,
                "target": self.count,
                "cancelled": self._cancel.is_set(),
                "saved": saved,
                "failures": failures,
            })
        except Exception as exc:
            self.finished_result.emit({
                "downloaded": completed, "target": self.count,
                "cancelled": self._cancel.is_set(), "saved": saved,
                "failures": failures + [str(exc)],
            })


class ImageDownloaderWorkspace(QWidget):
    """Image search and batch downloader embedded in the Pre-Process tab."""

    def __init__(self, project_context, parent=None):
        super().__init__(parent)
        self.project_context = project_context
        self.worker: _ImageDownloadWorker | None = None
        self.output_dir = Path(project_context.root).resolve() if project_context.root else None
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(10)

        panel = QFrame()
        panel.setObjectName("Panel")
        form = QFormLayout(panel)
        form.setContentsMargins(16, 14, 16, 14)
        form.setVerticalSpacing(9)

        self.keywords = QPlainTextEdit()
        self.keywords.setPlaceholderText("Enter image search terms, one per line")
        self.keywords.setMaximumHeight(100)
        form.addRow("Search terms", self.keywords)

        self.count = QSpinBox()
        self.count.setRange(1, 1000)
        self.count.setValue(30)
        form.addRow("Images per run", self.count)

        self.workers = QSpinBox()
        self.workers.setRange(1, 4)
        self.workers.setValue(4)
        form.addRow("Download workers", self.workers)

        self.safe_search = QCheckBox("Enable Bing safe search")
        self.safe_search.setChecked(True)
        form.addRow("Search safety", self.safe_search)

        self.output_label = QLabel(str(self.output_dir))
        self.output_label.setWordWrap(True)
        form.addRow("Save images to project folder", self.output_label)

        actions = QHBoxLayout()
        self.start_button = QPushButton("Search & Download")
        self.start_button.setObjectName("PrimaryButton")
        self.start_button.clicked.connect(self._start)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("GhostButton")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel)
        actions.addWidget(self.start_button)
        actions.addWidget(self.cancel_button)
        actions.addStretch(1)
        form.addRow("", actions)

        root.addWidget(panel)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        root.addWidget(self.progress)
        self.status = QLabel("Ready · Bing Images API · duplicate detection and image validation enabled")
        self.status.setObjectName("Muted")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Search and download activity appears here.")
        root.addWidget(self.log, 1)
        self.project_context.projectChanged.connect(self._project_changed)
        self.project_context.projectUpdated.connect(self._project_changed)
        self._project_changed()

    def _project_changed(self, *_args):
        root = self.project_context.root
        self.output_dir = Path(root).expanduser().resolve() if root else None
        self.output_label.setText(str(self.output_dir) if self.output_dir else "Open a project to set the output folder")
        self.start_button.setEnabled(bool(self.output_dir))

    def _start(self):
        if self.worker and self.worker.isRunning():
            return
        if not self.output_dir:
            QMessageBox.information(self, "Image Downloader", "Open a project first.")
            return
        terms = [line.strip() for line in self.keywords.toPlainText().splitlines() if line.strip()]
        if not terms:
            QMessageBox.information(self, "Image Downloader", "Enter at least one search term.")
            return
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.progress.setValue(0)
        self.log.clear()
        self.status.setText("Searching and downloading…")
        self.start_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.worker = _ImageDownloadWorker(
            terms, str(self.output_dir), self.count.value(),
            self.workers.value(), self.safe_search.isChecked(), self
        )
        self.worker.log.connect(self._on_log)
        self.worker.finished_result.connect(self._on_finished)
        self.worker.start()

    def _cancel(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.status.setText("Cancelling after the current download batch…")
            self.cancel_button.setEnabled(False)

    def _on_log(self, message: str):
        self.log.appendPlainText(message)
        if message.startswith("Progress:"):
            try:
                done, total = message.split(":", 1)[1].strip().split("/")
                self.progress.setValue(min(100, int(done) * 100 // max(1, int(total))))
            except (ValueError, TypeError):
                pass

    def _on_finished(self, result: dict):
        self.start_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        done = int(result.get("downloaded", 0))
        target = int(result.get("target", 0))
        cancelled = bool(result.get("cancelled"))
        self.progress.setValue(min(100, done * 100 // max(1, target)))
        state = "Cancelled" if cancelled else ("Complete" if done >= target else "Finished with partial results")
        self.status.setText(f"{state} · {done}/{target} images saved · {self.output_dir}")
        for failure in result.get("failures", []):
            self.log.appendPlainText(f"ERROR: {failure}")
        self.log.appendPlainText(f"Saved {done} images to {self.output_dir}")

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(3000)
        super().closeEvent(event)
