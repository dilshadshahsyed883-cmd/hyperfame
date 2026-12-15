"""Host the original AI Video Studio workspace inside HyperFame."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class AIStudioHost(QWidget):
    """Embed the imported production and Windows MCP workspace."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.workspace = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            from .main import MainWindow, STYLE

            workspace = MainWindow()
            workspace.setParent(self)
            workspace.setWindowFlags(Qt.WindowType.Widget)
            workspace.setStyleSheet(STYLE)
            layout.addWidget(workspace)
            self.workspace = workspace
        except Exception as exc:
            message = QLabel(
                "The original AI Video Studio workspace could not be loaded.\n\n"
                "Install the integration dependencies with:\n"
                "python -m pip install -r requirements-ai-video-studio.txt "
                "-r requirements-powershell-mcp.txt\n\n"
                f"Import detail: {type(exc).__name__}: {exc}"
            )
            message.setWordWrap(True)
            message.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(message)

    def navigate(self, index: int) -> None:
        """Select one of the original workspace pages when it is available."""
        if self.workspace is not None:
            self.workspace.navigate(index)

    def closeEvent(self, event) -> None:
        if self.workspace is not None:
            self.workspace.close()
        super().closeEvent(event)
