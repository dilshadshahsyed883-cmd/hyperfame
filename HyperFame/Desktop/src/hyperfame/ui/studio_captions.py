"""Studio caption source selection and non-blocking Groq generation."""
from copy import deepcopy
from threading import Event

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QLabel, QSpinBox, QVBoxLayout)

from hyperfame.modules.headless_production.studio_captions import generate_captions

DEFAULTS = dict(narration=True, supporting=True, words=5, size=50,
                model="whisper-large-v3-turbo", language="en")


class CaptionDialog(QDialog):
    def __init__(self, previous, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Captions")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        values = {**DEFAULTS, **dict(previous)}
        self.narration = QCheckBox("Narration")
        self.supporting = QCheckBox("Supporting Clips")
        self.narration.setChecked(values["narration"])
        self.supporting.setChecked(values["supporting"])
        form.addRow("Sources", self.narration)
        form.addRow("", self.supporting)
        self.words = QSpinBox()
        self.words.setRange(3, 6)
        self.words.setValue(values["words"])
        form.addRow("Words per caption", self.words)
        self.size = QSpinBox()
        self.size.setRange(12, 160)
        self.size.setValue(values["size"])
        self.size.setSuffix(" px")
        form.addRow("Font size (1080p)", self.size)
        self.model = QComboBox()
        self.model.addItems(["whisper-large-v3-turbo", "whisper-large-v3"])
        self.model.setCurrentText(values["model"])
        form.addRow("Groq model", self.model)
        self.language = QComboBox()
        for label, value in [("English", "en"), ("Auto detect", ""), ("Urdu", "ur")]:
            self.language.addItem(label, value)
        self.language.setCurrentIndex(max(0, self.language.findData(values["language"])))
        form.addRow("Language", self.language)
        layout.addLayout(form)
        layout.addWidget(QLabel("Reuses existing narration section transcripts. Missing audio uses the Groq API key saved in Settings. Captions are editable.", wordWrap=True))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        def update():
            buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
                self.narration.isChecked() or self.supporting.isChecked())
        self.narration.toggled.connect(update)
        self.supporting.toggled.connect(update)
        update()
        layout.addWidget(buttons)

    def options(self):
        return dict(narration=self.narration.isChecked(), supporting=self.supporting.isChecked(),
                    words=self.words.value(), size=self.size.value(), model=self.model.currentText(),
                    language=self.language.currentData())


class CaptionWorker(QThread):
    progress = Signal(int, int)
    succeeded = Signal(object, int)
    failed = Signal(str)

    def __init__(self, root, document, options, key, parent=None):
        super().__init__(parent)
        self.root, self.document = root, deepcopy(document)
        self.options, self.key = dict(options), key
        self.cancel_event = Event()

    def run(self):
        try:
            result, count = generate_captions(self.root, self.document, self.options, self.key,
                cancel_event=self.cancel_event, progress=self.progress.emit)
            self.succeeded.emit(result, count)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.key = ""
