from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import QApplication

from hyperfame.core.settings import SettingsStore
from hyperfame.integrations.hyperframes.adapter import HyperFramesAdapter
from hyperfame.ui.main_window import MainWindow


def test_unified_studio_starts_without_optional_render_engines(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(HyperFramesAdapter, "executable", lambda self: None)
    settings = SettingsStore(tmp_path / "settings.json")

    window = MainWindow(settings=settings)
    try:
        screenshot_path = os.environ.get("HYPERFAME_SCREENSHOT_PATH")
        if screenshot_path:
            window.resize(1440, 900)
            window.show()
            app.processEvents()
            target = Path(screenshot_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            assert window.grab().save(str(target)), "Could not capture the real Studio window."
        assert list(window._nav_buttons) == ["Projects", "Studio", "Settings", "Logs"]
        assert window._studio_workspace is not None
        workspace = window._studio_workspace
        assert [workspace.workspace_tabs.tabText(i) for i in range(workspace.workspace_tabs.count())] == [
            "Production", "Scenes & Media", "Creative Assets", "Browser Preview", "Render & Export"
        ]
        assert [workspace.engine_selector.itemData(i) for i in range(workspace.engine_selector.count())] == [
            "ffmpeg", "hyperframes", "gpu_worker"
        ]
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
