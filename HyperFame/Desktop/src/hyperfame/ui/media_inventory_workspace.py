"""Project media catalogue designed for Timeline JSON authoring."""
from __future__ import annotations

import copy
import csv
import json
import os
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QComboBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from hyperfame.core.diagnostic_logs import event as diagnostic_event
from hyperfame.core.timeline_inventory import CATEGORIES, build_timeline_inventory, register_timeline_inventory
from hyperfame.ui.components import Panel, SectionHeading

LABELS = {key: key.replace("_", " ").title() for key in CATEGORIES}
LABELS.update(clips="B-roll Clips", narration_segments="Narration Segments")


class _InventoryWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, folder, document, parent=None):
        super().__init__(parent)
        self.folder, self.document = folder, copy.deepcopy(document)
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            self.completed.emit(build_timeline_inventory(
                self.folder, self.document, cancel_event=self.cancel_event,
                progress=lambda e: self.progress.emit(f"Scanning media · {e['done']} files")))
        except InterruptedError:
            self.failed.emit("Scan cancelled.")
        except Exception as exc:
            self.failed.emit(str(exc))


class _NumericItem(QTableWidgetItem):
    def __lt__(self, other):
        a, b = self.data(Qt.ItemDataRole.UserRole), other.data(Qt.ItemDataRole.UserRole)
        return a < b if isinstance(a, (int, float)) and isinstance(b, (int, float)) else super().__lt__(other)


class MediaInventoryWorkspace(QWidget):
    HEADERS = ["File", "Category", "Duration (s)", "Resolution", "FPS", "Audio", "Timeline uses"]

    def __init__(self, project_context, parent=None):
        super().__init__(parent)
        self.project_context = project_context
        self._report = None
        self._registrations = []
        self._worker = None
        self._scan_document = None
        self._scan_root = None
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        panel = Panel()
        panel.layout_box.addWidget(SectionHeading("Media Inventory", "Timeline JSON media catalogue"))
        row = QHBoxLayout()
        self.folder_input = QLineEdit()
        self.folder_input.setPlaceholderText("Active project folder")
        self.folder_input.setReadOnly(True)
        row.addWidget(self.folder_input, 1)
        self.scan_button = QPushButton("Scan Media")
        self.scan_button.setObjectName("PrimaryButton")
        self.scan_button.clicked.connect(self.scan)
        row.addWidget(self.scan_button)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(lambda: self._worker.cancel() if self._worker else None)
        row.addWidget(self.cancel_button)
        panel.layout_box.addLayout(row)
        row = QHBoxLayout()
        self.summary = QLabel("No inventory generated")
        self.summary.setWordWrap(True)
        row.addWidget(self.summary, 1)
        self.export_csv_button = QPushButton("Export CSV")
        self.export_json_button = QPushButton("Register & Export JSON")
        self.export_json_button.setToolTip("Register the scanned media in the active project, then export its actual asset IDs.")
        self.export_csv_button.setToolTip("Export a spreadsheet of the editing catalogue.")
        for button, kind in ((self.export_csv_button, "csv"), (self.export_json_button, "json")):
            button.setEnabled(False)
            button.clicked.connect(lambda _checked=False, k=kind: self._export(k))
            row.addWidget(button)
        panel.layout_box.addLayout(row)
        root.addWidget(panel)

        row = QHBoxLayout()
        self.category = QComboBox()
        self.category.addItem("All media", "")
        for key, label in LABELS.items():
            self.category.addItem(label, key)
        self.category.currentIndexChanged.connect(self._filter)
        row.addWidget(self.category)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search filename or category…")
        self.search.textChanged.connect(self._filter)
        row.addWidget(self.search, 1)
        root.addLayout(row)
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSortingEnabled(True)
        root.addWidget(self.table, 1)
        self.status = QLabel("Ready")
        self.status.setObjectName("Muted")
        root.addWidget(self.status)

        self.project_context.projectChanged.connect(self._project_changed)
        self.project_context.projectUpdated.connect(self._project_changed)
        self._project_changed()

    def _project_changed(self, *_args):
        folder = self.project_context.root
        self.folder_input.setText(str(folder) if folder else "")
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
        self._report = None
        self._registrations = []
        self.table.setRowCount(0)
        self.summary.setText("Open a project and scan its media.")
        self.export_csv_button.setEnabled(False)
        self.export_json_button.setEnabled(False)

    def scan(self):
        root = self.project_context.root
        if not root or not Path(root).is_dir():
            self.status.setText("Open a project first.")
            return
        if self._worker is not None:
            return
        self._project_changed()
        self._scan_root = Path(root).resolve()
        self._scan_document = copy.deepcopy(self.project_context.document)
        self.scan_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.status.setText("Scanning editing media…")
        self._worker = _InventoryWorker(self._scan_root, self._scan_document, self)
        self._worker.progress.connect(self.status.setText)
        self._worker.completed.connect(self._show_report)
        self._worker.failed.connect(self._scan_failed)
        self._worker.finished.connect(self._finished)
        self._worker.start()

    def _finished(self):
        self.scan_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        if self._worker:
            self._worker.deleteLater()
        self._worker = None

    def _filter(self, *_args):
        value = self.search.text().casefold()
        category = self.category.currentData()
        for index in range(self.table.rowCount()):
            item = self.table.item(index, 1)
            match = not category or (item and item.data(Qt.ItemDataRole.UserRole) == category)
            match = match and any(value in self.table.item(index, col).text().casefold()
                                  for col in range(self.table.columnCount()) if self.table.item(index, col))
            self.table.setRowHidden(index, not match)

    def _scan_failed(self, message):
        self.status.setText(message)
        if message != "Scan cancelled.":
            diagnostic_event("preprocess.media-inventory", "%s", message, level=40)

    def _show_report(self, result):
        if (not self.project_context.root or Path(self.project_context.root).resolve() != self._scan_root
                or self._scan_document != self.project_context.document):
            self.status.setText("Project changed; scan again.")
            return
        self._report, self._registrations = result
        entries = self._report["categories"]
        rows = [(category, row) for category, group in entries.items() for row in group]
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for i, (category, row) in enumerate(rows):
            duration = row.get("duration")
            fps = row.get("fps")
            resolution = f'{row["width"]} × {row["height"]}' if row.get("width") and row.get("height") else "—"
            values = [row["relative_path"], LABELS[category], f"{duration:.3f}" if duration is not None else "—",
                      resolution, f"{fps:.3f}" if fps else "—", "Yes" if row["has_audio"] else "No", str(row["usage_count"])]
            numeric = {2: duration if duration is not None else -1, 4: fps or -1, 6: row["usage_count"]}
            for col, value in enumerate(values):
                item = _NumericItem(value) if col in numeric else QTableWidgetItem(value)
                if col in numeric:
                    item.setData(Qt.ItemDataRole.UserRole, numeric[col])
                if col == 1:
                    item.setData(Qt.ItemDataRole.UserRole, category)
                self.table.setItem(i, col, item)
        self.table.setSortingEnabled(True)
        self._filter()
        self.summary.setText("  ·  ".join([f"{len(rows)} assets"] + [
            f"{len(group)} {LABELS[key]}" for key, group in entries.items() if group]))
        self.status.setText("Inventory ready for JSON export.")
        self.export_csv_button.setEnabled(bool(rows))
        self.export_json_button.setEnabled(bool(rows))

    def _export(self, kind):
        if not self._report or not self._scan_root:
            return
        if (not self.project_context.root or Path(self.project_context.root).resolve() != self._scan_root
                or self.project_context.document != self._scan_document):
            self.status.setText("Project changed; scan again.")
            return
        report, registrations = self._report, self._registrations
        path = self._scan_root / f"media-inventory.{kind}"
        temporary = path.with_suffix(path.suffix + ".tmp")
        try:
            if temporary.is_symlink() or path.is_symlink():
                raise ValueError("Unsafe inventory export location.")
            if kind == "json":
                updated = register_timeline_inventory(self._scan_root, self.project_context.document, registrations)
                temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
                if updated != self.project_context.document:
                    self.project_context.replace_document_undoable(updated, "Register Timeline Inventory Media")
                self._scan_document = copy.deepcopy(self.project_context.document)
                self._show_report((report, registrations))
            else:
                fields = ["category", "asset_id", "filename", "relative_path", "media_type", "duration",
                          "width", "height", "aspect_ratio", "fps", "has_audio", "keyword", "usage_count"]
                with temporary.open("w", newline="", encoding="utf-8-sig") as stream:
                    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
                    writer.writeheader()
                    for category, entries in report["categories"].items():
                        writer.writerows({"category": category, **entry} for entry in entries)
            os.replace(temporary, path)
            self.status.setText(f"Exported · {path.name}")
        except (OSError, ValueError, RuntimeError) as exc:
            if not temporary.is_symlink():
                temporary.unlink(missing_ok=True)
            self.status.setText(f"Export failed: {exc}")
