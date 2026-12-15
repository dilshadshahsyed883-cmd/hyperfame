"""Shared active-project state for every HyperFame Studio component."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from hyperfame.core.project import create_project, load_project, save_project


class ProjectContext(QObject):
    """Own the single active HyperFame project and notify all attached tools."""

    projectChanged = Signal(object, object)
    projectUpdated = Signal(object, object)
    projectSaved = Signal(object)

    def __init__(self, settings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.root: Path | None = None
        self.document: dict[str, Any] | None = None

    @property
    def is_open(self) -> bool:
        return self.root is not None and self.document is not None

    def open(self, folder_or_file: str | Path) -> tuple[Path, dict[str, Any]]:
        root, document = load_project(folder_or_file)
        self.root = root
        self.document = document
        self._remember(root)
        self.projectChanged.emit(root, document)
        return root, document

    def create(
        self,
        folder: str | Path,
        title: str,
        *,
        width: int = 1920,
        height: int = 1080,
        fps: float = 30.0,
    ) -> tuple[Path, dict[str, Any]]:
        document = create_project(folder, title, width=width, height=height, fps=fps)
        return self.open(folder)

    def replace_document(
        self,
        document: dict[str, Any],
        *,
        persist: bool = True,
    ) -> None:
        if self.root is None:
            raise RuntimeError("Open a HyperFame project before updating project data.")
        if persist:
            save_project(self.root, document)
        self.document = document
        self.projectUpdated.emit(self.root, self.document)
        self.projectSaved.emit(self.root)

    def refresh(self) -> tuple[Path, dict[str, Any]]:
        if self.root is None:
            raise RuntimeError("No active HyperFame project.")
        return self.open(self.root)

    def close_project(self) -> None:
        self.root = None
        self.document = None
        self.projectChanged.emit(None, None)

    def recent_projects(self) -> list[str]:
        values = self.settings.get("projects.recent", [])
        if not isinstance(values, list):
            return []
        return [str(item) for item in values if isinstance(item, str)]

    def _remember(self, root: Path) -> None:
        value = str(root)
        recent = [item for item in self.recent_projects() if item != value]
        recent.insert(0, value)
        self.settings.set("projects.last_project", value)
        self.settings.set("projects.recent", recent[:12])
