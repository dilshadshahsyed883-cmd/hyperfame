from __future__ import annotations

from PySide6.QtWidgets import QApplication

from hyperfame.core.settings import SettingsStore
from hyperfame.modules.c_builder.host import CBuilderHost


def test_c_builder_builds_scene_and_keyframe_tabs_without_timeline_editor(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    host = CBuilderHost(SettingsStore(tmp_path / "settings.json"))
    assert host.tabs.isHidden()
    assert not host.json_workspace.isHidden()
    assert host.import_timeline_json_button.text() == "Import Timeline JSON"
    assert host.json_timeline_status.text() == "No timeline loaded."
    host.close()
    app.processEvents()
