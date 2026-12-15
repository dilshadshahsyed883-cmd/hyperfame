from __future__ import annotations

import os

from PySide6.QtWidgets import QApplication

from hyperfame.core.project_context import ProjectContext
from hyperfame.core.settings import SettingsStore


def test_project_context_shares_and_persists_one_active_project(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    settings = SettingsStore(tmp_path / "settings.json")
    context = ProjectContext(settings)
    changes = []
    updates = []
    context.projectChanged.connect(lambda root, document: changes.append((root, document)))
    context.projectUpdated.connect(lambda root, document: updates.append((root, document)))

    project_root = tmp_path / "projects" / "sample"
    root, document = context.create(project_root, "Shared Project")

    assert context.is_open
    assert root == project_root.resolve()
    assert document["title"] == "Shared Project"
    assert context.recent_projects()[0] == str(root)

    document.setdefault("metadata", {})["source"] = "shared-context-test"
    context.replace_document(document, persist=True)
    assert context.document["metadata"]["source"] == "shared-context-test"
    assert len(changes) == 1, "Saving edits must not look like switching projects."
    assert len(updates) == 1
    assert updates[0][0] == root

    reopened = ProjectContext(settings)
    reopened.open(root)
    assert reopened.document["metadata"]["source"] == "shared-context-test"
    assert len(changes) >= 2
