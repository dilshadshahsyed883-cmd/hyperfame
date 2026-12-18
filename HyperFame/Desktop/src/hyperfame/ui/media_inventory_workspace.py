"""Project-folder media inventory and export report."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from hyperfame.core.media_library import scan_media_folder
from hyperfame.ui.components import Panel, SectionHeading, muted


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _format_size(value: int) -> str:
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"


def _format_duration(value: float | None) -> str:
    if value is None:
        return "—"
    seconds = max(0, int(value))
    return f"{seconds // 3600:02}:{(seconds % 3600) // 60:02}:{seconds % 60:02}"


class _InventoryWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, folder: str, project_document: dict | None) -> None:
        super().__init__()
        self.folder = folder
        self.project_document = project_document or {}

    def run(self) -> None:
        try:
            root = Path(self.folder).expanduser().resolve()
            assets = scan_media_folder(root, probe_metadata=True)
            document_text = json.dumps(self.project_document, ensure_ascii=False, default=str).casefold()
            hashes: dict[str, list[int]] = defaultdict(list)
            rows = []
            for index, asset in enumerate(assets):
                try:
                    file_hash = _sha256(asset.path)
                    if file_hash:
                        hashes[file_hash].append(index)
                except OSError:
                    file_hash = ""
                normalized_path = str(Path(asset.path).resolve()).replace("\\", "/").casefold()
                referenced = normalized_path in document_text or asset.filename.casefold() in document_text
                row = asset.to_dict()
                row["status"] = "Referenced" if referenced else "Not referenced"
                row["sha256"] = file_hash
                row["duplicate"] = False
                rows.append(row)
            for indices in hashes.values():
                if len(indices) > 1:
                    for index in indices:
                        rows[index]["duplicate"] = True
            self.completed.emit({
                "folder": str(root),
                "rows": rows,
                "total_bytes": sum(int(row["size_bytes"]) for row in rows),
            })
        except Exception as exc:
            self.failed.emit(str(exc))


class MediaInventoryWorkspace(QWidget):
    """Scans the active project folder and presents a filterable media report."""

    HEADERS = ["File", "Type", "Format", "Size", "Duration", "Resolution", "FPS", "Usage", "Duplicate"]

    def __init__(self, project_context, parent=None) -> None:
        super().__init__(parent)
        self.project_context = project_context
        self._report: dict | None = None
        self._worker: _InventoryWorker | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        panel = Panel()
        panel.layout_box.addWidget(SectionHeading(
            "Media Inventory Report",
            "Scan every supported media file inside the selected project folder.",
        ))
        folder_row = QHBoxLayout()
        self.folder_input = QLineEdit()
        self.folder_input.setPlaceholderText("Active project folder")
        self.folder_input.setReadOnly(True)
        browse = QPushButton("Choose Folder")
        browse.clicked.connect(self._choose_folder)
        self.scan_button = QPushButton("Scan Media")
        self.scan_button.setObjectName("PrimaryButton")
        self.scan_button.clicked.connect(self.scan)
        folder_row.addWidget(self.folder_input, 1)
        folder_row.addWidget(browse)
        folder_row.addWidget(self.scan_button)
        panel.layout_box.addLayout(folder_row)

        metrics = QHBoxLayout()
        self.summary = QLabel("No report generated")
        self.summary.setWordWrap(True)
        metrics.addWidget(self.summary, 1)
        self.export_csv_button = QPushButton("Export CSV")
        self.export_json_button = QPushButton("Export JSON")
        self.export_csv_button.clicked.connect(lambda: self._export("csv"))
        self.export_json_button.clicked.connect(lambda: self._export("json"))
        self.export_csv_button.setEnabled(False)
        self.export_json_button.setEnabled(False)
        metrics.addWidget(self.export_csv_button)
        metrics.addWidget(self.export_json_button)
        panel.layout_box.addLayout(metrics)
        root.addWidget(panel)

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

    def _project_changed(self, *_args) -> None:
        root = self.project_context.root
        self.folder_input.setText(str(root) if root else "")
        self._report = None
        self.table.setRowCount(0)
        self.summary.setText("Select or open a project, then scan its folder.")
        self.export_csv_button.setEnabled(False)
        self.export_json_button.setEnabled(False)

    def _choose_folder(self) -> None:
        current = self.folder_input.text().strip()
        folder = QFileDialog.getExistingDirectory(self, "Select media folder", current or str(Path.home()))
        if folder:
            self.folder_input.setText(folder)
            self._report = None
            self.export_csv_button.setEnabled(False)
            self.export_json_button.setEnabled(False)

    def scan(self) -> None:
        folder = self.folder_input.text().strip()
        if not folder or not Path(folder).is_dir():
            QMessageBox.information(self, "Media Inventory", "Open a project or choose an existing folder first.")
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self.scan_button.setEnabled(False)
        self.status.setText("Scanning media and calculating duplicate hashes…")
        self._worker = _InventoryWorker(folder, self.project_context.document)
        self._worker.completed.connect(self._show_report)
        self._worker.failed.connect(self._scan_failed)
        self._worker.finished.connect(lambda: self.scan_button.setEnabled(True))
        self._worker.start()

    def _scan_failed(self, message: str) -> None:
        self.status.setText("Scan failed")
        QMessageBox.warning(self, "Media Inventory", message)

    def _show_report(self, report: dict) -> None:
        self._report = report
        rows = report["rows"]
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            resolution = (
                f'{row["width"]} × {row["height"]}'
                if row.get("width") and row.get("height") else "—"
            )
            values = [
                row["relative_path"], row["media_type"].title(), row["extension"],
                _format_size(int(row["size_bytes"])), _format_duration(row.get("duration")),
                resolution, f'{row["frame_rate"]:.3g}' if row.get("frame_rate") else "—",
                row["status"], "Yes" if row["duplicate"] else "No",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column in (3, 6):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row_index, column, item)
        self.table.setSortingEnabled(True)
        videos = sum(row["media_type"] == "video" for row in rows)
        images = sum(row["media_type"] == "image" for row in rows)
        audio = sum(row["media_type"] == "audio" for row in rows)
        duplicates = sum(row["duplicate"] for row in rows)
        referenced = sum(row["status"] == "Referenced" for row in rows)
        self.summary.setText(
            f'{len(rows)} files  ·  {videos} videos  ·  {images} images  ·  {audio} audio'
            f'  ·  {_format_size(report["total_bytes"])}  ·  {referenced} referenced'
            f'  ·  {duplicates} duplicate entries'
        )
        self.status.setText(f'Report ready · {report["folder"]}')
        self.export_csv_button.setEnabled(True)
        self.export_json_button.setEnabled(True)

    def _export(self, kind: str) -> None:
        if not self._report:
            return
        suffix = kind
        filename = f"media-inventory.{suffix}"
        path, _ = QFileDialog.getSaveFileName(
            self, f"Export {kind.upper()} report", str(Path(self._report["folder"]) / filename),
            "CSV files (*.csv)" if kind == "csv" else "JSON files (*.json)",
        )
        if not path:
            return
        try:
            if kind == "json":
                payload = dict(self._report)
                Path(path).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            else:
                with open(path, "w", newline="", encoding="utf-8-sig") as stream:
                    writer = csv.DictWriter(stream, fieldnames=list(self._report["rows"][0].keys()) if self._report["rows"] else [
                        "asset_id", "path", "relative_path", "filename", "media_type", "extension",
                        "size_bytes", "duration", "width", "height", "frame_rate", "has_audio",
                        "has_video", "status", "sha256", "duplicate",
                    ])
                    writer.writeheader()
                    writer.writerows(self._report["rows"])
            self.status.setText(f"Exported report · {path}")
        except OSError as exc:
            QMessageBox.warning(self, "Export Report", str(exc))
