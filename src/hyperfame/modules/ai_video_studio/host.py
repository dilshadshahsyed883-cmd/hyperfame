"""Embed the original AI Video Studio + Windows MCP workspace in HyperFame."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class AIStudioHost(QWidget):
    """Load the imported legacy production workspace without creating QApplication."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.workspace = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            from hyperfame.modules.ai_video_studio.main import MainWindow, STYLE

            self.workspace = MainWindow()
            self.workspace.setParent(self)
            self.workspace.setWindowFlags(Qt.WindowType.Widget)
            self.workspace.setStyleSheet(STYLE)
            layout.addWidget(self.workspace)
        except (ImportError, ModuleNotFoundError) as exc:
            message = QLabel(
                "AI Video Studio + PowerShell MCP source has not been imported yet.\n\n"
                "Run scripts/import_merged_source.py with the supplied "
                "HyperFame_Studio_Python_MCP_Merged.zip archive, then install "
                "the module requirements.\n\n"
                f"Import detail: {exc}"
            )
            message.setWordWrap(True)
            message.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(message)

    def closeEvent(self, event) -> None:
        if self.workspace is not None:
            self.workspace.close()
        super().closeEvent(event)
