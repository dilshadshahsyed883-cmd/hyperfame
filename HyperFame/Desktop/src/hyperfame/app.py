"""Application entry point."""

from __future__ import annotations

import sys
import os
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from hyperfame.core.runtime import RuntimeManager
from hyperfame.core.media_tools import configure_media_path
from hyperfame.core.settings import SettingsStore
from hyperfame.ui.main_window import MainWindow


def main() -> int:
    configure_media_path()
    if os.name == "nt":
        os.environ.setdefault("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", "")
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
