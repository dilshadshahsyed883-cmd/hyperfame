"""Compact Studio adjustment rows backed by native production transactions."""
from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from hyperfame.modules.headless_production.adjustments import (
    FEATURES, apply_adjustments, catalogue,
)


class AdjustmentDialog(QDialog):
    def __init__(self, feature, previous, options, parent=None):
        super().__init__(parent)
        self.setWindowTitle(feature)
        self.resize(540, 620)
        layout = QVBoxLayout(self)
        hint = ("Select one or more controls. Only checked parameters are changed."
                if feature in ("Transform", "Visual Adjustments", "Typography")
                else "Select one or more presets. Effects stack; other presets cycle in timeline order.")
        if feature == "Canvas Effects":
            hint = "Background fills the empty canvas around the original picture. Overlay and Canvas Preset clips are skipped."
        layout.addWidget(QLabel(hint, wordWrap=True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        stack = QVBoxLayout(body)
        self.rows = []
        existing = dict(previous)
        for row in catalogue(feature):
            group = QGroupBox(row["name"])
            group.setCheckable(True)
            group.setChecked(row["id"] in existing)
            form = QFormLayout(group)
            controls = {}
            for spec in row["params"]:
                if spec.get("type") == "color":
                    field = QLineEdit(str(existing.get(row["id"], {}).get(spec["key"], spec["default"])))
                    field.setPlaceholderText("#RRGGBB")
                    picker = QPushButton("Choose color")
                    picker.clicked.connect(lambda _, f=field: self.pick_color(f))
                    box = QHBoxLayout()
                    box.addWidget(field, 1)
                    box.addWidget(picker)
                    form.addRow(spec["label"], box)
                    controls[spec["key"]] = (None, field)
                    continue
                spin = QDoubleSpinBox()
                spin.setDecimals(4)
                spin.setRange(float(spec["min"]), float(spec["max"]))
                spin.setSingleStep(float(spec.get("step") or .01))
                spin.setValue(float(existing.get(row["id"], {}).get(spec["key"], spec["default"])))
                if feature in ("Transform", "Visual Adjustments", "Typography"):
                    enabled = QCheckBox(spec["label"])
                    enabled.setChecked(spec["key"] in existing.get(row["id"], {}))
                    form.addRow(enabled, spin)
                else:
                    enabled = None
                    form.addRow(spec["label"], spin)
                controls[spec["key"]] = (enabled, spin)
            stack.addWidget(group)
            self.rows.append((row["id"], group, controls))
        stack.addStretch()
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        self.duration = QDoubleSpinBox()
        self.duration.setRange(.1, 10)
        self.duration.setValue(options.get("duration", .5))
        self.intensity = QDoubleSpinBox()
        self.intensity.setRange(0, 1)
        self.intensity.setSingleStep(.05)
        self.intensity.setValue(options.get("intensity", 1))
        if feature == "Transitions":
            form = QFormLayout()
            form.addRow("Duration (seconds)", self.duration)
            form.addRow("Intensity", self.intensity)
            layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel |
                                   QDialogButtonBox.StandardButton.Reset)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Reset).clicked.connect(self.reset)
        layout.addWidget(buttons)

    def pick_color(self, field):
        initial = QColor(field.text())
        chosen = QColorDialog.getColor(initial if initial.isValid() else QColor("#ffffff"), self)
        if chosen.isValid():
            field.setText(chosen.name())

    def reset(self):
        for _, group, controls in self.rows:
            group.setChecked(False)
            for enabled, _ in controls.values():
                if enabled:
                    enabled.setChecked(False)

    def selections(self):
        return [(ident, {key: spin.text().strip() if isinstance(spin, QLineEdit) else spin.value()
                         for key, (enabled, spin) in controls.items()
                         if enabled is None or enabled.isChecked()})
                for ident, group, controls in self.rows if group.isChecked()]


class AdjustmentsPanel(QWidget):
    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        self.rows = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        grid = QGridLayout()
        grid.setColumnStretch(3, 1)
        for i, label in enumerate(("Feature", "Images", "Videos", "Controls", "")):
            grid.addWidget(QLabel(label), 0, i)
        for i, feature in enumerate(FEATURES, 1):
            feature_button = QPushButton(feature)
            images, videos = QCheckBox(), QCheckBox()
            images.setChecked(True)
            videos.setChecked(True)
            summary = QLabel("Select presets or controls")
            apply = QPushButton("Apply All")
            self.rows[feature] = dict(button=feature_button, images=images, videos=videos,
                                     summary=summary, apply=apply, selections=[], options={})
            for column, widget in enumerate((feature_button, images, videos, summary, apply)):
                grid.addWidget(widget, i, column)
            feature_button.clicked.connect(lambda _, f=feature: self.configure(f))
            images.toggled.connect(lambda _, f=feature: self.update_row(f))
            videos.toggled.connect(lambda _, f=feature: self.update_row(f))
            apply.clicked.connect(lambda _, f=feature: self.apply(f))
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
        self.status.setText("Select a feature." if document else "Open a project to apply adjustments.")
        self.update_rows()

    def update_row(self, feature):
        row = self.rows[feature]
        row["button"].setEnabled(self.context.is_open)
        row["apply"].setEnabled(self.context.is_open and bool(row["selections"]) and
                                (row["images"].isChecked() or row["videos"].isChecked()))

    def update_rows(self):
        for feature in FEATURES:
            self.update_row(feature)

    def configure(self, feature):
        row = self.rows[feature]
        try:
            dialog = AdjustmentDialog(feature, row["selections"], row["options"], self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                row["selections"] = dialog.selections()
                row["options"] = dict(duration=dialog.duration.value(), intensity=dialog.intensity.value())
                row["summary"].setText(f'{len(row["selections"])} selected' if row["selections"]
                                       else "Select presets or controls")
                self.update_row(feature)
        except Exception as exc:
            QMessageBox.warning(self, feature, str(exc))

    def apply(self, feature):
        row = self.rows[feature]
        try:
            result = apply_adjustments(self.context.root, self.context.document, feature,
                                       row["selections"], row["images"].isChecked(),
                                       row["videos"].isChecked(), **row["options"])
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
