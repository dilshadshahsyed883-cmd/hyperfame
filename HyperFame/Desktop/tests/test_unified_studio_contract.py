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
    assert '"HyperFrame"' in navigation
    assert navigation.index('"Studio"') < navigation.index('"HyperFrame"')


def test_studio_uses_one_project_context_and_one_preview_surface():
    source = (SOURCE / "ui" / "studio_workspace.py").read_text(encoding="utf-8")
    assert "project_context" in source
    assert "BrowserPreviewPanel" in source
    assert 'addTab(self.browser_preview, "3. Preview")' in source
    assert "HyperFramesWorkspace" in source
    assert "GPUWorkerWorkspace" in source
    assert "self.engine_tabs" not in source
    assert '"Local Render": self.ai_video_studio.export_widget' in source
    assert '"HyperFrames Engine": self.hyperframes' not in source
    assert '"Prepare ZIP": self.gpu_worker' in source
    assert "self.export_rows" in source
    assert "self.render_jobs_panel" in source


def test_c_builder_uses_json_first_planner_without_exposing_legacy_editor_tabs():
    source = (SOURCE / "modules" / "c_builder" / "host.py").read_text(encoding="utf-8")
    assert 'self.tabs.hide()' in source
    assert 'self.json_workspace = self._build_json_workspace()' in source
    assert 'QLabel("Timeline JSON")' not in source
    assert 'QLabel("No timeline loaded.")' in source
    assert 'QPushButton("Import Timeline JSON")' in source
    assert "Motion & Keyframes" in source
    assert "Timeline Editing" not in source


def test_native_gpu_bundle_contract_uses_internal_packager():
    source = (SOURCE / "integrations" / "gpu_worker" / "bundle.py").read_text(encoding="utf-8")
    assert "from .packager import BundleError, pack, restore" in source
    assert "round_trip_verified" in source
