"""Application entry point."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from hyperfame.core.runtime import RuntimeManager
from hyperfame.core.settings import SettingsStore
from hyperfame.ui.main_window import MainWindow


def main() -> int:
    icon = str(Path(__file__).resolve().parent / 'assets' / 'HyperFame.ico')
    runtime = RuntimeManager()
    if not runtime.start():
        application = QApplication(sys.argv)
        application.setWindowIcon(QIcon(icon))
        QMessageBox.information(
            None,
            "HyperFame Studio",
            "HyperFame Studio is already running, or its single-instance lock is unavailable.",
        )
        return 0

    try:
        application = QApplication(sys.argv)
        application.setWindowIcon(QIcon(icon))
        application.setApplicationName("HyperFame Studio")
        application.setOrganizationName("HyperFame")
        window = MainWindow(SettingsStore())
        window.show()
        runtime.logger.info("Studio window created successfully.")
        return application.exec()
    except Exception:
        runtime.logger.exception("HyperFame Studio startup or runtime failure.")
        raise
    finally:
        runtime.shutdown()
