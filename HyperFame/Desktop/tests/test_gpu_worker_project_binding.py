from __future__ import annotations

from PySide6.QtWidgets import QApplication

from hyperfame.core.settings import SettingsStore
from hyperfame.integrations.gpu_worker.page import GPUWorkerPage


def test_prepared_gpu_bundle_is_bound_to_active_project_revision(tmp_path):
    app = QApplication.instance() or QApplication([])
    project_root = tmp_path / "project"
    project_root.mkdir()
    project = {"project_id": "project-1", "title": "GPU Project", "schema_version": 1}
    page = GPUWorkerPage(SettingsStore(tmp_path / "settings.json"), lambda: (project_root, project))

    bundle = tmp_path / "project-gpu.zip"
    bundle.write_bytes(b"test zip")
    page.bundle_path = str(bundle)
    page.bundle_project_root = str(project_root.resolve())
    page.bundle_project_fingerprint = page._project_fingerprint(project)

    page.set_active_project(project_root, project)
    assert page._bundle_matches_active_project()
    assert page.prepare_button.isEnabled()

    bridge_project = {**project, "metadata": {"concat_bridge": {"media_map": {"asset-1": "media-1"}}}}
    page.set_active_project(project_root, bridge_project)
    assert not page._bundle_matches_active_project()

    edited_project = {**project, "timeline": {"version": 1, "fps": 30, "duration": 2, "tracks": [], "clips": []}}
    page.set_active_project(project_root, edited_project)
    assert not page._bundle_matches_active_project()
    assert page.prepare_button.isEnabled()

    creative_change = {
        **project,
        "metadata": {
            "creative_assets": {
                "gpu_caption_request": {
                    "sourceClipId": "audio-1",
                    "model": "turbo",
                    "wordTimestamps": True,
                }
            }
        },
    }
    page.set_active_project(project_root, creative_change)
    assert not page._bundle_matches_active_project()


def test_edit_during_preparation_keeps_outdated_warning(tmp_path, monkeypatch):
    import hyperfame.integrations.gpu_worker.page as gpu_page
    app = QApplication.instance() or QApplication([])
    project = {"schema_version": 1, "title": "Scene"}
    page = GPUWorkerPage(SettingsStore(tmp_path / "settings.json"), lambda: (tmp_path, project))
    path = tmp_path / "prepared.zip"
    monkeypatch.setattr(gpu_page, "unique_storage_path", lambda name: path)

    def finish_after_edit(operation, success):
        project["timeline"] = {"duration": 99}
        path.write_bytes(b"test")
        success({"path": str(path), "files": 1, "references": 1})

    monkeypatch.setattr(page, "_run_task", finish_after_edit)
    page._prepare_bundle()
    assert "outdated" in page.bundle_status.text()
    assert "ZIP ready" not in page.progress_label.text()
