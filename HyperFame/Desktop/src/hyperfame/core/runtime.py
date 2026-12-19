"""Desktop runtime lifecycle and reliability controls."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any

from PySide6.QtCore import QLockFile

from .settings import application_data_dir
from .diagnostic_logs import RedactingFormatter


class RuntimeManager:
    """Enforce one desktop instance and provide bounded, persistent diagnostics."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else application_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir = self.data_dir / "logs"
        self.log_file = self.log_dir / "studio.log"
        self._lock = QLockFile(str(self.data_dir / "studio.lock"))
        self._lock.setStaleLockTime(0)
        self.logger = logging.getLogger("hyperfame")
        self._handler: RotatingFileHandler | None = None
        self._previous_sys_hook: Any = None
        self._previous_thread_hook: Any = None
        self._sys_hook: Any = None
        self._thread_hook: Any = None
        self._started_at: float | None = None
        self._started = False

    def _configure_logging(self) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            self.log_file,
            maxBytes=2 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
            delay=True,
        )
        handler.setFormatter(RedactingFormatter(
            "%(asctime)s %(levelname)s %(name)s [pid=%(process)d] %(message)s"
        ))
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        root.addHandler(handler)
        self._handler = handler

    def _install_exception_hooks(self) -> None:
        self._previous_sys_hook = sys.excepthook

        def handle_main_exception(exc_type, exc_value, traceback) -> None:
            if issubclass(exc_type, KeyboardInterrupt):
                self._previous_sys_hook(exc_type, exc_value, traceback)
                return
            self.logger.critical(
                "Unhandled main-thread exception.",
                exc_info=(exc_type, exc_value, traceback),
            )

        self._sys_hook = handle_main_exception
        sys.excepthook = handle_main_exception

        previous = getattr(threading, "excepthook", None)
        self._previous_thread_hook = previous
        if previous is not None:
            def handle_thread_exception(args) -> None:
                self.logger.error(
                    "Unhandled exception in background thread %s.",
                    getattr(args.thread, "name", "unknown"),
                    exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
                )

            self._thread_hook = handle_thread_exception
            threading.excepthook = handle_thread_exception

    def start(self) -> bool:
        """Acquire the per-user lock and activate rotating diagnostics."""
        if self._started:
            return True
        if not self._lock.tryLock(0):
            return False
        try:
            self._configure_logging()
            self._install_exception_hooks()
            self._started_at = time.monotonic()
            self._started = True
            self.logger.info("HyperFame runtime started.")
            return True
        except Exception:
            self._lock.unlock()
            raise

    def health_snapshot(self) -> dict[str, Any]:
        try:
            log_bytes = self.log_file.stat().st_size
        except OSError:
            log_bytes = 0
        uptime = (
            round(time.monotonic() - self._started_at, 2)
            if self._started_at is not None else 0.0
        )
        return {
            "running": self._started,
            "singleInstanceLockHeld": self._started,
            "pid": os.getpid(),
            "uptimeSeconds": uptime,
            "logFile": str(self.log_file),
            "logBytes": log_bytes,
            "logRotation": {"maxBytes": 2 * 1024 * 1024, "backups": 5},
        }

    def shutdown(self) -> None:
        """Restore process hooks, flush diagnostics and release the instance lock."""
        if self._started:
            self.logger.info("HyperFame runtime shutting down.")
        if self._sys_hook is not None and sys.excepthook is self._sys_hook:
            sys.excepthook = self._previous_sys_hook
        if (
            self._thread_hook is not None
            and getattr(threading, "excepthook", None) is self._thread_hook
        ):
            threading.excepthook = self._previous_thread_hook
        if self._handler is not None:
            root = logging.getLogger()
            root.removeHandler(self._handler)
            self._handler.flush()
            self._handler.close()
            self._handler = None
        if self._lock.isLocked():
            self._lock.unlock()
        self._started = False
        self._started_at = None
