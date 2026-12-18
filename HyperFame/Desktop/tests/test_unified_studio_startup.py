from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import QApplication, QPushButton, QTabWidget

from hyperfame.core.settings import SettingsStore
from hyperfame.integrations.hyperframes.adapter import HyperFramesAdapter
from hyperfame.ui.main_window import MainWindow


def test_unified_studio_starts_without_optional_render_engines(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(HyperFramesAdapter, "executable", lambda self: None)
    settings = SettingsStore(tmp_path / "settings.json")

    launches = []
    from hyperfame.ui.studio_workspace import StudioWorkspace
    monkeypatch.setattr(StudioWorkspace, "_open_in_capcut", lambda self: launches.append("CapCut"))
    monkeypatch.setattr(StudioWorkspace, "_open_in_scene_builder", lambda self: launches.append("Scene Builder"))
    window = MainWindow(settings=settings)
    try:
        workspace = window._studio_workspace
        workspace.workspace_tabs.setCurrentIndex(workspace.workspace_tabs.count() - 1)
        screenshot_path = os.environ.get("HYPERFAME_SCREENSHOT_PATH")
        if screenshot_path:
            window.resize(1440, 900)
            window.show()
            app.processEvents()
            target = Path(screenshot_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            assert window.grab().save(str(target)), "Could not capture the real Studio window."
        assert list(window._nav_buttons) == ["Projects", "Pre-Process", "Studio", "HyperFrame", "Settings", "Logs"]
        assert window._studio_workspace is not None
        workspace = window._studio_workspace
        assert [workspace.workspace_tabs.tabText(i) for i in range(workspace.workspace_tabs.count())] == [
            "1. Timeline Planner", "2. Adjustments", "3. Preview", "4. Export Queue"
        ]
        assert list(workspace.export_rows) == [
            "Local Render", "Prepare ZIP", "Open in CapCut", "Open in Scene Builder"
        ]
        export_page = workspace.workspace_tabs.currentWidget()
        assert export_page.findChild(QTabWidget) is None
        assert not launches
        window.resize(1440, 900)
        window.show()
        app.processEvents()
        assert all(row.isVisible() for row in workspace.export_rows.values())
        assert workspace.render_jobs_panel.isVisible()
        row_positions = [row.mapTo(export_page, row.rect().topLeft()).y() for row in workspace.export_rows.values()]
        assert row_positions == sorted(set(row_positions))
        assert workspace.export_rows["Local Render"] is workspace.ai_video_studio.export_widget
        assert workspace.export_rows["Prepare ZIP"] is workspace.gpu_worker
        # Settings and logs are opened only on demand and retain their values.
        window.navigate("HyperFrame")
        hf_page = window._pages["HyperFrame"]
        assert [hf_page.workspace_tabs.tabText(i) for i in range(hf_page.workspace_tabs.count())] == [
            "1. Projects", "2. Segments", "3. Render Queue"]
        hf_page.workspace_tabs.setCurrentIndex(1)
        workspace.hyperframes.hf_fps.setValue(48)
        workspace.hyperframes.render_settings_button.click()
        app.processEvents()
        assert workspace.hyperframes.render_details_dialog.isVisible()
        workspace.hyperframes.render_details_dialog.reject()
        assert workspace.hyperframes.hf_fps.value() == 48
        window.navigate("Studio")
        for name in ("Open in CapCut", "Open in Scene Builder"):
            workspace.export_rows[name].findChild(QPushButton).click()
        assert launches == ["CapCut", "Scene Builder"]
        assert workspace.browser_preview.project_context is window.project_context
        assert workspace.hyperframes.project_context is window.project_context
        assert workspace.hyperframes.feature.status().installed is False
        assert workspace.gpu_worker.worker_page._task is None
        if workspace.ai_video_studio._controller is None:
            fallback = workspace.ai_video_studio.studio_widget.widget(0)
            raise AssertionError(fallback.text())
        assert workspace.ai_video_studio._controller.parent() == workspace.ai_video_studio
        assert not workspace.ai_video_studio._controller.isWindow()
        assert not workspace.ai_video_studio._controller.isVisible()
    finally:
        window.close()



def test_all_preprocess_tabs_construct_without_fallback(tmp_path, monkeypatch):
    from hyperfame.core.project_context import ProjectContext
    from hyperfame.ui.preprocess_workspace import PreProcessWorkspace
    from hyperfame.ui.edge_tts_workspace import EdgeTTSWorkspace
    monkeypatch.setattr(EdgeTTSWorkspace, "load_voices", lambda self: None)
    app = QApplication.instance() or QApplication([])
    settings = SettingsStore(tmp_path / "settings.json")
    context = ProjectContext(settings)
    workspace = PreProcessWorkspace(settings, context)
    try:
        names = ["ImageDownloaderWorkspace", "EdgeTTSWorkspace", "SupportingClipsWorkspace",
                 "BRollExtractorWorkspace", "YouTubeDownloaderWorkspace", "MediaInventoryWorkspace"]
        assert workspace.pages.count() == len(names)
        for i, name in enumerate(names):
            page = workspace.pages.widget(i)
            children = [type(child).__name__ for child in page.children()]
            assert name in children, (name, children)
        workspace.show()
        app.processEvents()
        assert not workspace.has_active_jobs()
    finally:
        workspace.close()


def test_edge_tts_split_and_voice_picker(tmp_path, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QLineEdit, QSplitter, QTableWidget
    from hyperfame.core.project_context import ProjectContext
    from hyperfame.ui.edge_tts_workspace import EdgeTTSWorkspace

    app = QApplication.instance() or QApplication([])
    settings = SettingsStore(tmp_path / "edge-settings.json")
    context = ProjectContext(settings)
    monkeypatch.setattr(EdgeTTSWorkspace, "load_voices", lambda self: None)
    workspace = EdgeTTSWorkspace(settings, context)
    try:
        workspace.resize(1250, 760)
        workspace.show()
        app.processEvents()
        split = workspace.findChild(QSplitter)
        assert split.count() == 2
        assert split.sizes()[0] > split.sizes()[1]
        sidebar = workspace.findChild(QTabWidget)
        assert [sidebar.tabText(i) for i in range(sidebar.count())] == ["Settings", "History"]
        assert all(control.isHidden() for control in (
            workspace.rate, workspace.pitch, workspace.volume, workspace.gap, workspace.parallel))
        workspace._voices_loaded([
            {"ShortName": "en-US-AndrewNeural", "Locale": "en-US", "Gender": "Male"},
            {"ShortName": "en-GB-SoniaNeural", "Locale": "en-GB", "Gender": "Female"},
        ])
        errors = []

        def inspect_dialog():
            dialog = app.activeModalWidget()
            try:
                assert dialog is not None
                table = dialog.findChild(QTableWidget)
                assert table.rowCount() == 2
                dialog.findChild(QLineEdit).setText("sonia")
                assert table.rowCount() == 1
                next(b for b in dialog.findChildren(QPushButton) if b.text() == "Toggle favorite").click()
                assert settings.get("edge_tts.favorites", []) == ["en-GB-SoniaNeural"]
                next(b for b in dialog.findChildren(QPushButton) if b.text() == "Select voice").click()
            except Exception as exc:
                errors.append(exc)
            finally:
                if dialog is not None:
                    dialog.reject()

        QTimer.singleShot(0, inspect_dialog)
        workspace._choose_voice()
        assert not errors, errors
        assert workspace.voice.currentData() == "en-GB-SoniaNeural"
        assert workspace.select_voice_button.text().startswith("Sonia")
    finally:
        workspace.close()
