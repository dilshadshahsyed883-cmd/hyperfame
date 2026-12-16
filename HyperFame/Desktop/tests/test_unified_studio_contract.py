from __future__ import annotations

from pathlib import Path


DESKTOP = Path(__file__).resolve().parents[1]
SOURCE = DESKTOP / "src" / "hyperfame"


def test_main_navigation_contains_only_app_level_destinations():
    source = (SOURCE / "ui" / "main_window.py").read_text(encoding="utf-8")
    start = source.index("NAVIGATION = [")
    end = source.index("]", start)
    navigation = source[start:end]
    assert '"Projects"' in navigation
    assert '"Studio"' in navigation
    assert '"Settings"' in navigation
    assert '"Logs"' in navigation
    assert "Timeline Editor" not in navigation
    assert "PowerShell MCP" not in navigation
    assert '"C Builder"' not in navigation
    assert '"HyperFrames"' not in navigation


def test_studio_uses_one_project_context_and_one_preview_surface():
    source = (SOURCE / "ui" / "studio_workspace.py").read_text(encoding="utf-8")
    assert "project_context" in source
    assert "BrowserPreviewPanel" in source
    assert 'addTab(self.browser_preview, "2. Preview")' in source
    assert "HyperFramesWorkspace" in source
    assert "GPUWorkerWorkspace" in source
    assert "self.engine_tabs" in source
    assert 'addTab(self.ai_video_studio.export_widget, "Local Render")' in source


def test_c_builder_scene_ui_does_not_expose_multitrack_editor():
    source = (SOURCE / "modules" / "c_builder" / "host.py").read_text(encoding="utf-8")
    assert 'self.tabs.addTab(self.timeline_tab, "Scenes")' in source
    assert '["Scene", "Media", "Type", "Duration", "Label"]' in source
    assert "Motion & Keyframes" in source
    assert "Move Scene Up" in source
    assert "Timeline Editing" not in source
    assert "Trim Scene" not in source
    assert "Split Scene" not in source
    assert '("Add Track", self._add_track)' not in source


def test_original_gpu_bundle_contract_remains_adapter_based():
    source = (SOURCE / "integrations" / "gpu_worker" / "bundle.py").read_text(encoding="utf-8")
    assert "from cloud_render.scenebuilder.project_bundle import pack, restore" in source
    assert "round_trip_verified" in source
