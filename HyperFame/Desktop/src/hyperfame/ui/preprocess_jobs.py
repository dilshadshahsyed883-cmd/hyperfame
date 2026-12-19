"""Shared Pre-Process job monitor for the six native workers."""
from hyperfame.core.diagnostic_logs import event as diagnostic_event
from PySide6.QtCore import QThread, QTimer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QProgressBar, QVBoxLayout, QWidget)


class PreProcessJobsPanel(QFrame):
    """Observe the actual worker threads, not synthetic or duplicated jobs."""

    def __init__(self, pages, names, parent=None):
        super().__init__(parent)
        self.pages, self.names = pages, names
        self._diagnostics = {}
        self.setObjectName("Panel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        header = QHBoxLayout()
        self.status = QLabel("No active preprocessing jobs")
        self.cancel_all = QPushButton("Cancel all")
        self.cancel_all.clicked.connect(self.cancel_active)
        header.addWidget(self.status, 1)
        header.addWidget(self.cancel_all)
        layout.addLayout(header)
        self.lines = []
        for i, title in enumerate(names):
            line = QWidget(self)
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            label = QLabel(title)
            bar = QProgressBar()
            bar.setMaximumHeight(16)
            cancel = QPushButton("Cancel")
            cancel.clicked.connect(lambda checked=False, idx=i: self.cancel_active(idx))
            row.addWidget(label)
            row.addWidget(bar, 1)
            row.addWidget(cancel)
            layout.addWidget(line)
            line.hide()
            self.lines.append((line, bar, cancel))
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def threads(self, index):
        return [t for t in self.pages.widget(index).findChildren(QThread)
                if t.isRunning() or (getattr(t, 'background_only', False)
                                     and getattr(t.parent(), 'segment_worker', None) is t)]

    def has_active_jobs(self):
        return any(self.threads(i) for i in range(len(self.names)))

    def cancel_active(self, index=None):
        indices = range(len(self.names)) if index is None else (index,)
        for i in indices:
            for thread in self.threads(i):
                cancel = getattr(thread, "cancel", None)
                if callable(cancel):
                    cancel()
                else:
                    # Edge TTS uses a QObject worker moved to a QThread.
                    owner = thread.parent()
                    if getattr(owner, "_thread", None) is thread:
                        action = getattr(owner, "cancel", None)
                        if callable(action):
                            action()
        self.refresh()

    def refresh(self):
        active = 0
        background = 0
        cancellable = False
        for i, (line, bar, cancel) in enumerate(self.lines):
            threads = self.threads(i)
            running = bool(threads)
            background_threads = [t for t in threads if getattr(t, 'background_only', False)]
            background += len(background_threads)
            # Segment KEEP jobs must not insert a row and resize the review surface.
            line.setVisible(len(threads) > len(background_threads))
            previous = self._diagnostics.get(i)
            if not running:
                if previous is not None:
                    diagnostic_event(f"preprocess.{self.names[i].lower().replace(' ', '-')}", "Worker stopped")
                    self._diagnostics.pop(i, None)
                continue
            active += len(threads)
            bars = self.pages.widget(i).findChildren(QProgressBar)
            if not background_threads and bars and bars[0].maximum() > 0:
                bar.setRange(0, bars[0].maximum())
                bar.setValue(bars[0].value())
            else:
                bar.setRange(0, 0)
            current = (len(threads), int(100 * bar.value() / bar.maximum()) // 10 if bar.maximum() else None)
            if previous != current:
                self._diagnostics[i] = current
                progress = "" if current[1] is None else f" · {current[1] * 10}%"
                diagnostic_event(f"preprocess.{self.names[i].lower().replace(' ', '-')}", "%s worker(s) active%s", current[0], progress)
            can_cancel = any(callable(getattr(t, "cancel", None)) or
                             getattr(t.parent(), "_thread", None) is t for t in threads)
            cancel.setEnabled(can_cancel)
            cancellable |= can_cancel
        status = f"{active} active preprocessing job(s)" if active else "No active preprocessing jobs"
        if background:
            status += " · Segment export in background"
        self.status.setText(status)
        self.cancel_all.setEnabled(cancellable)
