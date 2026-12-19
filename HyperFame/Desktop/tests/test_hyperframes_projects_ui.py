"""The HyperFrame picker shares Studio's project table layout and eligibility."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from hyperfame.core.project_context import ProjectContext
from hyperfame.core.render_jobs import RenderJobStore
from hyperfame.core.settings import SettingsStore
from hyperfame.integrations.hyperframes.adapter import HyperFramesAdapter
from hyperfame.integrations.hyperframes.project_sync import WORKSPACE_DIRECTORY
from hyperfame.ui.hyperframes_host import HyperFramesWorkspace
from hyperfame.ui.hyperframes_workspace import HyperFramesPage


def test_projects_table_opens_only_eligible_project(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(HyperFramesAdapter, "executable", lambda self: None)
    settings = SettingsStore(tmp_path / "settings.json")
    context = ProjectContext(settings)
    ready, _ = context.create(tmp_path / "ready", "With segments", width=1280, height=720, fps=24)
    folder = ready / WORKSPACE_DIRECTORY / "compositions"
    folder.mkdir(parents=True)
    source = folder / "intro.html"
    source.write_text(
        '<template><div id="root" data-composition-id="intro">'
        '<div data-start="0" data-duration="3"></div></div></template>', encoding="utf-8"
    )
    empty, _ = context.create(tmp_path / "empty", "Without segments")
    engine = HyperFramesWorkspace(settings, context, render_jobs=RenderJobStore(settings=settings))
    page = HyperFramesPage(context, engine)
    try:
        page.show()
        app.processEvents()
        table = page.projects
        assert table.rowCount() == 2
        assert [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())] == [
            "PROJECT", "RESOLUTION", "FRAME RATE", "FOLDER", "SEGMENTS", "ACTIONS"
        ]
        rows = {table.item(i, 0).data(Qt.ItemDataRole.UserRole): i for i in range(table.rowCount())}
        disabled, enabled = rows[str(empty)], rows[str(ready)]
        assert not table.item(disabled, 0).flags() & Qt.ItemFlag.ItemIsEnabled
        assert not table.cellWidget(disabled, 5).findChild(QPushButton).isEnabled()
        assert not page.open_button.isEnabled()
        assert table.item(enabled, 1).text() == "1280 × 720"
        assert table.item(enabled, 4).text() == "1"
        open_button = table.cellWidget(enabled, 5).findChild(QPushButton)
        assert open_button.isEnabled()
        open_button.click()
        assert context.root == ready
        assert page.workspace_tabs.currentIndex() == 1
        assert page.segments.rowCount() == 1
        source.unlink()
        page.workspace_tabs.setCurrentIndex(0)
        assert not page.open_button.isEnabled()
        assert not table.cellWidget(0, 5).findChild(QPushButton).isEnabled()
    finally:
        page.close()
        app.processEvents()


def test_segments_table_chrome_preview_uses_existing_workspace(tmp_path, monkeypatch):
    from hyperfame.ui import hyperframes_workspace as ui
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(HyperFramesAdapter, "executable", lambda self: "hyperframes")
    settings = SettingsStore(tmp_path / "settings.json")
    settings.set("features.hyperframes_enabled", False)
    context = ProjectContext(settings)
    root, _ = context.create(tmp_path / "preview", "Preview test")
    workspace = root / WORKSPACE_DIRECTORY
    folder = workspace / "compositions"
    folder.mkdir(parents=True)
    for name in ("intro", "outro"):
        (folder / f"{name}.html").write_text(
            f'<template><div id="root" data-composition-id="{name}">'
            '<div data-start="0" data-duration="3"></div></div></template>', encoding="utf-8"
        )
    original = '<div class="clip" data-composition-id="intro" data-composition-src="compositions/intro.html" data-start="7" data-duration="3"></div>'
    (workspace / "index.html").write_text(original, encoding="utf-8")
    engine = HyperFramesWorkspace(settings, context, render_jobs=RenderJobStore(settings=settings))
    page = HyperFramesPage(context, engine)
    calls = []
    monkeypatch.setattr(ui, "find_chrome_executable", lambda: "chrome")
    monkeypatch.setattr(ui, "launch_local_chrome", lambda url, exe: calls.append((url, exe)) or True)
    monkeypatch.setattr(engine, "_sync_hyperframes_project", lambda: (_ for _ in ()).throw(AssertionError("Existing workspace was rewritten")))
    def start_preview():
        engine.previewReady.emit("http://127.0.0.1:1234/#project/hyperframes")
        return True
    monkeypatch.setattr(engine, "start_embedded_preview", start_preview)
    try:
        page.workspace_tabs.setCurrentIndex(1)
        page.show()
        app.processEvents()
        assert engine.can_preview()  # No native sync manifest is needed for existing HTML.
        assert page.segments.rowCount() == 2
        assert page.segments.columnCount() == 6
        assert engine.feature.enabled()
        assert page.segments.horizontalHeaderItem(5).text() == "ACTIONS"
        header = page.segments.horizontalHeader()
        assert [header.logicalIndex(i) for i in range(6)] == [0, 5, 1, 2, 3, 4]
        assert not any(label.text() == "Render settings" for label in
                       page.workspace_tabs.widget(1).findChildren(QLabel))
        page.select_all_button.click()
        assert len(page._selected_segments()) == 2
        page.refresh_segments()
        app.processEvents()
        assert len(page._selected_segments()) == 2
        assert not any(button.text() in {"Enable engine", "Sync Active Project", "Settings & Logs"}
                       for button in page.workspace_tabs.widget(1).findChildren(QPushButton))
        from urllib.parse import parse_qs, urlsplit
        for row, name in enumerate(("outro", "intro")):
            # Row order is by start time: outro starts at 0; intro at 7.
            assert page.segments.item(row, 0).text() == name
            button = page.segments.cellWidget(row, 5).findChild(QPushButton)
            assert button.text() == "Open in Chrome"
            assert button.isEnabled()
            assert button.height() >= 32
            assert page.segments.cellWidget(row, 5).rect().contains(button.geometry())
            button.click()
            url, exe = calls[-1]
            assert exe == "chrome"
            route, query = urlsplit(url).fragment.split("?", 1)
            assert route == "project/hyperframes"
            assert parse_qs(query)["comp"] == [f"compositions/{name}.html"]
            assert button.isEnabled()
        assert len(calls) == 2
        assert (workspace / "index.html").read_text(encoding="utf-8") == original
    finally:
        page.close()
        app.processEvents()


def test_segment_preview_creates_missing_workspace_index(tmp_path, monkeypatch):
    from hyperfame.ui import hyperframes_workspace as ui

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(HyperFramesAdapter, "executable", lambda self: "hyperframes")
    settings = SettingsStore(tmp_path / "settings.json")
    context = ProjectContext(settings)
    root, _ = context.create(tmp_path / "preview", "Preview test")
    workspace = root / WORKSPACE_DIRECTORY
    folder = workspace / "compositions"
    folder.mkdir(parents=True)
    (folder / "intro.html").write_text(
        '<template><div id="root" data-composition-id="intro">'
        '<div data-start="0" data-duration="3"></div></div></template>', encoding="utf-8"
    )
    engine = HyperFramesWorkspace(settings, context, render_jobs=RenderJobStore(settings=settings))
    page = HyperFramesPage(context, engine)
    calls = []
    monkeypatch.setattr(ui, "find_chrome_executable", lambda: "chrome")
    monkeypatch.setattr(ui, "launch_local_chrome", lambda url, exe: calls.append(url) or True)
    def start_preview():
        assert engine.can_preview()
        engine.previewReady.emit("http://127.0.0.1:1234/#project/hyperframes")
        return True
    monkeypatch.setattr(engine, "start_embedded_preview", start_preview)
    try:
        assert not (workspace / "index.html").exists()
        page.workspace_tabs.setCurrentIndex(1)
        page.segments.cellWidget(0, 5).findChild(QPushButton).click()
        assert (workspace / "index.html").is_file()
        assert (workspace / "hyperfame-sync.json").is_file()
        assert len(calls) == 1
        assert "comp=compositions%2Fintro.html" in calls[0]
    finally:
        page.close()
        app.processEvents()


def test_track_toggle_is_project_scoped_and_undoable(tmp_path):
    from hyperfame.integrations.hyperframes.segments import Segment, insert_segment
    from hyperfame.ui.adjustments import AdjustmentsPanel

    app = QApplication.instance() or QApplication([])
    settings = SettingsStore(tmp_path / "settings.json")
    context = ProjectContext(settings)
    root, document = context.create(tmp_path / "project", "Test tracks")
    output = root / "media/intro.mp4"
    output.write_bytes(b"segment")
    context.replace_document(insert_segment(root, document, Segment("intro", 0, 3), output))
    panel = AdjustmentsPanel(context)
    try:
        assert panel.hyperframe_enabled.isChecked()
        panel.hyperframe_enabled.click()
        assert not context.document["timeline"]["tracks"][0]["visible"]
        assert context.document["timeline"]["tracks"][0]["muted"]
        context.undo()
        assert panel.hyperframe_enabled.isChecked()
        assert context.document["timeline"]["tracks"][0]["visible"]
        assert not context.document["timeline"]["tracks"][0]["muted"]
        panel.hyperframe_enabled.click()
        context.create(tmp_path / "other", "Other project")
        assert panel.hyperframe_enabled.isChecked()
        context.open(root)
        assert not panel.hyperframe_enabled.isChecked()
    finally:
        panel.close()
        app.processEvents()


def test_cli_authoring_mode_is_optional_and_persisted(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(HyperFramesAdapter, "executable", lambda self: None)
    settings = SettingsStore(tmp_path / "settings.json")
    context = ProjectContext(settings)
    context.create(tmp_path / "project", "Empty project")
    engine = HyperFramesWorkspace(settings, context, render_jobs=RenderJobStore(settings=settings))
    page = HyperFramesPage(context, engine)
    try:
        page.show()
        page.workspace_tabs.setCurrentIndex(1)
        app.processEvents()
        assert page.authoring_mode.currentData() == "mcp"
        assert page.import_json_button.isHidden()
        page.authoring_mode.setCurrentIndex(1)
        assert not page.import_json_button.isHidden()
        assert page.import_json_button.isEnabled()
        assert SettingsStore(settings.path).get("hyperframes.authoring_mode") == "cli"
        page.authoring_mode.setCurrentIndex(0)
        assert page.import_json_button.isHidden()
        assert SettingsStore(settings.path).get("hyperframes.authoring_mode") == "mcp"
    finally:
        page.close()
        app.processEvents()
