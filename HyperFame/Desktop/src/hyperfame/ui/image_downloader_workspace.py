"""Native project-local image downloader and finishing tools."""
from __future__ import annotations

from pathlib import Path
import re
import sys
import threading
import time
import json
import uuid

from PySide6.QtCore import QThread, QTimer, QUrl, Signal, QSize, Qt
from PySide6.QtGui import QDesktopServices, QPixmap, QIcon
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QMessageBox, QProgressBar, QPushButton, QSpinBox,
    QPlainTextEdit, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QVBoxLayout, QWidget, QDialog, QListWidget, QListWidgetItem,
)

backend = Path(__file__).resolve().parents[3] / "apps" / "ImageDownloader"
if str(backend) not in sys.path:
    sys.path.insert(0, str(backend))


class _ImageDownloadWorker(QThread):
    log = Signal(str)
    row_changed = Signal(int, int, str)
    progress = Signal(int)
    finished_result = Signal(dict)

    def __init__(self, jobs, output, workers, image_type, color, face_only,
                 auto_finish, mode=None, parent=None, quality_options=(450,800,"any"), crop=(50,0,100)):
        super().__init__(parent)
        self.jobs, self.output, self.workers = jobs, Path(output), workers
        self.image_type, self.color, self.face_only = image_type, color, face_only
        self.auto_finish, self.mode = auto_finish, mode
        self._cancel = threading.Event()
        self.quality_options, self.crop = quality_options, crop

    def cancel(self):
        self._cancel.set()

    def run(self):
        saved = completed = exported = failed = 0
        target = sum(count for _, count in self.jobs)
        try:
            from project_tools import finish_image, project_images
            self.output.mkdir(parents=True, exist_ok=True)
            if self.mode:
                paths = project_images(self.output)
                if self.mode == 'convert':
                    paths = [p for p in paths if p.suffix.lower() == '.webp']
                target = len(paths)
                for source in paths:
                    if self._cancel.is_set():
                        break
                    try:
                        result = finish_image(source, self.output, self.mode, self.crop)
                        if result:
                            exported += 1
                            self.log.emit(f"Exported: {result.name}")
                    except Exception as exc:
                        failed += 1
                        self.log.emit(f"{source.name}: {exc}")
                    completed += 1
                    self.progress.emit(completed * 100 // max(1, target))
            else:
                import crawler
                import downloader
                quality = downloader.ImageQuality(self.output, *self.quality_options)
                for row, (keyword, count) in enumerate(self.jobs):
                    if self._cancel.is_set():
                        self.row_changed.emit(row, 0, "Cancelled")
                        continue
                    done = 0
                    paths = []
                    self.row_changed.emit(row, 0, "Searching")
                    prefix = re.sub(r"[^A-Za-z0-9._-]+", "_", keyword).strip("._")[:48] or "image"
                    def result(ok):
                        nonlocal done, saved
                        if ok:
                            done += 1
                            saved += 1
                        self.row_changed.emit(row, done, "Downloading")
                        self.progress.emit(saved * 100 // max(1, target))
                    error = False
                    try:
                        for page, batch in enumerate(crawler.iter_bing_image_batches(
                            keyword, face_only=self.face_only, safe_mode=True,
                            max_pages=100, image_type=self.image_type, color=self.color,
                            cancel_event=self._cancel, log=self.log.emit
                        ), 1):
                            if self._cancel.is_set() or done >= count:
                                break
                            downloader.download_images(
                                batch, str(self.output), file_prefix=f"{prefix}_{page:03d}",
                                concurrency=self.workers, timeout=15, target=count-done,
                                saved_paths=paths, cancel_event=self._cancel,
                                on_result=result, log=self.log.emit, quality=quality,
                            )
                            if done >= count:
                                break
                        if self.auto_finish and not self._cancel.is_set():
                            self.row_changed.emit(row, done, "Finishing")
                            for source in paths:
                                if self._cancel.is_set():
                                    break
                                try:
                                    target_file = finish_image(source, self.output, crop=self.crop)
                                    exported += 1
                                    self.log.emit(f"Exported: {target_file.name}")
                                except Exception as exc:
                                    failed += 1
                                    self.log.emit(f"Finishing failed: {exc}")
                    except Exception as exc:
                        error = True
                        failed += 1
                        self.log.emit(f"{keyword}: {exc}")
                    state = ("Cancelled" if self._cancel.is_set() else
                             "Error" if error else "Complete" if done == count else "Partial")
                    self.row_changed.emit(row, done, state)
                if quality.sources:
                    report=self.output / f"image-sources-{uuid.uuid4().hex[:10]}.json"
                    report.write_text(json.dumps(quality.sources,indent=2),encoding="utf-8")
                    self.log.emit(f"Source report: {report.name} (licenses require verification)")
        except Exception as exc:
            failed += 1
            self.log.emit(f"Error: {exc}")
        finally:
            self.finished_result.emit(dict(saved=saved, target=target, exported=exported,
                                           completed=completed, failed=failed, mode=self.mode,
                                           cancelled=self._cancel.is_set(), output=str(self.output)))


class ImageDownloaderWorkspace(QWidget):
    """Image search and processing embedded in Pre-Process."""

    def __init__(self, project_context, parent=None):
        super().__init__(parent)
        self.project_context = project_context
        self.worker = None
        self.output_dir = None
        self._started = 0
        self._result = None
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        panel = QFrame()
        panel.setObjectName("Panel")
        form = QFormLayout(panel)
        self.keywords = QPlainTextEdit()
        self.keywords.setPlaceholderText("Search term, optional count (one per line)\nJustin Herbert, 20")
        self.keywords.setMaximumHeight(85)
        form.addRow("Search terms", self.keywords)
        self.import_button = QPushButton("Import TXT")
        self.import_button.clicked.connect(self._import)
        self.count = QSpinBox()
        self.count.setRange(1, 1000)
        self.count.setValue(30)
        self.workers = QSpinBox()
        self.workers.setRange(1, 4)
        self.workers.setValue(4)
        options = QHBoxLayout()
        for widget in (self.import_button, QLabel("Default count"), self.count,
                       QLabel("Workers"), self.workers):
            options.addWidget(widget)
        options.addStretch()
        form.addRow(options)
        self.image_type = QComboBox()
        for label, value in [("Any type", None), ("Photo", "photo"), ("Clip art", "clipart"), ("Line drawing", "linedrawing")]:
            self.image_type.addItem(label, value)
        self.color = QComboBox()
        for label, value in [("Any color", None), ("Color", "color"), ("Black & white", "bw")] + [(c.title(), c) for c in ("red", "blue", "green", "yellow", "black", "white", "orange", "purple", "brown", "pink")]:
            self.color.addItem(label, value)
        self.face_only = QCheckBox("Faces")
        self.auto_finish = QCheckBox("Auto-finish to Clips")
        filters = QHBoxLayout()
        self.skip_similar = QCheckBox("Skip similar images")
        for widget in (self.image_type, self.color, self.face_only, self.auto_finish, self.skip_similar):
            filters.addWidget(widget)
        form.addRow("Filters", filters)
        self.min_short = QSpinBox(); self.min_short.setRange(450,4096); self.min_short.setValue(450)
        self.min_long = QSpinBox(); self.min_long.setRange(800,8192); self.min_long.setValue(800)
        self.aspect = QComboBox(); self.aspect.addItems(["any","landscape","portrait","16:9"])
        quality_row=QHBoxLayout()
        for label,control in (("Min short edge",self.min_short),("Min long edge",self.min_long),("Ratio",self.aspect)):
            quality_row.addWidget(QLabel(label));quality_row.addWidget(control)
        form.addRow("Image quality",quality_row)
        self.crop_x=QSpinBox();self.crop_x.setRange(0,100);self.crop_x.setValue(50)
        self.crop_y=QSpinBox();self.crop_y.setRange(0,100)
        self.crop_zoom=QSpinBox();self.crop_zoom.setRange(100,300);self.crop_zoom.setValue(100)
        crop_row=QHBoxLayout()
        for label,control in (("X %",self.crop_x),("Y %",self.crop_y),("Zoom %",self.crop_zoom)):
            crop_row.addWidget(QLabel(label));crop_row.addWidget(control)
        form.addRow("Finish crop",crop_row)
        self.output_label = QLabel()
        self.output_label.setWordWrap(True)
        form.addRow("Project folder", self.output_label)
        actions = QHBoxLayout()
        self.start_button = QPushButton("Search & Download")
        self.start_button.setObjectName("PrimaryButton")
        self.start_button.clicked.connect(self._start)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self._cancel)
        self.retry_button=QPushButton("Retry missing")
        self.retry_button.clicked.connect(self._retry)
        self.open_button = QPushButton("Open folder")
        self.open_button.clicked.connect(self._open)
        gallery=QPushButton("Gallery");gallery.clicked.connect(self._gallery)
        for widget in (self.start_button, self.cancel_button, self.open_button,self.retry_button,gallery):
            actions.addWidget(widget)
        actions.addStretch()
        form.addRow(actions)
        tools = QHBoxLayout()
        self.tool_buttons = []
        for label, mode in [("WebP → JPG", "convert"), ("Collect images", "collect"), ("Finish 16:9", "finish")]:
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, choice=mode: self._start(choice))
            tools.addWidget(button)
            self.tool_buttons.append(button)
        form.addRow("Project images → Clips", tools)
        root.addWidget(panel)
        self.queue = QTableWidget(0, 4)
        self.queue.setHorizontalHeaderLabels(["Search term", "Target", "Saved", "Status"])
        self.queue.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            self.queue.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.queue.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue.setMaximumHeight(180)
        root.addWidget(self.queue)
        progress_line = QHBoxLayout()
        self.progress = QProgressBar()
        self.elapsed = QLabel("00:00")
        progress_line.addWidget(self.progress, 1)
        progress_line.addWidget(self.elapsed)
        root.addLayout(progress_line)
        self.status = QLabel("Ready · Bing strict search")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        root.addWidget(self.log, 1)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self.project_context.projectChanged.connect(self._project_changed)
        self.project_context.projectUpdated.connect(self._project_changed)
        self._project_changed()

    def _project_changed(self, *_args):
        path = self.project_context.root
        previous=self.output_dir
        self.output_dir = Path(path).expanduser().resolve() if path else None
        if previous != self.output_dir:
            self.queue.setRowCount(0)
        self.output_label.setText(str(self.output_dir) if self.output_dir else "Open a project")
        self._controls()

    def _controls(self):
        busy = self.worker is not None
        self.retry_button.setEnabled(bool(self.output_dir) and not busy and self.queue.rowCount()>0)
        for widget in (self.start_button, self.open_button, *self.tool_buttons):
            widget.setEnabled(bool(self.output_dir) and not busy)
        for widget in (self.keywords, self.import_button, self.count, self.workers,
                       self.image_type, self.color, self.face_only, self.auto_finish, self.skip_similar, self.min_short, self.min_long, self.aspect, self.crop_x,self.crop_y,self.crop_zoom):
            widget.setEnabled(not busy)
        self.cancel_button.setEnabled(busy and not self.worker._cancel.is_set())

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import search terms", "", "Text files (*.txt);;All files (*)")
        if path:
            try:
                self.keywords.appendPlainText(Path(path).read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError) as exc:
                QMessageBox.warning(self, "Import failed", str(exc))

    def _gallery(self):
        if not self.output_dir:return
        from project_tools import project_images
        dialog=QDialog(self);dialog.setWindowTitle("Project images");dialog.resize(740,520)
        layout=QVBoxLayout(dialog);files=QListWidget(dialog);files.setIconSize(QSize(120,80));files.setViewMode(QListWidget.ViewMode.IconMode);layout.addWidget(files)
        for path in project_images(self.output_dir)[:500]:
            # QImageReader scaled decode avoids full-resolution gallery allocations.
            from PySide6.QtGui import QImageReader
            reader=QImageReader(str(path));size=reader.size();size.scale(QSize(120,80),Qt.AspectRatioMode.KeepAspectRatio);reader.setScaledSize(size);image=reader.read()
            item=QListWidgetItem(QIcon(QPixmap.fromImage(image)),path.name);item.setData(Qt.ItemDataRole.UserRole,str(path));files.addItem(item)
        files.itemDoubleClicked.connect(lambda item:QDesktopServices.openUrl(QUrl.fromLocalFile(item.data(Qt.ItemDataRole.UserRole))))
        dialog.exec()

    def _retry(self):
        rows=[]
        for row in range(self.queue.rowCount()):
            missing=int(self.queue.item(row,1).text())-int(self.queue.item(row,2).text())
            if missing>0:rows.append(f"{self.queue.item(row,0).text()}, {missing}")
        if rows:
            self.keywords.setPlainText("\n".join(rows))
            self._start()

    def _open(self):
        if self.output_dir and self.output_dir.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output_dir)))

    def _start(self, mode=None):
        # QPushButton.clicked can provide a boolean.
        mode = mode if isinstance(mode, str) else None
        if self.worker is not None or not self.output_dir:
            return
        jobs = []
        try:
            if not mode:
                from project_tools import parse_queue
                jobs = parse_queue(self.keywords.toPlainText(), self.count.value())
            self.output_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            QMessageBox.warning(self, "Image Downloader", str(exc))
            return
        self.queue.setRowCount(len(jobs))
        for row, (term, count) in enumerate(jobs):
            for col, value in enumerate((term, count, 0, "Queued")):
                self.queue.setItem(row, col, QTableWidgetItem(str(value)))
        self.progress.setValue(0)
        self.log.clear()
        self.status.setText("Processing…" if mode else "Searching and downloading…")
        self._started = time.monotonic()
        self._tick()
        self.timer.start()
        self._result = None
        self.worker = _ImageDownloadWorker(jobs, self.output_dir, self.workers.value(),
            self.image_type.currentData(), self.color.currentData(), self.face_only.isChecked(),
            self.auto_finish.isChecked(), mode, self,
            (self.min_short.value(),self.min_long.value(),self.aspect.currentText(),self.skip_similar.isChecked()),
            (self.crop_x.value(),self.crop_y.value(),self.crop_zoom.value()))
        self.worker.log.connect(self.log.appendPlainText)
        self.worker.row_changed.connect(self._row)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.finished_result.connect(self._record)
        self.worker.finished.connect(self._finished)
        self._controls()
        self.worker.start()

    def _row(self, row, saved, state):
        self.queue.item(row, 2).setText(str(saved))
        self.queue.item(row, 3).setText(state)

    def _tick(self):
        elapsed = int(time.monotonic() - self._started)
        self.elapsed.setText(f"{elapsed // 60:02d}:{elapsed % 60:02d}")

    def _cancel(self):
        if self.worker:
            self.worker.cancel()
            self.status.setText("Cancelling active work…")
            self._controls()

    def _record(self, result):
        self._result = result

    def _finished(self):
        self.timer.stop()
        self._tick()
        result = self._result or {}
        state = "Cancelled" if result.get("cancelled") else "Finished"
        if result.get("failed"):
            state += " with errors"
        elif not result.get("mode") and result.get("saved", 0) < result.get("target", 0):
            state += " with partial results"
        details = (f"{result.get('exported', 0)} exported" if result.get("mode") else
                   f"{result.get('saved', 0)}/{result.get('target', 0)} saved · {result.get('exported', 0)} exported")
        self.status.setText(f"{state} · {details} · {result.get('output', '')}")
        self.worker.deleteLater()
        self.worker = None
        self._controls()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            event.ignore()
            return
        super().closeEvent(event)

