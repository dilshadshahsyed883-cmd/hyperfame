"""Compact Studio adjustment rows backed by native production transactions."""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QVBoxLayout, QWidget, QProgressDialog,
)

from hyperfame.ui.adjustment_numbers import number_display
from hyperfame.integrations.hyperframes.segments import hyperframes_track_state, set_hyperframes_tracks_enabled
from hyperfame.modules.headless_production.audio_adjustments import DEFAULT_AUDIO_SETTINGS

from hyperfame.modules.headless_production.adjustments import (
    FEATURES, apply_adjustments, catalogue, ANIMATION_FILTERS, animation_category,
    animation_shared_controls, animation_settings, canvas_shared_controls,
)


class AdjustmentDialog(QDialog):
    def __init__(self, feature, previous, options, parent=None):
        super().__init__(parent)
        self.setWindowTitle(feature)
        self.resize(540, 300 if feature in ("Transform", "Typography") else 620)
        layout = QVBoxLayout(self)
        hint = ("Select one or more controls. Only checked parameters are changed."
                if feature in ("Transform", "Visual Adjustments", "Typography")
                else "Select one or more presets. Effects stack; other presets cycle in timeline order.")
        if feature == "Transitions":
            hint = "Select transitions. Duration and Intensity apply to every selected preset."
        elif feature == "Animations":
            hint = "Select one or more animations. Shared controls apply to the selected presets."
        elif feature == "Visual Adjustments":
            hint = "Select Adjust to enable all controls. Uncheck any parameter you want to leave unchanged."
        elif feature == "Typography":
            hint = "Select Existing titles and captions to enable all typography controls."
        elif feature == "Canvas Presets":
            hint = "Select layouts. Shared Scale and Y Position apply to every selected preset."
        elif feature == "Canvas Effects":
            hint = "Background fills the empty canvas around the original picture. Overlay and Canvas Preset clips are skipped."
        layout.addWidget(QLabel(hint, wordWrap=True))
        self.feature = feature
        self.animation_controls = {}
        self.canvas_controls = {}
        self.animation_filter = None
        if feature == "Animations":
            self.animation_filter = QComboBox()
            self.animation_filter.addItems(ANIMATION_FILTERS)
            layout.addWidget(self.animation_filter)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        stack = QVBoxLayout(body)
        self.rows = []
        existing = dict(previous)
        manual = feature in ("Transform", "Visual Adjustments", "Typography")
        for row in catalogue(feature):
            group = QCheckBox(row["name"])
            group.setChecked(feature == "Transform" or row["id"] in existing)
            stack.addWidget(group)
            if feature == "Transform":
                # The dialog already identifies the single Transform group.
                # No redundant parent checkbox should hide the controls.
                group.hide()
            if feature in ("Transitions", "Animations", "Canvas Presets"):
                # These features use a single shared parameter panel.
                self.rows.append((row["id"], group, {}))
                continue
            details = QWidget()
            detail_layout = QVBoxLayout(details)
            detail_layout.setContentsMargins(0 if feature == "Transform" else 22, 0, 0, 6)
            primary = QFormLayout()
            detail_layout.addLayout(primary)
            advanced = QWidget()
            advanced_form = QFormLayout(advanced)
            advanced_form.setContentsMargins(0, 0, 0, 0)
            controls = {}
            params = row["params"]
            for i, spec in enumerate(params):
                form = advanced_form if feature not in ("Visual Adjustments", "Typography") and i >= 5 and len(params) > 5 else primary
                initial = existing.get(row["id"], {}).get(spec["key"], spec["default"])
                if spec.get("type") == "color":
                    field = QLineEdit(str(initial))
                    field.setPlaceholderText("#RRGGBB")
                    picker = QPushButton("Choose color")
                    picker.clicked.connect(lambda _, f=field: self.pick_color(f))
                    box = QHBoxLayout()
                    box.addWidget(field, 1)
                    box.addWidget(picker)
                    form.addRow(spec["label"], box)
                    controls[spec["key"]] = (None, field, None, initial)
                    continue
                display = number_display(spec, feature, initial)
                spin = QDoubleSpinBox()
                spin.setDecimals(display.decimals)
                spin.setRange(display.minimum, display.maximum)
                spin.setSingleStep(display.step)
                spin.setSuffix(" " + display.suffix if display.suffix else "")
                spin.setValue(display.display(initial))
                if manual:
                    enabled = QCheckBox(spec["label"].replace(" (px)", "") if display.suffix == "px" else spec["label"])
                    enabled.setChecked(spec["key"] in existing.get(row["id"], {}))
                    form.addRow(enabled, spin)
                    if feature in ("Transform", "Visual Adjustments", "Typography"):
                        # Show every value, and automatically opt in when the
                        # user edits it. Untouched controls stay unchecked.
                        spin.valueChanged.connect(lambda _, check=enabled: check.setChecked(True))
                    else:
                        spin.setVisible(enabled.isChecked())
                        enabled.toggled.connect(spin.setVisible)
                else:
                    enabled = None
                    label = spec["label"].replace(" (%)", "") if display.suffix == "%" else spec["label"]
                    form.addRow(label, spin)
                controls[spec["key"]] = (enabled, spin, display, initial)
            if len(params) > 5 and feature not in ("Visual Adjustments", "Typography"):
                more = QPushButton("Advanced controls")
                more.setCheckable(True)
                more.setChecked(any(p["key"] in existing.get(row["id"], {}) and
                                    (manual or existing[row["id"]][p["key"]] != p["default"]) for p in params[5:]))
                detail_layout.addWidget(more)
                detail_layout.addWidget(advanced)
                advanced.setVisible(more.isChecked())
                more.toggled.connect(advanced.setVisible)
            stack.addWidget(details)
            details.setVisible(group.isChecked() and bool(params))
            if params:
                group.toggled.connect(details.setVisible)
            if feature in ("Visual Adjustments", "Typography"):
                def select_all(checked, fields=controls):
                    for enabled, _, _, _ in fields.values():
                        if enabled is not None:
                            enabled.setChecked(checked)
                group.toggled.connect(select_all)
            self.rows.append((row["id"], group, controls))
        stack.addStretch()
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        if feature == "Animations":
            self.build_animation_controls(layout, previous)
            self.animation_filter.currentTextChanged.connect(self.filter_animations)
            for _, group, _ in self.rows:
                group.toggled.connect(self.filter_animations)
            self.filter_animations()
        if feature == "Canvas Presets":
            self.build_canvas_controls(layout, previous)
        self.duration = QDoubleSpinBox()
        self.duration.setDecimals(1)
        self.duration.setRange(.1, 10)
        self.duration.setSingleStep(.1)
        self.duration.setSuffix(" s")
        self.duration.setValue(options.get("duration", .5))
        self.intensity = QDoubleSpinBox()
        self.intensity.setDecimals(0)
        self.intensity.setRange(0, 100)
        self.intensity.setSingleStep(10)
        self.intensity.setSuffix(" %")
        self.intensity.setValue(options.get("intensity", 1) * 100)
        if feature == "Transitions":
            timing = QWidget()
            form = QFormLayout(timing)
            form.setContentsMargins(0, 0, 0, 0)
            form.addRow("Duration", self.duration)
            form.addRow("Intensity", self.intensity)
            layout.addWidget(timing)
            def update_timing(*_):
                timing.setVisible(any(group.isChecked() for _, group, _ in self.rows))
            for _, group, _ in self.rows:
                group.toggled.connect(update_timing)
            update_timing()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel |
                                   QDialogButtonBox.StandardButton.Reset)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Reset).clicked.connect(self.reset)
        layout.addWidget(buttons)

    def build_canvas_controls(self, layout, previous):
        self.canvas_panel = QWidget()
        form = QFormLayout(self.canvas_panel)
        form.setContentsMargins(0, 0, 0, 0)
        existing = dict(previous[0][1]) if previous else {}
        for spec in canvas_shared_controls():
            initial = existing.get(spec["key"], spec["default"])
            display = number_display(spec, "Canvas Presets", initial)
            spin = QDoubleSpinBox()
            spin.setDecimals(display.decimals)
            spin.setRange(display.minimum, display.maximum)
            spin.setSingleStep(display.step)
            spin.setSuffix(" " + display.suffix if display.suffix else "")
            spin.setValue(display.display(initial))
            form.addRow(spec["label"], spin)
            self.canvas_controls[spec["key"]] = (spin, display, initial)
        layout.addWidget(self.canvas_panel)
        def update_panel(*_):
            self.canvas_panel.setVisible(any(group.isChecked() for _, group, _ in self.rows))
        for _, group, _ in self.rows:
            group.toggled.connect(update_panel)
        update_panel()

    def build_animation_controls(self, layout, previous):
        self.animation_panel = QWidget()
        panel = QVBoxLayout(self.animation_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        panel.addLayout(form)
        self.path_controls = QWidget()
        path_form = QFormLayout(self.path_controls)
        path_form.setContentsMargins(0, 0, 0, 0)
        panel.addWidget(self.path_controls)
        self.path_toggle = QPushButton("Smart Motion scale controls")
        self.path_toggle.setCheckable(True)
        panel.insertWidget(1, self.path_toggle)
        self.path_toggle.toggled.connect(self.path_controls.setVisible)
        # Restore the shared values from the previous selection, even when
        # a basic preset was first and did not carry path-specific controls.
        existing = {}
        for _, settings in previous:
            for key, value in settings.items():
                existing.setdefault(key, value)
        for i, spec in enumerate(animation_shared_controls()):
            initial = existing.get(spec["key"], spec["default"])
            display = number_display(spec, "Animations", initial)
            spin = QDoubleSpinBox()
            spin.setDecimals(display.decimals)
            spin.setRange(display.minimum, display.maximum)
            spin.setSingleStep(display.step)
            spin.setSuffix(" " + display.suffix if display.suffix else "")
            spin.setValue(display.display(initial))
            (path_form if i >= 4 else form).addRow(spec["label"], spin)
            self.animation_controls[spec["key"]] = (spin, display, initial)
        self.path_toggle.setChecked(False)
        self.path_controls.hide()
        layout.addWidget(self.animation_panel)

    def filter_animations(self, *_):
        category = self.animation_filter.currentText()
        selected = []
        for ident, checkbox, _ in self.rows:
            checked = checkbox.isChecked()
            if checked:
                selected.append(ident)
            checkbox.setVisible(category == "All animations" or
                                (checked if category == "Selected" else animation_category(ident) == category))
        self.animation_panel.setVisible(bool(selected))
        any_path = any(animation_category(ident) == "Smart Motion" for ident in selected)
        self.animation_controls["intensity"][0].setEnabled(
            any(animation_category(ident) != "Basic" for ident in selected))
        self.path_toggle.setVisible(any_path)
        self.path_controls.setVisible(any_path and self.path_toggle.isChecked())

    def pick_color(self, field):
        initial = QColor(field.text())
        chosen = QColorDialog.getColor(initial if initial.isValid() else QColor("#ffffff"), self)
        if chosen.isValid():
            field.setText(chosen.name())

    def reset(self):
        for _, group, controls in self.rows:
            group.setChecked(self.feature == "Transform")
            for enabled, _, _, _ in controls.values():
                if enabled:
                    enabled.setChecked(False)

    @staticmethod
    def control_value(field, display, initial):
        if display is None:
            return field.text().strip()
        # Preserve exact native defaults/previous values even when a formatted
        # Qt spin box rounds them for display.
        if field.value() == display.display(initial):
            return initial
        return display.native(field.value())

    def selections(self):
        if self.feature == "Canvas Presets":
            shared = {key: self.control_value(*control) for key, control in self.canvas_controls.items()}
            return [(ident, dict(shared)) for ident, group, _ in self.rows if group.isChecked()]
        if self.feature == "Animations":
            shared = {key: self.control_value(*control)
                      for key, control in self.animation_controls.items()}
            return [(ident, animation_settings(ident, shared))
                    for ident, group, _ in self.rows if group.isChecked()]
        return [(ident, {key: self.control_value(field, display, initial)
                         for key, (enabled, field, display, initial) in controls.items()
                         if enabled is None or enabled.isChecked()})
                for ident, group, controls in self.rows if group.isChecked()
                and (self.feature not in ("Transform", "Visual Adjustments", "Typography") or any(
                    enabled.isChecked() for enabled, _, _, _ in controls.values() if enabled))]

    def options(self):
        return dict(duration=self.duration.value(), intensity=self.intensity.value() / 100)


class AudioAdjustmentsDialog(QDialog):
    def __init__(self, previous, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Audio Adjustments")
        self.resize(420, 250)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        values = {**DEFAULT_AUDIO_SETTINGS, **(dict(previous).get("audio", {}))}
        self.fields = {}
        for key, label in (("narration", "Narration volume"),
                           ("supporting", "Supporting clips volume"),
                           ("music", "Background music volume"),
                           ("ducked_music", "Music during supporting clips")):
            field = QDoubleSpinBox()
            field.setRange(0, 100)
            field.setDecimals(0)
            field.setSingleStep(5)
            field.setSuffix(" %")
            field.setValue(values[key] * 100)
            self.fields[key] = field
            if key == "ducked_music":
                self.ducking = QCheckBox("Enable music ducking")
                self.ducking.setChecked(values["ducking"])
                form.addRow(self.ducking)
                self.ducking.toggled.connect(field.setEnabled)
                field.setEnabled(self.ducking.isChecked())
            form.addRow(label, field)
        layout.addWidget(QLabel("Supporting videos: SnCn.mp4 (e.g. S1C2.mp4), or existing supporting role.", wordWrap=True))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel |
                                   QDialogButtonBox.StandardButton.Reset)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Reset).clicked.connect(self.reset)
        layout.addWidget(buttons)

    def reset(self):
        for key, field in self.fields.items():
            field.setValue(DEFAULT_AUDIO_SETTINGS[key] * 100)
        self.ducking.setChecked(DEFAULT_AUDIO_SETTINGS["ducking"])

    def selections(self):
        return [("audio", {**{key: field.value() / 100 for key, field in self.fields.items()},
                           "ducking": self.ducking.isChecked()})]

    def options(self):
        return {}


STUDIO_FEATURES = (*FEATURES, "Captions")


class AdjustmentsPanel(QWidget):
    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        self.rows = {}
        self.caption_worker = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        grid = QGridLayout()
        grid.setColumnStretch(4, 1)
        for i, label in enumerate(("Feature", "Images", "Videos", "Supporting Clips", "Controls", "")):
            grid.addWidget(QLabel(label), 0, i)
        for i, feature in enumerate(STUDIO_FEATURES, 1):
            feature_button = QPushButton(feature)
            images, videos, supporting = QCheckBox(), QCheckBox(), QCheckBox()
            for checkbox, category in ((images, "Images"), (videos, "Videos"), (supporting, "Supporting Clips")):
                checkbox.setAccessibleName(f"{feature}: {category}")
            supporting.setChecked(True)
            images.setChecked(True)
            videos.setChecked(True)
            if feature in ("Audio Adjustments", "Captions"):
                images.hide()
                videos.hide()
                supporting.hide()
            summary = QLabel("Configure audio volumes and music ducking" if feature == "Audio Adjustments"
                             else "Select narration and supporting clips" if feature == "Captions"
                             else "Select presets or controls")
            apply = QPushButton("Generate" if feature == "Captions" else "Apply All")
            self.rows[feature] = dict(button=feature_button, images=images, videos=videos, supporting=supporting,
                                     summary=summary, apply=apply, selections=[], options={})
            for column, widget in enumerate((feature_button, images, videos, supporting, summary, apply)):
                grid.addWidget(widget, i, column)
            feature_button.clicked.connect(lambda _, f=feature: self.configure(f))
            images.toggled.connect(lambda _, f=feature: self.update_row(f))
            videos.toggled.connect(lambda _, f=feature: self.update_row(f))
            supporting.toggled.connect(lambda _, f=feature: self.update_row(f))
            apply.clicked.connect(lambda _, f=feature: self.apply(f))
        # Track-level control, independent of the HyperFrames composition engine.
        hyperframe_row = len(STUDIO_FEATURES) + 1
        hyperframe_title = QLabel("HyperFrame")
        hyperframe_title.setObjectName("SectionTitle")
        self.hyperframe_enabled = QCheckBox("Enable track")
        self.hyperframe_enabled.setAccessibleName("Enable HyperFrame timeline tracks")
        self.hyperframe_summary = QLabel()
        self.hyperframe_summary.setObjectName("Muted")
        grid.addWidget(hyperframe_title, hyperframe_row, 0)
        grid.addWidget(self.hyperframe_enabled, hyperframe_row, 4, Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(self.hyperframe_summary, hyperframe_row, 5)
        self.hyperframe_enabled.toggled.connect(self.toggle_hyperframe_tracks)
        layout.addLayout(grid)
        self.status = QLabel("Open a project to apply adjustments.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch()
        context.projectChanged.connect(self.project_changed)
        context.projectUpdated.connect(lambda *_: self.update_rows())
        self.update_rows()

    def project_changed(self, root, document):
        for row in self.rows.values():
            row["selections"] = []
            row["options"] = {}
            row["summary"].setText("Select presets or controls")
        audio = self.rows["Audio Adjustments"]
        saved = (document or {}).get("metadata", {}).get("studio_audio_adjustments")
        if saved:
            audio["selections"] = [("audio", saved)]
        self.audio_summary(audio)
        captions = self.rows["Captions"]
        captions["options"] = (document or {}).get("metadata", {}).get("studio_caption_settings", {})
        self.caption_summary()
        self.status.setText("Select a feature." if document else "Open a project to apply adjustments.")
        self.update_rows()

    @staticmethod
    def audio_summary(row):
        settings = dict(row["selections"]).get("audio")
        row["summary"].setText(
            f'Narration {settings["narration"]:.0%}  |  Supporting {settings["supporting"]:.0%}  |  '
            f'Music {settings["music"]:.0%}  |  Ducking '
            + (f'{min(settings["music"], settings["ducked_music"]):.0%}' if settings["ducking"] else "Off")
            if settings else "Configure audio volumes and music ducking")

    def update_row(self, feature):
        row = self.rows[feature]
        if feature == "Captions":
            ready = self.context.is_open and self.caption_worker is None
            row["button"].setEnabled(ready)
            row["apply"].setEnabled(ready and bool(row["options"]))
            return
        row["button"].setEnabled(self.context.is_open)
        row["apply"].setEnabled(self.context.is_open and bool(row["selections"]) and
                                (feature == "Audio Adjustments" or row["images"].isChecked() or row["videos"].isChecked()
                                 or row["supporting"].isChecked()))

    def update_rows(self):
        for feature in STUDIO_FEATURES:
            self.update_row(feature)
        document = self.context.document
        enabled, tracks, segments = hyperframes_track_state(document) if document else (False, 0, 0)
        with QSignalBlocker(self.hyperframe_enabled):
            self.hyperframe_enabled.setChecked(enabled)
            self.hyperframe_enabled.setEnabled(self.context.is_open)
        self.hyperframe_summary.setText(
            f"{segments} segment{'s' if segments != 1 else ''} · {tracks} track{'s' if tracks != 1 else ''}"
            if document else "No project")

    def toggle_hyperframe_tracks(self, enabled):
        if not self.context.is_open:
            return
        try:
            updated = set_hyperframes_tracks_enabled(self.context.document, enabled)
            self.context.replace_document_undoable(updated, "Enable HyperFrame tracks" if enabled else "Disable HyperFrame tracks")
            self.status.setText("HyperFrame tracks enabled." if enabled else "HyperFrame tracks hidden and muted.")
        except (OSError, ValueError, RuntimeError) as exc:
            self.update_rows()
            QMessageBox.warning(self, "HyperFrame", str(exc))

    def caption_summary(self):
        row = self.rows["Captions"]
        options = row["options"]
        sources = [name for key, name in (("narration", "Narration"), ("supporting", "Supporting Clips"))
                   if options.get(key)]
        row["summary"].setText(" + ".join(sources) + f' · {options["words"]} words' if sources
                               else "Select narration and supporting clips")

    def configure(self, feature):
        row = self.rows[feature]
        if feature == "Captions":
            from hyperfame.ui.studio_captions import CaptionDialog
            dialog = CaptionDialog(row["options"], self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                row["options"] = dialog.options()
                self.caption_summary()
                self.update_row(feature)
            return
        try:
            dialog = (AudioAdjustmentsDialog(row["selections"], self) if feature == "Audio Adjustments"
                      else AdjustmentDialog(feature, row["selections"], row["options"], self))
            if dialog.exec() == QDialog.DialogCode.Accepted:
                row["selections"] = dialog.selections()
                row["options"] = dialog.options()
                row["summary"].setText(f'{len(row["selections"])} selected' if row["selections"]
                                       else "Select presets or controls")
                if feature == "Audio Adjustments":
                    self.audio_summary(row)
                self.update_row(feature)
        except Exception as exc:
            QMessageBox.warning(self, feature, str(exc))

    def generate_captions(self):
        from hyperfame.modules.ai_video_studio.services.secure_settings import load_groq_key
        from hyperfame.modules.headless_production.engine import project_revision
        from hyperfame.modules.headless_production.studio_captions import caption_sources
        from hyperfame.ui.studio_captions import CaptionWorker
        if self.caption_worker is not None or not self.context.is_open:
            return
        options = self.rows["Captions"]["options"]
        try:
            key = load_groq_key()
            if not key:
                raise ValueError("Save your Groq API key in Settings first.")
            sources = caption_sources(self.context.document, options)
            if not sources:
                raise ValueError("No audible clips match the caption source selection.")
            if QMessageBox.question(self, "Generate captions",
                    f"Send audio from {len(sources)} selected timeline clip(s) to Groq for transcription?") != QMessageBox.StandardButton.Yes:
                return
            root = self.context.root
            revision = project_revision(self.context.document)
            worker = CaptionWorker(root, self.context.document, options, key, self)
            self.caption_worker = worker
            progress = QProgressDialog("Generating captions…", "Cancel", 0, len(sources), self)
            progress.setWindowModality(Qt.WindowModality.WindowModal)
            progress.setMinimumDuration(0)
            progress.setAutoClose(False)
            progress.setAutoReset(False)
            progress.canceled.connect(worker.cancel_event.set)
            worker.progress.connect(lambda done, total: progress.setValue(done), Qt.ConnectionType.QueuedConnection)

            def succeeded(document, count):
                if worker.cancel_event.is_set():
                    self.status.setText("Caption generation cancelled.")
                    return
                try:
                    from hyperfame.core.project import load_project
                    if (self.context.root != root or self.context.document is None
                            or project_revision(self.context.document) != revision
                            or project_revision(load_project(root)[1]) != revision):
                        raise ValueError("Project changed during transcription. Generate captions again.")
                    self.context.replace_document_undoable(document, "Generate captions")
                    self.status.setText(f"Captions: {count} editable cues generated.")
                except Exception as exc:
                    QMessageBox.warning(self, "Captions", str(exc))

            def failed(message):
                if worker.cancel_event.is_set():
                    self.status.setText("Caption generation cancelled.")
                else:
                    QMessageBox.warning(self, "Captions", message)

            def finished():
                progress.hide()
                progress.deleteLater()
                self.caption_worker = None
                self.update_rows()
                worker.deleteLater()

            worker.succeeded.connect(succeeded, Qt.ConnectionType.QueuedConnection)
            worker.failed.connect(failed, Qt.ConnectionType.QueuedConnection)
            worker.finished.connect(finished, Qt.ConnectionType.QueuedConnection)
            self.update_rows()
            progress.show()
            worker.start()
        except Exception as exc:
            QMessageBox.warning(self, "Captions", str(exc))

    def apply(self, feature):
        if feature == "Captions":
            self.generate_captions()
            return
        row = self.rows[feature]
        try:
            result = apply_adjustments(self.context.root, self.context.document, feature,
                                       row["selections"], row["images"].isChecked(),
                                       row["videos"].isChecked(), supporting=row["supporting"].isChecked(),
                                       **row["options"])
            # Reload the committed document without clearing row configuration.
            from hyperfame.core.project import load_project
            _, saved = load_project(self.context.root)
            self.context.replace_document(saved, persist=False)
            reports = result.get("operations", [])
            changed = sum(r.get("changedCount", int("clip" in r)) for r in reports)
            skipped = sum(r.get("skippedCount", 0) for r in reports)
            self.status.setText(f"{feature}: {changed} edits applied, {skipped} skipped. "
                                "Saved to timeline. GPU pixel verification requires rendering.")
        except Exception as exc:
            QMessageBox.warning(self, feature, str(exc))
