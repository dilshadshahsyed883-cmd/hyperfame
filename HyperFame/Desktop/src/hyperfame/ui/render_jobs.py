"""Live render queue with per-job progress, encoder metrics and queue controls."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)


def _clock(value) -> str:
    if not isinstance(value, (int, float)) or value < 0:
        return "—"
    seconds = int(value)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


class RenderJobsPanel(QWidget):
    cancelRequested = Signal(str)
    cancelAllRequested = Signal()
    retryRequested = Signal(str)
    clearFinishedRequested = Signal()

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

        self.cancel_all_button = QPushButton("Cancel All")
        self.cancel_all_button.clicked.connect(self.cancelAllRequested.emit)
        self.cancel_all_button.setEnabled(False)
        header.addWidget(self.cancel_all_button)

        self.retry_button = QPushButton("Retry Selected")
        self.retry_button.setToolTip("Retry a failed render, or re-run an unverified native render")
        self.retry_button.clicked.connect(self._retry_selected)
        self.retry_button.setEnabled(False)
        header.addWidget(self.retry_button)

        self.clear_button = QPushButton("Clear History")
        self.clear_button.setToolTip("Remove finished and unverified history records; output files are kept")
        self.clear_button.clicked.connect(self.clearFinishedRequested.emit)
        self.clear_button.setEnabled(False)
        header.addWidget(self.clear_button)
        layout.addLayout(header)

        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels([
            "Engine", "Operation", "Status", "Progress", "FPS",
            "Speed", "Elapsed", "Remaining", "Output", "Error",
        ])
        self.table.horizontalHeaderItem(4).setToolTip("Measured frames per second; completed HyperFrames jobs show whole-render average.")
        self.table.horizontalHeaderItem(5).setToolTip("Rendering throughput relative to real time; completed HyperFrames jobs show whole-render average.")
        self.table.horizontalHeaderItem(7).setToolTip("Estimated time remaining; unavailable until enough progress is measured.")
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(9, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(160)
        self.table.setMaximumHeight(310)
        self.table.itemSelectionChanged.connect(self._update_controls)
        layout.addWidget(self.table)
        self.job_store.jobsChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _can_cancel(job) -> bool:
        return bool(
            job
            and job.status in {"queued", "running", "cancelling"}
            and (
                job.engine == "hyperframes"
                or (job.engine == "ffmpeg" and job.operation in {"production pipeline", "native render"})
                or (job.engine == "groq" and job.operation == "transcript recovery")
            )
        )

    @staticmethod
    def _can_retry(job) -> bool:
        return bool(
            job
            and bool(job.project_root)
            and (
                (job.status in {"failed", "unknown"} and job.engine == "ffmpeg" and job.operation == "native render")
                or (job.status == "failed" and job.engine == "hyperframes" and job.operation.startswith("Segment: "))
            )
        )

    def refresh(self) -> None:
        selected_job_id = self._selected_job_id()
        jobs = self.job_store.all()
        self.table.setRowCount(len(jobs))
        counts = {
            "queued": 0, "running": 0, "completed": 0, "failed": 0,
            "cancelled": 0, "cancelling": 0, "unknown": 0,
        }
        for row, job in enumerate(jobs):
            counts[job.status] = counts.get(job.status, 0) + 1
            finalizing = (
                job.status == "running" and job.engine == "ffmpeg" and
                any(stage in job.message.casefold() for stage in
                    ("finalizing mp4", "verifying output", "native ffmpeg · complete"))
            )
            values = [
                job.engine,
                job.operation,
                "Finalizing" if finalizing else job.status.title(),
                "",
                f"{job.fps:.1f}" if isinstance(job.fps, (int, float)) and job.fps > 0 else "—",
                job.speed or "—",
                _clock(job.elapsed_seconds),
                (
                    "Verifying…" if finalizing else
                    _clock(job.remaining_seconds)
                    if job.remaining_seconds is not None and job.status != "unknown"
                    else "Estimating…" if job.status == "running" else "—"
                ),
                job.output_path or job.message,
                job.error,
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, job.job_id)
                if column in {2, 8, 9}:
                    item.setToolTip(job.message if column == 2 else str(value))
                self.table.setItem(row, column, item)

            bar = QProgressBar()
            bar.setTextVisible(True)
            if job.progress is None:
                bar.setRange(0, 0) if job.status == "running" else bar.setRange(0, 1000)
                if job.status != "running":
                    bar.setValue(0)
                    bar.setFormat("—")
            else:
                precise_progress = max(0.0, min(100.0, float(job.progress)))
                bar.setRange(0, 1000)
                bar.setValue(max(0, min(1000, int(round(precise_progress * 10)))))
                bar.setFormat(f"{precise_progress:.1f}%")
            self.table.setCellWidget(row, 3, bar)
            self.table.setRowHeight(row, 28)
            if job.job_id == selected_job_id:
                self.table.selectRow(row)

        self.summary.setText(
            f"{len(jobs)} jobs  ·  {counts['running']} running  ·  "
            f"{counts['queued']} queued  ·  {counts['completed']} completed  ·  "
            f"{counts['failed']} failed  ·  {counts['cancelled']} cancelled"
            + (f"  ·  {counts['unknown']} unverified" if counts["unknown"] else "")
        )
        self._update_controls()

    def _selected_job_id(self) -> str | None:
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        value = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return str(value) if value else None

    def _update_controls(self) -> None:
        job_id = self._selected_job_id()
        job = self.job_store.get(job_id) if job_id else None
        self.cancel_button.setEnabled(self._can_cancel(job))
        retry_busy = bool(job and job.engine == "ffmpeg" and any(
            item.engine == "ffmpeg" and item.operation == "native render"
            and item.status in {"queued", "running", "cancelling"} for item in self.job_store.all()
        ))
        self.retry_button.setEnabled(self._can_retry(job) and not retry_busy)
        self.cancel_all_button.setEnabled(any(self._can_cancel(item) for item in self.job_store.all()))
        self.clear_button.setEnabled(any(
            item.status in {"completed", "failed", "cancelled", "unknown"} for item in self.job_store.all()
        ))

    def _cancel_selected(self) -> None:
        job_id = self._selected_job_id()
        if job_id and self._can_cancel(self.job_store.get(job_id)):
            self.cancelRequested.emit(job_id)

    def _retry_selected(self) -> None:
        job_id = self._selected_job_id()
        if job_id and self.retry_button.isEnabled() and self._can_retry(self.job_store.get(job_id)):
            self.retryRequested.emit(job_id)
