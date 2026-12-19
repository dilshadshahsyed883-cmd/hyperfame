"""Live diagnostics viewer backed by the existing rotating runtime log."""
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from hyperfame.core.diagnostic_logs import MAX_EVENTS, filter_events, log_files, log_signature, read_events
from hyperfame.core.settings import application_data_dir
from hyperfame.ui.components import page_header


class LogsPage(QWidget):
    def __init__(self, parent=None, log_dir=None):
        super().__init__(parent)
        self.folder = Path(log_dir) if log_dir is not None else application_data_dir() / "logs"
        self.events = []
        self.filtered = []
        self.signature = None
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.addWidget(page_header("Logs & Diagnostics", "Live application and engine diagnostics"))
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search logs…")
        self.search.setClearButtonEnabled(True)
        self.source = QComboBox()
        self.source.addItem("All sources", "")
        self.level = QComboBox()
        self.level.addItem("All levels", "")
        for level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            self.level.addItem(level.title(), level)
        self.period = QComboBox()
        for label, value in (("All time", ""), ("Last hour", "hour"), ("Today", "today")):
            self.period.addItem(label, value)
        self.reset = QPushButton("Reset filters")
        filters.addWidget(self.search, 1)
        for control in (self.source, self.level, self.period, self.reset):
            filters.addWidget(control)
        root.addLayout(filters)
        actions = QHBoxLayout()
        self.count = QLabel()
        actions.addWidget(self.count, 1)
        self.pause = QPushButton("Pause live")
        self.pause.setCheckable(True)
        self.refresh = QPushButton("Refresh")
        self.copy = QPushButton("Copy")
        self.export = QPushButton("Export filtered")
        for control in (self.pause, self.refresh, self.copy, self.export):
            actions.addWidget(control)
        root.addLayout(actions)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.output.setPlaceholderText("Waiting for application events…")
        self.output.setStyleSheet("QPlainTextEdit { font-family: Consolas, monospace; font-size: 10pt; }")
        root.addWidget(self.output, 1)
        self.search.textChanged.connect(self.apply_filters)
        self.source.currentIndexChanged.connect(self.apply_filters)
        self.level.currentIndexChanged.connect(self.apply_filters)
        self.period.currentIndexChanged.connect(self.apply_filters)
        self.reset.clicked.connect(self.reset_filters)
        self.pause.toggled.connect(self.toggle_live)
        self.refresh.clicked.connect(lambda: self.reload(force=True))
        self.copy.clicked.connect(self.copy_logs)
        self.export.clicked.connect(self.export_logs)
        self.timer = QTimer(self)
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self.reload)
        self.reload(force=True)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.pause.isChecked():
            self.reload()
            self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def toggle_live(self, paused):
        self.pause.setText("Resume live" if paused else "Pause live")
        if paused:
            self.timer.stop()
        else:
            self.reload(force=True)
            if self.isVisible():
                self.timer.start()
        self.apply_filters()

    def reload(self, force=False):
        signature = log_signature(self.folder)
        if force or signature != self.signature:
            self.signature = signature
            self.events = read_events(self.folder)
            selected = self.source.currentData()
            self.source.blockSignals(True)
            self.source.clear()
            self.source.addItem("All sources", "")
            for source in sorted({event.source for event in self.events}):
                self.source.addItem(source.removeprefix("hyperfame.") if source != "hyperfame" else "Application", source)
            self.source.setCurrentIndex(max(0, self.source.findData(selected)))
            self.source.blockSignals(False)
            self.apply_filters()
        elif self.period.currentData():
            self.apply_filters()

    def apply_filters(self, *_args):
        now = datetime.now()
        period = self.period.currentData()
        since = now - timedelta(hours=1) if period == "hour" else now.replace(hour=0, minute=0, second=0, microsecond=0) if period == "today" else None
        rows = filter_events(self.events, source=self.source.currentData(), level=self.level.currentData(),
                             query=self.search.text(), since=since)
        text = "\n".join(row.text() for row in rows)
        if rows != self.filtered or self.output.toPlainText() != text:
            bar = self.output.verticalScrollBar()
            at_bottom = bar.value() >= bar.maximum() - 2
            old_scroll = bar.value()
            self.output.setPlainText(text)
            bar.setValue(bar.maximum() if at_bottom else old_scroll)
        self.filtered = rows
        self.count.setText(f"{'Paused' if self.pause.isChecked() else 'Live'} · {len(rows):,} / {len(self.events):,} events (latest {MAX_EVENTS:,})")
        self.copy.setEnabled(bool(rows))
        self.export.setEnabled(bool(rows))

    def reset_filters(self):
        self.search.clear()
        self.source.setCurrentIndex(0)
        self.level.setCurrentIndex(0)
        self.period.setCurrentIndex(0)

    def copy_logs(self):
        cursor = self.output.textCursor()
        QApplication.clipboard().setText(cursor.selectedText().replace("\u2029", "\n") if cursor.hasSelection() else self.output.toPlainText())

    def export_logs(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export filtered logs", "hyperfame-logs.txt", "Text files (*.txt);;All files (*)")
        if path:
            try:
                target = Path(path)
                if target.resolve() in {file.resolve() for file in log_files(self.folder)}:
                    raise OSError("Choose a separate export file; the active log files are protected.")
                target.write_text(self.output.toPlainText() + "\n", encoding="utf-8")
            except OSError as exc:
                QMessageBox.warning(self, "Export logs", str(exc))
