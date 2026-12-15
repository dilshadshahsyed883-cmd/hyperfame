"""Expose original AI Video Studio workflows as panels, not a nested app window."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QTabWidget, QVBoxLayout, QWidget, QMessageBox

from hyperfame.core.settings import SettingsStore


class AIStudioHost(QWidget):
    """Reuse the original production widgets inside HyperFame's single Studio shell."""

    def __init__(self, project_context, settings: SettingsStore | None = None, parent=None, render_jobs=None) -> None:
        super().__init__(parent)
        self.project_context = project_context
        self.render_jobs = render_jobs
        self._active_render_jobs: dict[str, str] = {}
        self.settings = settings or project_context.settings
        self._controller = None
        self.studio_widget = QTabWidget(self)
        self.studio_widget.setDocumentMode(True)
        self.export_widget = None
        self.settings_widget = None
        self.automation_control_widget = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.studio_widget)

        try:
            from .main import MainWindow

            controller = MainWindow()
            controller.setParent(self, Qt.WindowType.Widget)
            controller.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            controller.hide()
            self._controller = controller

            pages = [controller.stack.widget(index) for index in range(controller.stack.count())]
            if len(pages) < 6:
                raise RuntimeError("The original AI Video Studio page set is incomplete.")

            for index, page in enumerate(pages):
                page.setParent(None)
                if index == 0:
                    self.studio_widget.addTab(page, "Overview")
                elif index == 1:
                    self.studio_widget.addTab(page, "Project Setup")
                elif index == 2:
                    self.studio_widget.addTab(page, "Production Queue")
                elif index == 3:
                    self.export_widget = page
                elif index == 4:
                    self.settings_widget = page
                elif index == 5:
                    self._build_automation_controls(page)

            if self.export_widget is None or self.settings_widget is None or self.automation_control_widget is None:
                raise RuntimeError("The original production/export/settings panels could not be extracted.")

            # Original buttons call navigate(); route them into the visible Studio tabs.
            controller.navigate = self.navigate
            self._install_project_bridge()
            self._install_job_tracking()
            self.project_context.projectChanged.connect(self.set_active_project)
            self.project_context.projectUpdated.connect(self._on_project_updated)
            if self.project_context.is_open:
                self.set_active_project(self.project_context.root, self.project_context.document)
            else:
                self.set_active_project(None, None)
        except Exception as exc:
            message = QLabel(
                "The original AI Video Studio production workflow could not be loaded.\n\n"
                "Install the desktop integration requirements and review the import error:\n"
                f"{type(exc).__name__}: {exc}"
            )
            message.setWordWrap(True)
            message.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.studio_widget.addTab(message, "Production unavailable")
            self.export_widget = QLabel("The FFmpeg export panel is unavailable until the AI Video Studio module loads.")
            self.settings_widget = QWidget(self)
            self.automation_control_widget = QWidget(self)

    def _build_automation_controls(self, original_panel: QWidget) -> None:
        wrapper = QWidget(self)
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(8, 8, 8, 8)
        enabled = bool(self.settings.get("automation_control.enabled", False))
        self.automation_enabled = QCheckBox("Enable PowerShell MCP automation controls")
        self.automation_enabled.setChecked(enabled)
        self.automation_enabled.toggled.connect(self._set_automation_enabled)
        layout.addWidget(self.automation_enabled)
        permissions = QLabel(
            "Tool approval: prompt before tool calls. File changes require confirmation; "
            "autonomous workflows remain allowlisted."
        )
        permissions.setWordWrap(True)
        permissions.setStyleSheet("color: #929bb1; padding: 4px 2px;")
        layout.addWidget(permissions)
        original_panel.setEnabled(enabled)
        layout.addWidget(original_panel, 1)
        self.automation_control_widget = wrapper

    def _set_automation_enabled(self, enabled: bool) -> None:
        self.settings.set("automation_control.enabled", bool(enabled))
        if not enabled and self._controller is not None:
            stop_tunnel = getattr(self._controller, "_stop_mcp_tunnel", None)
            if callable(stop_tunnel):
                stop_tunnel()
        if self.automation_control_widget is not None:
            content = self.automation_control_widget.layout().itemAt(2).widget()
            if content is not None:
                content.setEnabled(bool(enabled))

    def _install_project_bridge(self) -> None:
        controller = self._controller
        controller.project_context = self.project_context
        controller.navigate = self.navigate

        for callback_name in ("on_render_finished", "on_pipeline_finished"):
            original_callback = getattr(controller, callback_name, None)
            if original_callback is None:
                continue

            def refresh_after_output(*args, _callback=original_callback, **kwargs):
                _callback(*args, **kwargs)
                if self.project_context.is_open:
                    self.project_context.replace_document(
                        self.project_context.document, persist=False
                    )

            setattr(controller, callback_name, refresh_after_output)
    def _install_job_tracking(self) -> None:
        if self.render_jobs is None or self._controller is None:
            return
        controller = self._controller

        def connect_worker(kind: str, operation: str, previous_thread) -> None:
            thread = getattr(controller, f"{kind}_thread", None)
            worker = getattr(controller, f"{kind}_worker", None)
            if thread is None or thread is previous_thread or worker is None or not thread.isRunning():
                return
            root = str(self.project_context.root or "")
            job_id = self.render_jobs.create("ffmpeg", operation, root, status="running", message="Starting")
            self._active_render_jobs[kind] = job_id
            worker.progress.connect(lambda event, ident=job_id: self._record_worker_progress(ident, event))
            worker.failed.connect(lambda error, ident=job_id: self._record_worker_failure(ident, error))

        original_render = controller.start_render
        def start_render(*_args, **kwargs):
            previous = getattr(controller, "render_thread", None)
            result = original_render(**kwargs)
            connect_worker("render", "render", previous)
            return result
        controller.start_render = start_render
        if hasattr(controller, "render_button"):
            try:
                controller.render_button.clicked.disconnect()
            except RuntimeError:
                pass
            controller.render_button.clicked.connect(start_render)

        original_pipeline = controller.start_pipeline
        def start_pipeline(*_args, **kwargs):
            previous = getattr(controller, "pipeline_thread", None)
            result = original_pipeline(**kwargs)
            connect_worker("pipeline", "production pipeline", previous)
            return result
        controller.start_pipeline = start_pipeline
        if hasattr(controller, "pipeline_start_button"):
            try:
                controller.pipeline_start_button.clicked.disconnect()
            except RuntimeError:
                pass
            controller.pipeline_start_button.clicked.connect(start_pipeline)

        original_cancel = controller.cancel_pipeline
        def cancel_pipeline(*_args, **kwargs):
            job_id = self._active_render_jobs.get("pipeline")
            if job_id:
                self.render_jobs.update(job_id, status="cancelling", message="Cancellation requested")
            return original_cancel(**kwargs)
        controller.cancel_pipeline = cancel_pipeline
        if hasattr(controller, "pipeline_cancel_button"):
            try:
                controller.pipeline_cancel_button.clicked.disconnect()
            except RuntimeError:
                pass
            controller.pipeline_cancel_button.clicked.connect(cancel_pipeline)

        original_preview = controller.open_export_preview
        def open_export_preview(result, preview_file, final_file, completion=None):
            kind = "pipeline" if self._active_render_jobs.get("pipeline") else "render"
            job_id = self._active_render_jobs.get(kind)
            if job_id:
                self._record_preview_ready(job_id)
            def completed(accepted, exported_path=None):
                if job_id:
                    self.render_jobs.update(
                        job_id,
                        status="completed" if accepted else "cancelled",
                        progress=100 if accepted else None,
                        message="Export completed" if accepted else "Preview declined; export cancelled",
                        output_path=str(exported_path or ""),
                    )
                    if self._active_render_jobs.get(kind) == job_id:
                        self._active_render_jobs.pop(kind, None)
                if completion:
                    completion(accepted, exported_path)
            return original_preview(result, preview_file, final_file, completed)
        controller.open_export_preview = open_export_preview

    def _record_worker_progress(self, job_id: str, event) -> None:
        if not isinstance(event, dict):
            return
        done, total = event.get("done"), event.get("total")
        progress = None
        if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0:
            progress = max(0.0, min(99.0, float(done) * 100.0 / float(total)))
        message = " · ".join(str(value) for value in (event.get("stage"), event.get("status"), event.get("message")) if value)
        changes = {"message": message or "Rendering"}
        if progress is not None:
            changes["progress"] = progress
        self.render_jobs.update(job_id, **changes)

    def _record_worker_failure(self, job_id: str, error: str) -> None:
        status = "cancelled" if "cancel" in str(error).casefold() else "failed"
        self.render_jobs.update(job_id, status=status, error=str(error), message="FFmpeg job did not complete")

    def _record_preview_ready(self, job_id: str) -> None:
        job = self.render_jobs.get(job_id)
        if job is not None and job.status not in {"failed", "cancelled"}:
            self.render_jobs.update(job_id, progress=100, message="Preview ready · awaiting export confirmation")
    def _on_project_updated(self, root, document) -> None:
        self._refresh_ffmpeg_capability(root)

    def _refresh_ffmpeg_capability(self, root=None) -> None:
        controller = self._controller
        if controller is None or not hasattr(controller, "render_button"):
            return
        project_root = Path(root) if root else self.project_context.root
        if project_root is None:
            ready, missing = False, ["active HyperFame project"]
        else:
            from .engines.video_renderer import check_render_capability
            ready, missing = check_render_capability(project_root)
        ready = not missing
        controller.render_button.setEnabled(ready)
        if hasattr(controller, "render_status"):
            if ready:
                controller.render_status.setText(
                    "Ready · original AI Video Studio FFmpeg export. This legacy renderer uses production artifacts, "
                    "not C Builder scene timing or native keyframes."
                )
            else:
                controller.render_status.setText("Not ready · missing " + ", ".join(missing))
        controller.render_button.setToolTip(
            "Renders the original AI Video Studio pipeline output; native C Builder timeline/keyframes are not mapped by this renderer."
        )
    def set_active_project(self, root, document) -> None:
        if self._controller is None:
            return
        controller = self._controller
        if not root or not document:
            if hasattr(controller, "overview_project_label"):
                controller.overview_project_label.setText("No active project selected.")
            if hasattr(controller, "overview_queue_label"):
                controller.overview_queue_label.setText(f"{len(getattr(controller, 'queue_jobs', []))} jobs queued.")
            controller.folder.clear()
            controller.pipeline_project_path.clear()
            controller.render_project_path.clear()
            controller.folder.setReadOnly(True)
            controller.project_name.setReadOnly(True)
            self._refresh_ffmpeg_capability(None)
            return

        metadata = document.get("metadata", {})
        saved = metadata.get("ai_video_studio", {}) if isinstance(metadata, dict) else {}
        if not isinstance(saved, dict):
            saved = {}
        legacy_path = Path(root) / "project.json"
        if legacy_path.is_file():
            try:
                legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
                if isinstance(legacy, dict):
                    saved = {**saved, **legacy}
            except (OSError, ValueError):
                pass

        if hasattr(controller, "overview_project_label"):
            controller.overview_project_label.setText(f"{document.get('title') or Path(root).name}\n{root}")
        if hasattr(controller, "overview_queue_label"):
            controller.overview_queue_label.setText(f"{len(getattr(controller, 'queue_jobs', []))} jobs queued.")
        controller.project_name.setText(str(document.get("title") or Path(root).name))
        controller.project_name.setReadOnly(True)
        controller.folder.setText(str(root))
        controller.folder.setReadOnly(True)
        controller.script.setPlainText(str(saved.get("script") or ""))
        links = saved.get("youtube_links", [])
        controller.links.setPlainText("\n".join(str(item) for item in links) if isinstance(links, list) else "")
        for field_name, key in (("voice", "voice"), ("ratio", "aspect_ratio"), ("quality", "resolution")):
            combo = getattr(controller, field_name, None)
            value = str(saved.get(key) or "")
            if combo is not None and value:
                index = combo.findText(value)
                if index >= 0:
                    combo.setCurrentIndex(index)
        if hasattr(controller, "pipeline_project_path"):
            controller.pipeline_project_path.setText(str(root))
        if hasattr(controller, "render_project_path"):
            controller.render_project_path.setText(str(root))
        self._refresh_ffmpeg_capability(root)

    def navigate(self, index: int) -> None:
        if index in (0, 1, 2):
            self.studio_widget.setCurrentIndex(index)

    def closeEvent(self, event) -> None:
        if self._controller is not None:
            controller = self._controller
            pipeline_thread = getattr(controller, "pipeline_thread", None)
            if pipeline_thread is not None and pipeline_thread.isRunning():
                cancel = getattr(controller, "cancel_pipeline", None)
                if callable(cancel):
                    cancel()
                QMessageBox.information(
                    self, "Production still running",
                    "Pipeline cancellation was requested. Wait for it to finish, then close HyperFame.",
                )
                event.ignore()
                return
            render_thread = getattr(controller, "render_thread", None)
            if render_thread is not None and render_thread.isRunning():
                QMessageBox.information(
                    self, "Render still running",
                    "The original FFmpeg render cannot be cancelled. Wait for it to finish, then close HyperFame.",
                )
                event.ignore()
                return
            if not controller.close():
                event.ignore()
                return
        super().closeEvent(event)
