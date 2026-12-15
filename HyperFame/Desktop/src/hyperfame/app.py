"""Application entry point."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from hyperfame.core.settings import SettingsStore
from hyperfame.ui.main_window import MainWindow


def main() -> int:
    application = QApplication(sys.argv)
    application.setApplicationName("HyperFame Studio")
    application.setOrganizationName("HyperFame")
    window = MainWindow(SettingsStore())
    window.show()
    return application.exec()
