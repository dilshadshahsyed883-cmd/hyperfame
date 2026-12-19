"""Shared active-project state and undoable document updates for HyperFame Studio."""

from __future__ import annotations

from hyperfame.core.diagnostic_logs import event as diagnostic_event
import copy
import weakref
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack

from hyperfame.core.project import create_project, load_project, save_project
from hyperfame.core.cache import prune_preview_cache


class _ProjectDocumentCommand(QUndoCommand):
    def __init__(self, context: "ProjectContext", before: dict[str, Any],
                 after: dict[str, Any], label: str) -> None:
        super().__init__(label)
        self._context = weakref.ref(context)
        self._before = copy.deepcopy(before)
        self._after = copy.deepcopy(after)

    def undo(self) -> None:
        context = self._context()
        if context is not None:
            context._restore_document(self._before)

    def redo(self) -> None:
        context = self._context()
        if context is not None:
            context._restore_document(self._after)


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
        self.switch_guard = None
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(100)

    @property
    def is_open(self) -> bool:
        return self.root is not None and self.document is not None

    @property
    def can_undo(self) -> bool:
        return self.undo_stack.canUndo()

    @property
    def can_redo(self) -> bool:
        return self.undo_stack.canRedo()

    def undo(self) -> None:
        self.undo_stack.undo()

    def redo(self) -> None:
        self.undo_stack.redo()

    def _check_switch(self) -> None:
        if self.switch_guard is not None and self.switch_guard():
            raise ValueError("Wait for or cancel active Pre-Process jobs before changing projects.")

    def open(self, folder_or_file: str | Path) -> tuple[Path, dict[str, Any]]:
        self._check_switch()
        root, document = load_project(folder_or_file)
        try:
            prune_preview_cache(root)
        except (OSError, ValueError):
            # Cache maintenance must not prevent opening an existing project.
            pass
        self.undo_stack.clear()
        self.root = root
        self.document = document
        self._remember(root)
        diagnostic_event("project", "Opened project: %s", document.get("title", root.name))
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
        self._check_switch()
        document = create_project(folder, title, width=width, height=height, fps=fps)
        diagnostic_event("project", "Created project: %s", title)
        return self.open(folder)

    def replace_document(
        self,
        document: dict[str, Any],
        *,
        persist: bool = True,
    ) -> None:
        """Apply an external/non-undoable update and invalidate stale history."""
        self.undo_stack.clear()
        self._restore_document(document, persist=persist)

    def replace_document_undoable(
        self,
        document: dict[str, Any],
        label: str = "Edit Project",
    ) -> None:
        if self.root is None or self.document is None:
            raise RuntimeError("Open a HyperFame project before updating project data.")
        before = copy.deepcopy(self.document)
        after = copy.deepcopy(document)
        if before == after:
            return
        self.undo_stack.push(_ProjectDocumentCommand(self, before, after, label))
        diagnostic_event("project", "Project edit: %s", label)

    def _restore_document(
        self,
        document: dict[str, Any],
        *,
        persist: bool = True,
    ) -> None:
        if self.root is None:
            raise RuntimeError("Open a HyperFame project before updating project data.")
        restored = copy.deepcopy(document)
        if persist:
            save_project(self.root, restored)
        self.document = restored
        self.projectUpdated.emit(self.root, self.document)
        if persist:
            self.projectSaved.emit(self.root)
            diagnostic_event("project", "Project saved: %s", self.root.name)

    def refresh(self) -> tuple[Path, dict[str, Any]]:
        if self.root is None:
            raise RuntimeError("No active HyperFame project.")
        return self.open(self.root)

    def close_project(self) -> None:
        self._check_switch()
        self.undo_stack.clear()
        self.root = None
        self.document = None
        diagnostic_event("project", "Closed project")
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
