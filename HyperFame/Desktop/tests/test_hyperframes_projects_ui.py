"""The HyperFrame picker shares Studio's project table layout and eligibility."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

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
        assert page.segments.count() == 1
        source.unlink()
        page.workspace_tabs.setCurrentIndex(0)
        assert not page.open_button.isEnabled()
        assert not table.cellWidget(0, 5).findChild(QPushButton).isEnabled()
    finally:
        page.close()
        app.processEvents()
