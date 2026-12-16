"""Compact shared render-job monitor used by the unified export workspace."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)


class RenderJobsPanel(QWidget):
    cancelRequested = Signal(str)

    def __init__(self, job_store, parent=None) -> None:
        super().__init__(parent)
        self.job_store = job_store
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("Unified Render Queue")
        title.setStyleSheet("font-size: 15px; font-weight: 700;")
        header.addWidget(title)
        header.addStretch(1)
        self.summary = QLabel("No render jobs yet.")
        self.summary.setObjectName("Muted")
        header.addWidget(self.summary)
        self.cancel_button = QPushButton("Cancel Selected")
        self.cancel_button.clicked.connect(self._cancel_selected)
        self.cancel_button.setEnabled(False)
        header.addWidget(self.cancel_button)
        layout.addLayout(header)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Engine", "Operation", "Status", "Progress", "Output", "Error"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setMinimumHeight(150)
        self.table.setMaximumHeight(240)
        self.table.itemSelectionChanged.connect(self._update_cancel_button)
        layout.addWidget(self.table)
        self.job_store.jobsChanged.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        selected_job_id = self._selected_job_id()
        jobs = self.job_store.all()
        self.table.setRowCount(len(jobs))
        counts = {"queued": 0, "running": 0, "completed": 0, "failed": 0, "cancelled": 0, "cancelling": 0, "unknown": 0}
        for row, job in enumerate(jobs):
            counts[job.status] = counts.get(job.status, 0) + 1
            progress = "—" if job.progress is None else f"{job.progress:.0f}%"
            output = job.output_path or job.message
            values = [job.engine, job.operation, job.status.title(), progress, output, job.error]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, job.job_id)
                self.table.setItem(row, column, item)
            if job.job_id == selected_job_id:
                self.table.selectRow(row)
        self.summary.setText(
            f"{len(jobs)} jobs · {counts['running']} running · "
            f"{counts['queued']} queued · {counts['completed']} completed · "
            f"{counts['failed']} failed · {counts['unknown']} unknown"
        )
        self._update_cancel_button()

    def _selected_job_id(self) -> str | None:
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        value = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return str(value) if value else None

    def _update_cancel_button(self) -> None:
        job_id = self._selected_job_id()
        job = self.job_store.get(job_id) if job_id else None
        can_cancel = bool(
            job
            and job.status in {"queued", "running", "cancelling"}
            and (
                job.engine in {"hyperframes", "gpu_worker"}
                or (job.engine == "ffmpeg" and job.operation == "production pipeline")
                or (job.engine == "groq" and job.operation == "transcript recovery")
            )
        )
        self.cancel_button.setEnabled(can_cancel)

    def _cancel_selected(self) -> None:
        job_id = self._selected_job_id()
        if job_id:
            self.cancelRequested.emit(job_id)
