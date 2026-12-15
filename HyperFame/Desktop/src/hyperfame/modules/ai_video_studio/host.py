"""Expose original AI Video Studio workflows as panels, not a nested app window."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QTabWidget, QVBoxLayout, QWidget, QMessageBox

from hyperfame.core.settings import SettingsStore


class AIStudioHost(QWidget):
    """Reuse the original production widgets inside HyperFame's single Studio shell."""

    def __init__(self, project_context, settings: SettingsStore | None = None, parent=None) -> None:
        super().__init__(parent)
        self.project_context = project_context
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
            self.project_context.projectChanged.connect(self.set_active_project)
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
        original_panel.setEnabled(enabled)
        layout.addWidget(original_panel, 1)
        self.automation_control_widget = wrapper

    def _set_automation_enabled(self, enabled: bool) -> None:
        self.settings.set("automation_control.enabled", bool(enabled))
        if self.automation_control_widget is not None:
            content = self.automation_control_widget.layout().itemAt(1).widget()
            if content is not None:
                content.setEnabled(bool(enabled))

    def _install_project_bridge(self) -> None:
        controller = self._controller
        original_save = controller.save_project

        def save_active_project() -> None:
            if not self.project_context.is_open:
                QMessageBox.information(
                    controller, "Open a HyperFame project",
                    "Create or open the active HyperFame project before saving AI Video Studio settings.",
                )
                return
            original_save()
            self._sync_legacy_project_data()

        controller.save_project = save_active_project

        for callback_name in ("on_render_finished", "on_pipeline_finished"):
            original_callback = getattr(controller, callback_name, None)
            if original_callback is None:
                continue

            def refresh_after_output(*args, _callback=original_callback, **kwargs):
                _callback(*args, **kwargs)
                if self.project_context.is_open:
                    try:
                        self.project_context.refresh()
                    except (OSError, ValueError):
                        pass

            setattr(controller, callback_name, refresh_after_output)

    def _sync_legacy_project_data(self) -> None:
        if not self.project_context.is_open:
            return
        root = self.project_context.root
        legacy_file = root / "project.json"
        if not legacy_file.is_file():
            return
        try:
            legacy = json.loads(legacy_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        document = self.project_context.document
        metadata = document.setdefault("metadata", {})
        metadata["ai_video_studio"] = {
            key: legacy.get(key)
            for key in ("project_name", "script", "youtube_links", "voice", "aspect_ratio", "resolution")
        }
        self.project_context.replace_document(document, persist=True)

    def set_active_project(self, root, document) -> None:
        if self._controller is None:
            return
        controller = self._controller
        if not root or not document:
            controller.folder.clear()
            controller.pipeline_project_path.clear()
            controller.render_project_path.clear()
            controller.folder.setReadOnly(True)
            controller.project_name.setReadOnly(True)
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

    def navigate(self, index: int) -> None:
        if index in (0, 1, 2):
            self.studio_widget.setCurrentIndex(index)

    def closeEvent(self, event) -> None:
        if self._controller is not None and not self._controller.close():
            event.ignore()
            return
        super().closeEvent(event)
