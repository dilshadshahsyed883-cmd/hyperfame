"""B-roll batch extraction and local review inside the active project."""
from __future__ import annotations

from hyperfame.core.diagnostic_logs import event as diagnostic_event
import json
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, Signal
from hyperfame.ui.preprocess_preview import review_video
from hyperfame.ui.clip_reviewer_workspace import ClipReviewerWorkspace
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMessageBox, QProgressBar, QPushButton, QSpinBox,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget, QSizePolicy,
)

from hyperfame.modules.b_roll_extractor import FolderQueue, keep_file, recycle_file
from hyperfame.modules.b_roll_extractor.batch import (
    BatchRunner, build_batch, load_batch, local_job, parse_sources, prepare_batch,
)


class _Worker(QThread):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(object)
    log = Signal(str)
    batch_ready = Signal(object)

    def __init__(self, output, options, *, rows=None, count=None, jobs=None, local=None, parent=None):
        super().__init__(parent)
        self.output, self.options = output, options
        self.rows, self.count, self.jobs, self.local = rows, count, jobs, local
        self.runner = BatchRunner(self.log.emit, self.progress.emit)

    def run(self):
        failures = []
        try:
            jobs = self.jobs
            if self.rows is not None:
                total, low, high = self.count
                usable, failures = prepare_batch(self.runner.job, self.rows, total, low, high,
                                                 self.progress.emit)
                for failure in failures:
                    self.log.emit(f"Skipped {failure['keyword']}: {failure['error']}")
                try:
                    batch = build_batch(usable, total, low, high)
                except Exception as exc:
                    self.runner.run([], self.output, failures=failures + [{"error": str(exc)}])
                    raise
                self.batch_ready.emit(batch)
                plan=self.output / ".broll-last-batch.json"
                if not plan.is_symlink():
                    temp=plan.with_suffix(".tmp");temp.write_text(json.dumps(batch,indent=2),encoding="utf-8");temp.replace(plan)
                # Validate generated JSON with the exact same parser as imported batches.
                import tempfile
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "batch.json"
                    path.write_text(json.dumps(batch), encoding="utf-8")
                    jobs = load_batch(path)
            elif self.local is not None:
                source, keyword, start, duration, extra = self.local
                item=local_job(self.runner.job,source,keyword,start,duration)
                for index,(start,end) in enumerate(extra,2):
                    if not 0<=start<end<=item["scan"]["duration_ms"]:
                        raise ValueError("Additional range outside source duration.")
                    item["scan"]["ranges"].append({"start_ms":start,"end_ms":end,"name":f"{keyword} {index}","origin":"manual"})
                jobs=[item]
            self.done.emit(self.runner.run(jobs, self.output, failures=failures, **self.options))
        except InterruptedError:
            self.failed.emit("Cancelled.")
        except Exception as exc:
            self.failed.emit(str(exc))

    def cancel(self):
        self.runner.cancel()


class BRollExtractorWorkspace(QWidget):
    def __init__(self, project_context, parent=None):
        super().__init__(parent)
        self.project_context = project_context
        self.output_dir = None
        self.folder_queue = None
        self.worker = None
        self.batch = None
        self.imported_jobs = None
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)
        self.sources = QTabWidget()
        self.sources.setDocumentMode(True)
        root.addWidget(self.sources, 0)

        online = QWidget()
        form = QVBoxLayout(online)
        form.setContentsMargins(12, 12, 12, 12)
        form.setSpacing(8)
        self.online_page = online

        inputs = QHBoxLayout()
        inputs.setSpacing(10)
        source_column = QVBoxLayout()
        source_column.setSpacing(5)
        source_column.addWidget(QLabel("YouTube URLs"))
        self.links = QTextEdit()
        self.links.setAcceptRichText(False)
        self.links.setPlaceholderText("https://youtu.be/abcdefghijk\nhttps://youtu.be/ABCDEFGHIJK")
        self.links.setFixedHeight(144)
        source_column.addWidget(self.links, 1)
        keyword_column = QVBoxLayout()
        keyword_column.setSpacing(5)
        keyword_column.addWidget(QLabel("Clip keywords"))
        self.keywords = QTextEdit()
        self.keywords.setAcceptRichText(False)
        self.keywords.setPlaceholderText("Stadium footage\nTraining session")
        self.keywords.setFixedHeight(144)
        keyword_column.addWidget(self.keywords, 1)
        inputs.addLayout(source_column, 3)
        inputs.addLayout(keyword_column, 2)
        form.addLayout(inputs)
        hint = QLabel("One authorized video URL per line. Inline alternative: https://youtu.be/abcdefghijk | Stadium footage")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        form.addWidget(hint)
        self.input_status = QLabel("Enter one keyword per URL, or for URLs without an inline keyword.")
        self.input_status.setObjectName("Muted")
        self.input_status.setWordWrap(True)
        form.addWidget(self.input_status)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.total = self._spin(1, 10000, 100)
        self.low = self._spin(2, 6, 2)
        self.high = self._spin(2, 6, 6)
        self.low.setSuffix(" s")
        self.high.setSuffix(" s")
        for title, widget in (("Total clips", self.total), ("Min duration", self.low), ("Max duration", self.high)):
            widget.setMinimumWidth(72)
            row.addWidget(QLabel(title))
            row.addWidget(widget)
            row.addSpacing(8)
        row.addStretch()
        self.batch_label = QLabel("")
        self.batch_label.setObjectName("Muted")
        self.batch_label.setWordWrap(True)
        row.addWidget(self.batch_label)
        form.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.import_txt = QPushButton("Import TXT")
        self.import_txt.clicked.connect(self._import_txt)
        self.import_json = QPushButton("Import Batch JSON")
        self.import_json.clicked.connect(self._import_json)
        self.resume_plan = QPushButton("Load last batch")
        self.resume_plan.clicked.connect(self._load_last_batch)
        self.save_json = QPushButton("Save Batch JSON")
        self.save_json.setEnabled(False)
        self.save_json.clicked.connect(self._save_json)
        self.clear_batch = QPushButton("Clear")
        self.clear_batch.clicked.connect(self._clear)
        # Last-batch recovery and JSON export remain available internally; the
        # automatic project-local batch file is the normal workflow.
        for button in (self.import_txt, self.import_json):
            row.addWidget(button)
        row.addStretch()
        row.addWidget(self.clear_batch)
        form.addLayout(row)
        self.sources.addTab(online, "YouTube Batch")

        self.reviewer = ClipReviewerWorkspace(project_context, self)
        self.sources.addTab(self.reviewer, "Local Video")

        local = QWidget()
        form = QFormLayout(local)
        self.folder_label = QLabel("No source folder selected")
        browse = QPushButton("Choose folder")
        browse.clicked.connect(self._choose_folder)
        self.scan = QPushButton("Scan videos")
        self.scan.clicked.connect(self._scan)
        row = QHBoxLayout()
        row.addWidget(self.folder_label, 1)
        row.addWidget(browse)
        row.addWidget(self.scan)
        form.addRow("Source folder", row)
        self.files = QListWidget()
        self.files.setMinimumHeight(110)
        form.addRow("Video files", self.files)
        self.keyword = QLineEdit("B-roll")
        form.addRow("Clip name", self.keyword)
        self.start = self._spin(0, 86400000, 0)
        self.start.setSuffix(" ms")
        self.duration = self._spin(250, 3600000, 3000)
        self.duration.setSuffix(" ms")
        row = QHBoxLayout()
        row.addWidget(self.start)
        row.addWidget(QLabel("Duration"))
        row.addWidget(self.duration)
        form.addRow("Start time", row)
        self.extra_ranges=QTextEdit()
        self.extra_ranges.setMaximumHeight(65)
        self.extra_ranges.setPlaceholderText("Optional extra start,end ranges in milliseconds; one per line")
        form.addRow("Additional ranges",self.extra_ranges)
        review=QHBoxLayout()
        preview=QPushButton("Preview selected video")
        preview.clicked.connect(self._review_video)
        next_video=QPushButton("Next video")
        next_video.clicked.connect(lambda: self.files.setCurrentRow((self.files.currentRow()+1)%self.files.count()) if self.files.count() else None)
        review.addWidget(preview);review.addWidget(next_video)
        form.addRow("",review)
        self.keep = QPushButton("Keep selected file")
        self.keep.clicked.connect(self._keep)
        self.recycle = QPushButton("Move selected to Recycle Bin")
        self.recycle.clicked.connect(self._recycle)
        row = QHBoxLayout()
        row.addWidget(self.keep)
        row.addWidget(self.recycle)
        form.addRow("", row)
        self.sources.addTab(local, "Manual ranges")
        self.sources.setTabVisible(self.sources.indexOf(local), False)

        panel = self.extraction_panel = QFrame()
        panel.setObjectName("Panel")
        form = QFormLayout(panel)
        self.output_label = QLabel()
        self.output_label.setWordWrap(True)
        form.setContentsMargins(12, 10, 12, 10)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.addRow("Project output", self.output_label)
        self.cut = QComboBox()
        self.cut.addItems(["fast", "accurate", "smart"])
        self.encoder = QComboBox()
        self.encoder.addItems(["auto", "cpu"])
        self.resolution = QComboBox()
        self.resolution.addItems(["480", "720", "1080", "1440", "2160"])
        self.resolution.setCurrentText("1080")
        self.parallel = self._spin(1, 6, 1)
        self.retries = self._spin(0, 3, 1)
        self.audio = QCheckBox("Audio")
        self.cache = QCheckBox("Reuse cache")
        self.cache.setChecked(True)
        row = QHBoxLayout()
        row.setSpacing(8)
        # Keep Cut as the only visible extraction setting. The remaining
        # controls retain their backend widgets and fixed defaults.
        self.cut.setCurrentText("fast")
        self.encoder.setCurrentText("auto")
        self.resolution.setCurrentText("1080")
        self.parallel.setValue(1)
        self.retries.setValue(1)
        self.cache.setChecked(True)
        self.cut.setMinimumWidth(88)
        row.addWidget(QLabel("Cut"))
        row.addWidget(self.cut)
        row.addWidget(self.audio)
        row.addStretch()
        form.addRow("Extraction", row)
        self.extract = QPushButton("Start Extraction")
        self.extract.setObjectName("PrimaryButton")
        self.extract.clicked.connect(self._extract)
        self.pause = QPushButton("Pause after source")
        self.pause.setCheckable(True)
        self.pause.toggled.connect(self._pause)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self._cancel)
        row = QHBoxLayout()
        row.addWidget(self.extract)
        row.addWidget(self.pause)
        row.addWidget(self.cancel)
        row.addStretch(1)
        form.addRow("", row)
        root.addWidget(panel)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        root.addWidget(self.progress)
        self.status = QLabel("Ready")
        self.status.setObjectName("Muted")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(90)
        self.log.setPlaceholderText("Extraction activity will appear here.")
        root.addWidget(self.log, 1)
        self.links.textChanged.connect(self._validate_inputs)
        self.keywords.textChanged.connect(self._validate_inputs)
        self.reviewer.exportActiveChanged.connect(self._review_export_changed)
        self.sources.currentChanged.connect(self._update_controls)
        self.project_context.projectChanged.connect(self._project_changed)
        self.project_context.projectUpdated.connect(self._project_changed)
        self._project_changed()

    @staticmethod
    def _spin(low, high, value):
        widget = QSpinBox()
        widget.setRange(low, high)
        widget.setValue(value)
        return widget

    def _project_changed(self, *_args):
        root = self.project_context.root
        self.output_dir = Path(root).resolve() if root else None
        self.output_label.setText(str(self.output_dir) if self.output_dir else "Open a project first")
        self._update_controls()

    def _review_export_changed(self, active):
        for index in (0, 2):
            self.sources.setTabEnabled(index, not active)
        self.progress.setRange(0, 0 if active else 100)

    def _validate_inputs(self):
        if self.imported_jobs:
            self.input_status.setText("Imported batch plan.")
            return
        links = self.links.toPlainText()
        if not links.strip():
            self.input_status.setText("Enter one keyword per URL, or for URLs without an inline keyword.")
            return
        try:
            rows = parse_sources(links, self.keywords.toPlainText())
            self.input_status.setText(f"{len(rows)} valid source(s) · keywords matched")
        except ValueError as exc:
            self.input_status.setText(str(exc))

    def _update_controls(self, *_args):
        online = self.sources.currentWidget() is self.online_page
        if online:
            self.sources.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.sources.setMaximumHeight(self.online_page.sizeHint().height() + self.sources.tabBar().sizeHint().height() + 12)
        else:
            self.sources.setMaximumHeight(16777215)
            self.sources.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.layout().setStretchFactor(self.sources, 0 if online else 3)
        busy = self.worker is not None
        reviewing = self.sources.currentWidget() is self.reviewer
        self.extraction_panel.setVisible(not reviewing)
        self.progress.setVisible(not reviewing)
        self.status.setVisible(not reviewing)
        self.log.setVisible(not reviewing)
        self.extract.setEnabled(not busy and bool(self.output_dir))
        self.extract.setText("Start Extraction" if self.sources.currentIndex() == 0 else "Extract selected segment")
        self.sources.setEnabled(not busy)
        for widget in (self.cut, self.encoder, self.resolution, self.parallel, self.retries, self.audio, self.cache):
            widget.setEnabled(not busy)
        self.pause.setEnabled(busy and self.sources.currentIndex() == 0)
        self.cancel.setEnabled(busy)

    def _import_txt(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Import sources", "", "Text files (*.txt)")
        if filename:
            try:
                text = Path(filename).read_text(encoding="utf-8-sig")
                self._clear()
                self.links.setPlainText(text)
            except Exception as exc:
                self.status.setText(str(exc))

    def _load_last_batch(self):
        if not self.output_dir:return
        path=self.output_dir / ".broll-last-batch.json"
        if not path.is_file():self.status.setText("No saved batch plan.");return
        try:
            jobs=load_batch(path);batch=json.loads(path.read_text(encoding="utf-8"));self._clear();self.imported_jobs=jobs;self._batch_ready(batch);self.links.setReadOnly(True);self.keywords.setReadOnly(True)
        except Exception as exc:self.status.setText(str(exc))

    def _import_json(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Import batch", "", "JSON files (*.json)")
        if filename:
            try:
                jobs = load_batch(filename)
                batch = json.loads(Path(filename).read_text(encoding="utf-8-sig"))
                self._clear()
                self.imported_jobs = jobs
                self._batch_ready(batch)
                self.batch_label.setText(f"Imported {len(jobs)} sources. Clear to enter new URLs.")
                self.links.setReadOnly(True)
                self.keywords.setReadOnly(True)
            except Exception as exc:
                self.status.setText(str(exc))

    def _clear(self):
        self.imported_jobs = self.batch = None
        self.links.setReadOnly(False)
        self.keywords.setReadOnly(False)
        self.links.clear()
        self.keywords.clear()
        self.batch_label.clear()
        self.save_json.setEnabled(False)
        self._validate_inputs()

    def _batch_ready(self, batch):
        self.batch = batch
        self._validate_inputs()
        self.save_json.setEnabled(True)
        self.log.append("Batch ranges generated and saved automatically for reuse.")
        self.batch_label.setText(f"{len(batch['videos'])} sources • {sum(len(v['segments']) for v in batch['videos'])} clips")

    def _save_json(self):
        if self.batch:
            filename, _ = QFileDialog.getSaveFileName(self, "Save batch", "broll_batch.json", "JSON files (*.json)")
            if filename:
                try:
                    Path(filename).write_text(json.dumps(self.batch, indent=2), encoding="utf-8")
                except OSError as exc:
                    self.status.setText(str(exc))

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose B-roll folder")
        if folder:
            self.folder_queue = FolderQueue(folder)
            self.folder_label.setText(folder)
            self._scan()

    def _scan(self):
        queue = self.folder_queue
        if queue is None:
            return
        try:
            queue.scan()
            self.status.setText("Checking that videos are stable…")
            QTimer.singleShot(2100, lambda: self._finish_scan(queue))
        except OSError as exc:
            self.status.setText(str(exc))

    def _finish_scan(self, queue):
        if self.folder_queue is not queue or self.worker is not None:
            return
        try:
            selected = self._selected()
            self.files.clear()
            for path in queue.scan():
                self.files.addItem(str(path))
                if selected == path:
                    self.files.setCurrentRow(self.files.count()-1)
            self.status.setText(f"{self.files.count()} stable videos found.")
        except OSError as exc:
            self.status.setText(str(exc))

    def _review_video(self):
        path=self._selected()
        if path:
            result=review_video(self,path)
            if result:
                self.start.setValue(result[0]);self.duration.setValue(result[1]-result[0])

    def _selected(self):
        item = self.files.currentItem()
        return Path(item.text()) if item else None

    def _extract(self):
        if self.worker or self.reviewer.segment_worker or self.sources.currentWidget() is self.reviewer or not self.output_dir:
            return
        try:
            if self.sources.currentIndex() == 0:
                rows = None if self.imported_jobs else parse_sources(self.links.toPlainText(), self.keywords.toPlainText())
                if rows and not len(rows) <= self.total.value() <= 10000:
                    raise ValueError("Request at least one clip per source.")
                if rows and self.low.value() > self.high.value():
                    raise ValueError("Minimum duration cannot exceed maximum.")
                if QMessageBox.question(self, "Authorized media",
                        "Extract only videos you own or have permission to use. Continue?") != QMessageBox.StandardButton.Yes:
                    return
                args = dict(rows=rows, count=(self.total.value(), self.low.value(), self.high.value()), jobs=self.imported_jobs)
            else:
                source = self._selected()
                if not source:
                    raise ValueError("Select a local video first.")
                extra=[]
                for line in self.extra_ranges.toPlainText().splitlines():
                    if line.strip():
                        a,b=map(int,line.split(","));extra.append((a,b))
                args = dict(local=(source, self.keyword.text(), self.start.value(), self.duration.value(),extra))
        except Exception as exc:
            self.status.setText(str(exc))
            return
        options = dict(cut_mode=self.cut.currentText(), include_audio=self.audio.isChecked(),
                       parallel=self.parallel.value(), retries=self.retries.value(),
                       max_height=int(self.resolution.currentText()), cache=self.cache.isChecked(),
                       encoder=self.encoder.currentText())
        self.log.clear()
        self.progress.setValue(0)
        self.worker = _Worker(self.output_dir, options, parent=self, **args)
        self.worker.progress.connect(self._progress)
        self.worker.log.connect(self.log.append)
        self.worker.batch_ready.connect(self._batch_ready)
        self.worker.done.connect(self._done)
        self.worker.failed.connect(self.status.setText)
        self.worker.failed.connect(lambda message: diagnostic_event("preprocess.b-roll-extractor", "%s", message, level=40))
        self.worker.finished.connect(self._finished)
        self._update_controls()
        self.worker.start()

    def _progress(self, event):
        total = event.get("batch_total", event.get("total", 0))
        done = event.get("batch_done", event.get("done", 0))
        if total and ("done" in event or "batch_done" in event):
            self.progress.setValue(round(100 * min(done, total) / total))
        if event.get("stage") == "Network":
            self.status.setText(f"Downloading • {event.get('network_mbps', 0):.2f} MB/s")
        else:
            prefix = f"Source {event['source']}/{event['sources']} • " if "source" in event else ""
            self.status.setText(f"{prefix}{event.get('stage', 'Extracting')} • {done}/{total}")

    def _pause(self, checked):
        if self.worker:
            self.worker.runner.pause(checked)
        self.pause.setText("Resume Queue" if checked else "Pause after source")

    def _cancel(self):
        if self.worker:
            self.worker.cancel()
            self.status.setText("Cancelling…")

    def _done(self, payload):
        report, path = payload
        diagnostic_event("preprocess.b-roll-extractor", "Extraction result: %s", report.get("status"))
        self.status.setText(f"{report['status'].title()} • {report['completed']}/{report['requested']} clips")
        self.log.append(f"Report: {path}")

    def _finished(self):
        worker = self.worker
        self.worker = None
        self.pause.setChecked(False)
        self._update_controls()
        if worker:
            worker.deleteLater()

    def _keep(self):
        source = self._selected()
        if source:
            try:
                target = keep_file(source)
                self.status.setText(f"Moved to Kept: {target.name}")
                self._scan()
            except Exception as exc:
                self.status.setText(str(exc))

    def _recycle(self):
        source = self._selected()
        if source and QMessageBox.question(self, "Recycle video", f"Move {source.name} to the Recycle Bin?") == QMessageBox.StandardButton.Yes:
            try:
                recycle_file(source)
                self._scan()
            except Exception as exc:
                self.status.setText(str(exc))
