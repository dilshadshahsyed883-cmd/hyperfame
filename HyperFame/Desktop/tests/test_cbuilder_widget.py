from __future__ import annotations

from PySide6.QtWidgets import QApplication

from hyperfame.core.settings import SettingsStore
from hyperfame.modules.c_builder.host import CBuilderHost


def test_c_builder_builds_scene_and_keyframe_tabs_without_timeline_editor(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    host = CBuilderHost(SettingsStore(tmp_path / "settings.json"))
    labels = [host.tabs.tabText(index) for index in range(host.tabs.count())]

    assert "Scenes" in labels
    assert "Motion & Keyframes" in labels
    assert "Timeline Editing" not in labels
    assert "Timeline Builder" not in labels
    host.close()
    app.processEvents()
