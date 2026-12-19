"""Native Edge TTS section studio hosted inside the HyperFame workspace."""

from __future__ import annotations

from hyperfame.core.diagnostic_logs import event as diagnostic_event
import asyncio
import json
import tempfile
import threading
from pathlib import Path

from hyperfame.core.cache import app_cache_dir

from PySide6.QtCore import QObject, QThread, QUrl, Signal, Qt, QLocale
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QInputDialog,
    QPushButton, QSpinBox, QTextEdit, QVBoxLayout, QWidget,
    QSplitter, QTabWidget, QListWidget, QListWidgetItem, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QSizePolicy,
)



class _VoiceCatalogWorker(QObject):
    finished = Signal(list)
    failed = Signal(str)

    def run(self):
        try:
            from hyperfame.modules.ai_video_studio.engines.tts_engine import list_voices
            self.finished.emit(asyncio.run(list_voices()))
        except Exception as exc:
            self.failed.emit(str(exc))


class _PreviewWorker(QObject):
    ready = Signal(str)
    failed = Signal(str)

    def __init__(self, voice: str, destination: Path):
        super().__init__()
        self.voice = voice
        self.destination = destination

    def run(self):
        try:
            import edge_tts
            self.destination.parent.mkdir(parents=True, exist_ok=True)
            async def create():
                communicate = edge_tts.Communicate(
                    "Hello. This is a preview of your selected Edge TTS voice.",
                    self.voice,
                )
                await communicate.save(str(self.destination))
            asyncio.run(create())
            if not self.destination.is_file() or self.destination.stat().st_size < 1024:
                raise RuntimeError("The voice preview audio was incomplete.")
            self.ready.emit(str(self.destination))
        except Exception as exc:
            self.failed.emit(str(exc))


class _NarrationWorker(QObject):
    progress = Signal(dict)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, project_root: Path, script: str, voice: str, options: dict, *, api_key="", model="whisper-large-v3-turbo", language="en"):
        super().__init__()
        self.project_root = project_root
        self.script = script
        self.voice = voice
        self.options = options
        self.api_key, self.model, self.language = api_key, model, language
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            from hyperfame.modules.ai_video_studio.services.narration_workflow import generate_and_transcribe
            result = generate_and_transcribe(
                self.project_root, self.script, self.voice,
                api_key=self.api_key, model=self.model, language=self.language,
                rate=self.options["rate"], pitch=self.options["pitch"],
                volume=self.options["volume"], default_gap_ms=self.options["gap"],
                parallel_sections=self.options["parallel"],
                force_sections=self.options.get("force_sections", ()),
                generate_combined_audio=self.options.get("combined_audio", True),
                generate_combined_transcript=self.options.get("combined_transcript", True),
                progress=lambda event: self.progress.emit(event),
                cancel_event=self.cancel_event,
            )
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class _TranscriptionWorker(QObject):
    progress = Signal(dict)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, project_root: Path, api_key: str, model: str, language: str, *, combined_transcript=True):
        super().__init__()
        self.project_root = project_root
        self.api_key = api_key
        self.model = model
        self.language = language
        self.combined_transcript = combined_transcript
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            from hyperfame.modules.ai_video_studio.services.section_narration import transcribe_sectioned_narration
            result = transcribe_sectioned_narration(
                self.project_root, api_key=self.api_key, model=self.model,
                language=self.language, generate_combined_transcript=self.combined_transcript,
                progress=lambda event: self.progress.emit(event),
                cancel_event=self.cancel_event,
            )
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class EdgeTTSWorkspace(QWidget):
    """Section-by-section narration generation for the currently open project."""

    def __init__(self, settings, project_context, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.project_context = project_context
        self._thread = self._worker = None
        self._catalog_thread = self._catalog_worker = None
        self._preview_thread = self._preview_worker = None
        self._script_project = None
        self._voice_rows = []
        self._preview_suppressed = False

        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        header = QHBoxLayout()
        title = QLabel("Edge TTS Section Studio")
        title.setStyleSheet("font-size:18px;font-weight:700;")
        header.addWidget(title)
        header.addStretch(1)
        self.project_label = QLabel("No active project")
        self.project_label.setObjectName("Muted")
        header.addWidget(self.project_label)
        root.addLayout(header)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)
        editor = QWidget()
        left = QVBoxLayout(editor)
        left.setContentsMargins(0, 0, 8, 0)
        left.setSpacing(8)
        split.addWidget(editor)

        left.addWidget(QLabel("Narration script"))
        self.script = QTextEdit()
        self.script.setAcceptRichText(False)
        self.script.setPlaceholderText(
            "Paste narration here. Place each clip marker on its own line after the section it follows.\n\n"
            "Example:\nFirst narration section.\n\n[[CLIP_INSERT:S1C1;GAP_MS=1000]]\n\nNext section."
        )
        self.script.setMinimumHeight(150)
        left.addWidget(self.script, 1)

        script_actions = QHBoxLayout()
        import_button = QPushButton("Import .txt")
        import_button.clicked.connect(self.import_script)
        clear_button = QPushButton("Clear")
        clear_button.clicked.connect(self.script.clear)
        save_script = QPushButton("Save script")
        save_script.clicked.connect(self.save_script)
        section_preview = QPushButton("Preview section")
        section_preview.clicked.connect(self.preview_section)
        for button in (import_button, clear_button, save_script, section_preview):
            script_actions.addWidget(button)
        script_actions.addStretch(1)
        self.character_count = QLabel("0 characters")
        self.character_count.setObjectName("Muted")
        self.script.textChanged.connect(lambda: self.character_count.setText(
            f"{len(self.script.toPlainText()):,} characters"))
        script_actions.addWidget(self.character_count)
        left.addLayout(script_actions)

        action_panel = QFrame()
        action_panel.setObjectName("Panel")
        action_layout = QVBoxLayout(action_panel)
        action_layout.setContentsMargins(10, 8, 10, 8)
        actions = QHBoxLayout()
        self.generate_button = QPushButton("Generate + Transcribe")
        self.generate_button.setObjectName("PrimaryButton")
        self.generate_button.clicked.connect(self.generate)
        self.force_button = QPushButton("Regenerate section")
        self.force_button.clicked.connect(self.regenerate_section)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel)
        for button in (self.generate_button, self.force_button, self.cancel_button):
            actions.addWidget(button)
        actions.addStretch(1)
        action_layout.addLayout(actions)
        transcription = QHBoxLayout()
        self.transcribe_button = QPushButton("Transcribe sections")
        self.transcribe_button.clicked.connect(self.transcribe)
        self.retry_button = QPushButton("Retry missing / failed transcripts")
        self.retry_button.clicked.connect(self.transcribe)
        transcription.addWidget(self.transcribe_button)
        transcription.addWidget(self.retry_button)
        transcription.addStretch(1)
        action_layout.addLayout(transcription)
        left.addWidget(action_panel)

        result_panel = QFrame()
        result_panel.setObjectName("Panel")
        results = QVBoxLayout(result_panel)
        results.setContentsMargins(10, 8, 10, 8)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        results.addWidget(self.progress)
        self.status = QLabel("Ready · open a HyperFame project to generate narration.")
        self.status.setObjectName("Muted")
        self.status.setWordWrap(True)
        results.addWidget(self.status)
        self.output_label = QLabel("")
        self.output_label.setObjectName("Muted")
        self.output_label.setWordWrap(True)
        results.addWidget(self.output_label)
        left.addWidget(result_panel)

        sidebar = QTabWidget()
        sidebar.setMinimumWidth(280)
        split.addWidget(sidebar)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([1100, 320])
        settings_tab = QWidget()
        side = QVBoxLayout(settings_tab)
        side.setContentsMargins(10, 10, 10, 10)
        side.setSpacing(8)
        sidebar.addTab(settings_tab, "Settings")
        side.addWidget(QLabel("English voice"))
        self.voice = QComboBox(self)
        self.voice.hide()
        self.voice.currentIndexChanged.connect(self._voice_changed)
        self.select_voice_button = QPushButton("Select voice")
        self.select_voice_button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.select_voice_button.clicked.connect(self._choose_voice)
        side.addWidget(self.select_voice_button)
        self.voice_detail = QLabel("Choose an English narration voice")
        self.voice_detail.setObjectName("Muted")
        self.voice_detail.setWordWrap(True)
        side.addWidget(self.voice_detail)
        voice_actions = QHBoxLayout()
        self.refresh_voices_button = QPushButton("Refresh")
        self.refresh_voices_button.clicked.connect(self.load_voices)
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(lambda: self.preview_voice())
        self.stop_preview_button = QPushButton("Stop")
        self.stop_preview_button.clicked.connect(self._stop_preview)
        for button in (self.refresh_voices_button, self.preview_button, self.stop_preview_button):
            voice_actions.addWidget(button)
        side.addLayout(voice_actions)

        # Preserve the earlier request to hide tuning; generation uses saved values.
        self.rate = self._spin(-50, 50, "rate", 0, "%")
        self.pitch = self._spin(-100, 100, "pitch", 0, " Hz")
        self.volume = self._spin(-50, 50, "volume", 0, "%")
        self.gap = self._spin(0, 30000, "gap_ms", 1000, " ms")
        self.parallel = self._spin(1, 10, "parallel_sections", 3)
        for control in (self.rate, self.pitch, self.volume, self.gap, self.parallel):
            control.setParent(self)
            control.hide()

        marker = QLabel("Clip marker")
        side.addWidget(marker)
        marker_value = QLabel("[[CLIP_INSERT:S1C1;GAP_MS=1000]]")
        marker_value.setWordWrap(True)
        marker_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        marker_value.setObjectName("Muted")
        side.addWidget(marker_value)

        outputs_panel = QFrame()
        outputs_panel.setObjectName("Panel")
        outputs_layout = QVBoxLayout(outputs_panel)
        outputs_layout.setContentsMargins(10, 10, 10, 10)
        outputs_layout.addWidget(QLabel("Output Settings"))
        output_hint = QLabel("Individual sections and project manifest are always saved. Transcripts require Groq.")
        output_hint.setWordWrap(True)
        output_hint.setObjectName("Muted")
        outputs_layout.addWidget(output_hint)
        self.combined_audio = QCheckBox("Generate combined narration MP3")
        self.combined_transcript = QCheckBox("Generate combined transcript JSON")
        for control, key in ((self.combined_audio, "combined_audio"),
                             (self.combined_transcript, "combined_transcript")):
            control.setChecked(bool(self.settings.get(f"edge_tts.{key}", True)))
            control.toggled.connect(lambda value, name=key: self.settings.set(f"edge_tts.{name}", value))
            outputs_layout.addWidget(control)
        self.combined_transcript.setToolTip("Include combined JSON and TXT; individual section JSON is still saved.")
        self.combined_audio.setToolTip("Include narration.mp3; individual MP3 sections are still saved.")
        side.addWidget(outputs_panel)
        side.addStretch(1)
        self.groq_button = QPushButton("Groq API settings")
        self.groq_button.clicked.connect(self.groq_settings)
        side.addWidget(self.groq_button)

        history_tab = QWidget()
        history = QVBoxLayout(history_tab)
        history.setContentsMargins(10, 10, 10, 10)
        sidebar.addTab(history_tab, "History")
        history.addWidget(QLabel("Project narration sections"))
        self.history_list = QListWidget()
        self.history_list.itemDoubleClicked.connect(self._play_history)
        history.addWidget(self.history_list, 1)
        history_actions = QHBoxLayout()
        play = QPushButton("Play section")
        play.clicked.connect(lambda: self._play_history(self.history_list.currentItem()))
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self._refresh_history)
        history_stop = QPushButton("Stop")
        history_stop.clicked.connect(self._stop_preview)
        for button in (play, refresh, history_stop):
            history_actions.addWidget(button)
        history.addLayout(history_actions)

        self.project_context.projectChanged.connect(self._project_changed)
        self.project_context.projectUpdated.connect(self._project_changed)
        self._project_changed(self.project_context.root, self.project_context.document)
        # Load only when this tab is shown, not while opening other tools.

    def showEvent(self, event):
        super().showEvent(event)
        if not self.voice.count() and self._catalog_thread is None:
            self.load_voices()

    def save_script(self):
        root=self._project_root()
        if not root:return
        try:
            target=root / "Narration" / "script.txt"
            if not target.resolve().is_relative_to(root):raise ValueError("Unsafe script path")
            target.parent.mkdir(parents=True,exist_ok=True)
            temp=target.with_suffix(".tmp");temp.write_text(self.script.toPlainText(),encoding="utf-8");temp.replace(target)
            self.status.setText("Project script saved.")
        except (OSError,ValueError) as exc:QMessageBox.warning(self,"Save script",str(exc))

    def preview_section(self):
        root=self._project_root()
        if not root:return
        paths=sorted((root / "Narration" / "Sections").glob("section_*.mp3"))
        if not paths:return
        name, ok=QInputDialog.getItem(self,"Preview narration","Section",[p.name for p in paths],0,False)
        if ok:self._play_preview(str(root / "Narration" / "Sections" / name))

    def _spin(self, minimum, maximum, key, default, suffix=""):
        control = QSpinBox()
        control.setRange(minimum, maximum)
        control.setValue(int(self.settings.get(f"edge_tts.{key}", default)))
        control.setSuffix(suffix)
        control.valueChanged.connect(lambda value, name=key: self.settings.set(f"edge_tts.{name}", value))
        return control

    def _project_root(self):
        return Path(self.project_context.root).expanduser().resolve() if self.project_context.root else None

    def _project_changed(self, root=None, document=None):
        if root != self._script_project:
            if self._script_project is not None:
                self.player.stop()
            self._script_project=root
            self.script.clear()
            file=Path(root)/"Narration"/"script.txt" if root else None
            if file and file.is_file():
                try:self.script.setPlainText(file.read_text(encoding="utf-8"))
                except OSError:pass
        if root:
            self.project_label.setText(Path(root).name)
            self.project_label.setToolTip(str(root))
            self.status.setText("Ready · narration outputs will be saved inside the active project.")
            self._refresh_manifest_state()
        else:
            self.project_label.setText("No active project")
            self.project_label.setToolTip("")
            self.status.setText("Open a HyperFame project before generating or transcribing narration.")
            self.output_label.clear()
        self._refresh_history()
        self._refresh_controls()

    def _refresh_controls(self):
        root = self._project_root()
        busy = self._thread is not None
        active = root is not None
        self.generate_button.setEnabled(active and not busy and self.voice.currentData() is not None)
        self.force_button.setEnabled(self.generate_button.isEnabled())
        self.transcribe_button.setEnabled(active and not busy and bool(root and (root / "Narration" / "narration_sections.json").is_file()))
        self.retry_button.setEnabled(active and not busy and bool(root and (root / "Narration" / "narration_sections.json").is_file()))
        self.cancel_button.setEnabled(busy and isinstance(self._worker, (_NarrationWorker, _TranscriptionWorker)))
        self.select_voice_button.setEnabled(not busy and bool(self.voice.count()))
        self.combined_audio.setEnabled(not busy)
        self.combined_transcript.setEnabled(not busy)
        self.preview_button.setEnabled(bool(self.voice.currentData()) and self._preview_thread is None)

    def _refresh_manifest_state(self):
        root = self._project_root()
        if root is None:
            return
        manifest = root / "Narration" / "narration_sections.json"
        self.output_label.setText(f"Existing section manifest: {manifest}" if manifest.is_file()
                                  else "No sectioned narration generated for this project yet.")

    def load_voices(self):
        if self._catalog_thread is not None and self._catalog_thread.isRunning():
            return
        self.refresh_voices_button.setEnabled(False)
        self.status.setText("Loading Edge TTS voice catalog…")
        thread = QThread(self)
        worker = _VoiceCatalogWorker()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._voices_loaded)
        worker.failed.connect(self._worker_error)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._catalog_thread, self._catalog_worker = thread, worker
        thread.finished.connect(lambda: self._clear_catalog_thread(thread))
        thread.start()

    def _clear_catalog_thread(self, thread):
        if self._catalog_thread is thread:
            self._catalog_thread = self._catalog_worker = None
        self.refresh_voices_button.setEnabled(True)
        self._refresh_controls()

    def _voices_loaded(self, rows):
        previous = self.voice.currentData() or self.settings.get("edge_tts.voice", "")
        self.voice.blockSignals(True)
        self.voice.clear()
        self._voice_rows = [row for row in rows if row.get("ShortName")]
        for row in self._voice_rows:
            name = row.get("ShortName", "")
            self.voice.addItem(f"{name}  ·  {row.get('Locale', '')}  ·  {row.get('Gender', '')}", name)
        index = self.voice.findData(previous)
        if index < 0 and self.voice.count():
            index = 0
        if index >= 0:
            self.voice.setCurrentIndex(index)
        self.voice.blockSignals(False)
        self._voice_changed(self.voice.currentIndex())
        self.status.setText(f"Edge TTS ready · {len(rows)} English voices loaded.")
        self._refresh_controls()

    def _voice_changed(self, index):
        value = self.voice.itemData(index)
        if value:
            self.settings.set("edge_tts.voice", value)
            row = next((r for r in self._voice_rows if r.get("ShortName") == value), {})
            self.select_voice_button.setText(self._voice_title(value) + "  ›")
            self.select_voice_button.setToolTip(value)
            self.voice_detail.setText(f"{row.get('Locale', '')} · {row.get('Gender', '')}")
        else:
            self.select_voice_button.setText("Select voice")
            self.voice_detail.setText("Choose an English narration voice")
        self._refresh_controls()

    @staticmethod
    def _voice_title(name):
        parts = str(name).split("-", 2)
        return (parts[-1].removesuffix("Neural") or name)

    @staticmethod
    def _voice_country(locale):
        return QLocale.territoryToString(QLocale(locale).territory()) if locale else ""

    def _choose_voice(self):
        if not self._voice_rows:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Select narration voice")
        dialog.resize(760, 540)
        layout = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText("Search by name, locale or country...")
        tools = QHBoxLayout()
        tools.addWidget(search, 1)
        favorites_only = QPushButton("Favorites")
        favorites_only.setCheckable(True)
        tools.addWidget(favorites_only)
        reset = QPushButton("Reset")
        tools.addWidget(reset)
        layout.addLayout(tools)

        filters = QHBoxLayout()
        gender = QComboBox()
        gender.addItems(["All genders"] + sorted({r.get("Gender", "") for r in self._voice_rows if r.get("Gender")}))
        country = QComboBox()
        country.addItems(["All countries"] + sorted({self._voice_country(r.get("Locale", "")) for r in self._voice_rows if r.get("Locale")}))
        for label, control in (("Gender", gender), ("Country", country)):
            filters.addWidget(QLabel(label))
            filters.addWidget(control, 1)
        filters.addWidget(QLabel("Language: English"))
        layout.addLayout(filters)
        count = QLabel()
        count.setObjectName("Muted")
        layout.addWidget(count)

        table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["Voice", "Country / locale", "Gender", "Favorite"])
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (2, 3):
            table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(table, 1)

        actions = QHBoxLayout()
        preview = QPushButton("Preview selected")
        stop = QPushButton("Stop")
        star = QPushButton("Toggle favorite")
        for button in (preview, stop, star):
            actions.addWidget(button)
        actions.addStretch(1)
        select = QPushButton("Select voice")
        select.setObjectName("PrimaryButton")
        close = QPushButton("Cancel")
        actions.addWidget(close)
        actions.addWidget(select)
        layout.addLayout(actions)
        saved = self.settings.get("edge_tts.favorites", [])
        favorites = {value for value in saved if isinstance(value, str)} if isinstance(saved, (list, tuple)) else set()

        def selected():
            item = table.item(table.currentRow(), 0)
            return item.data(Qt.ItemDataRole.UserRole) if item else None

        def update_actions():
            active = selected() is not None
            for button in (preview, star, select):
                button.setEnabled(active)

        def refresh(*_args):
            previous = selected() or self.voice.currentData()
            query = search.text().strip().casefold()
            visible = []
            for row in self._voice_rows:
                name = row["ShortName"]
                locale = row.get("Locale", "")
                region = self._voice_country(locale)
                sex = row.get("Gender", "")
                if gender.currentIndex() and sex != gender.currentText():
                    continue
                if country.currentIndex() and region != country.currentText():
                    continue
                if favorites_only.isChecked() and name not in favorites:
                    continue
                if query and query not in f"{name} {locale} {region} {sex}".casefold():
                    continue
                visible.append((name, locale, region, sex))
            table.setRowCount(0)
            table.setRowCount(len(visible))
            selected_row = 0
            for n, (name, locale, region, sex) in enumerate(visible):
                for col, value in enumerate((self._voice_title(name), f"{region} · {locale}", sex, "★" if name in favorites else "—")):
                    cell = QTableWidgetItem(value)
                    cell.setToolTip(name)
                    if col == 0:
                        cell.setData(Qt.ItemDataRole.UserRole, name)
                    table.setItem(n, col, cell)
                if name == previous:
                    selected_row = n
            if visible:
                table.setCurrentCell(selected_row, 0)
                table.selectRow(selected_row)
            count.setText(f"{len(visible)} of {len(self._voice_rows)} English voices")
            update_actions()

        def toggle_favorite():
            name = selected()
            if not name:
                return
            if name in favorites:
                favorites.remove(name)
            else:
                favorites.add(name)
            self.settings.set("edge_tts.favorites", sorted(favorites))
            refresh()

        def choose():
            name = selected()
            index = self.voice.findData(name) if name else -1
            if index >= 0:
                self.voice.setCurrentIndex(index)
                dialog.accept()

        def reset_filters():
            search.clear()
            gender.setCurrentIndex(0)
            country.setCurrentIndex(0)
            favorites_only.setChecked(False)
            refresh()

        search.textChanged.connect(refresh)
        gender.currentIndexChanged.connect(refresh)
        country.currentIndexChanged.connect(refresh)
        favorites_only.toggled.connect(refresh)
        reset.clicked.connect(reset_filters)
        table.itemSelectionChanged.connect(update_actions)
        table.cellDoubleClicked.connect(lambda *_: choose())
        preview.clicked.connect(lambda: self.preview_voice(selected()))
        stop.clicked.connect(self._stop_preview)
        star.clicked.connect(toggle_favorite)
        select.clicked.connect(choose)
        close.clicked.connect(dialog.reject)
        refresh()
        dialog.exec()
        self._stop_preview()

    def _refresh_history(self):
        self.history_list.clear()
        root = self._project_root()
        if not root:
            return
        folder = root / "Narration" / "Sections"
        if not folder.is_dir():
            return
        for path in sorted(folder.glob("section_*.mp3")):
            if path.is_file() and not path.is_symlink():
                item = QListWidgetItem(path.name)
                item.setData(Qt.ItemDataRole.UserRole, str(path))
                self.history_list.addItem(item)

    def _play_history(self, item):
        if not item:
            return
        path = Path(item.data(Qt.ItemDataRole.UserRole))
        root = self._project_root()
        if root and path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root):
            self._stop_preview()
            self._play_preview(str(path))

    def import_script(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import narration script", "", "Text files (*.txt);;All files (*)")
        if path:
            try:
                self.script.setPlainText(Path(path).read_text(encoding="utf-8-sig"))
            except Exception as exc:
                QMessageBox.warning(self, "Import script", str(exc))

    def preview_voice(self, voice=None):
        voice = voice or self.voice.currentData()
        if not voice or (self._preview_thread is not None and self._preview_thread.isRunning()):
            return
        self._preview_suppressed = False
        self.player.stop()
        self.player.setSource(QUrl())
        try:
            destination = app_cache_dir("voice") / "edge-tts-preview.mp3"
        except (OSError, ValueError) as exc:
            self._worker_error(str(exc))
            return
        thread = QThread(self)
        worker = _PreviewWorker(voice, destination)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.ready.connect(self._play_voice_preview)
        worker.failed.connect(self._worker_error)
        worker.ready.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._preview_thread, self._preview_worker = thread, worker
        thread.finished.connect(lambda: self._clear_preview_thread(thread))
        self.preview_button.setEnabled(False)
        thread.start()

    def _clear_preview_thread(self, thread):
        if self._preview_thread is thread:
            self._preview_thread = self._preview_worker = None
        self._refresh_controls()

    def _play_voice_preview(self, path):
        if not self._preview_suppressed:
            self._play_preview(path)

    def _stop_preview(self):
        self._preview_suppressed = True
        self.player.stop()

    def _play_preview(self, path):
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def _options(self):
        return {"rate": self.rate.value(), "pitch": self.pitch.value(),
                "volume": self.volume.value(), "gap": self.gap.value(),
                "parallel": self.parallel.value(), "combined_audio": self.combined_audio.isChecked(),
                "combined_transcript": self.combined_transcript.isChecked()}

    def regenerate_section(self):
        try:
            from hyperfame.modules.ai_video_studio.services.section_narration import parse_narration_sections
            rows=parse_narration_sections(self.script.toPlainText(),self.gap.value())
            name,ok=QInputDialog.getItem(self,"Regenerate section","Select a section",[row.section_id for row in rows],0,False)
            if ok:self.generate(force_sections=(name,))
        except Exception as exc:QMessageBox.warning(self,"Regenerate section",str(exc))

    def generate(self, checked=False, force_sections=()):
        root, voice, script = self._project_root(), self.voice.currentData(), self.script.toPlainText()
        if root is None:
            QMessageBox.information(self, "Project required", "Open a HyperFame project first.")
            return
        if not script.strip():
            QMessageBox.information(self, "Narration required", "Enter or import a narration script first.")
            return
        try:
            from hyperfame.modules.ai_video_studio.services.section_narration import parse_narration_sections
            sections = parse_narration_sections(script, self.gap.value())
        except Exception as exc:
            QMessageBox.warning(self, "Script validation", str(exc))
            return
        from hyperfame.modules.ai_video_studio.services.secure_settings import load_groq_key
        try:
            key = load_groq_key()
        except OSError:
            key = ""
        model = str(self.settings.get("edge_tts.groq_model", "whisper-large-v3-turbo"))
        language = str(self.settings.get("edge_tts.groq_language", "en"))
        transcription_notice = ("Generated section audio will be sent to Groq automatically for transcription."
                                if key else "Groq API key is missing; audio will be generated and transcription can be retried after configuration.")
        answer = QMessageBox.question(
            self, "Generate sectioned narration",
            f"Generate {len(sections)} narration section(s) into the active project?\n\n"
            "A new run replaces the existing section audio and transcript exports.\n\n"
            + transcription_notice,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.save_script()
        self._start_worker(_NarrationWorker(root, script, voice, dict(self._options(), force_sections=force_sections),
                                            api_key=key, model=model, language=language),
                           "Generating sectioned narration…")

    def transcribe(self):
        root = self._project_root()
        if root is None:
            QMessageBox.information(self, "Project required", "Open a HyperFame project first.")
            return
        manifest = root / "Narration" / "narration_sections.json"
        if not manifest.is_file():
            QMessageBox.information(self, "Narration not found", "Generate sectioned narration first.")
            return
        from hyperfame.modules.ai_video_studio.services.secure_settings import load_groq_key
        key = load_groq_key()
        if not key:
            self.groq_settings()
            key = load_groq_key()
        if not key:
            return
        model = str(self.settings.get("edge_tts.groq_model", "whisper-large-v3-turbo"))
        language = str(self.settings.get("edge_tts.groq_language", "en"))
        self._start_worker(_TranscriptionWorker(root, key, model, language,
                           combined_transcript=self.combined_transcript.isChecked()),
                           "Transcribing / recovering section transcripts…")

    def groq_settings(self):
        from hyperfame.modules.ai_video_studio.services.secure_settings import load_groq_key, save_groq_key
        dialog = QDialog(self)
        dialog.setWindowTitle("Groq transcription settings")
        dialog.setMinimumWidth(460)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Groq API key is encrypted with Windows DPAPI and is not written to project files."))
        form = QFormLayout()
        key = QLineEdit()
        key.setEchoMode(QLineEdit.EchoMode.Password)
        key.setPlaceholderText("gsk_…")
        key.setText(load_groq_key())
        form.addRow("API key", key)
        model = QLineEdit(str(self.settings.get("edge_tts.groq_model", "whisper-large-v3-turbo")))
        language = QLineEdit(str(self.settings.get("edge_tts.groq_language", "en")))
        form.addRow("Model", model)
        form.addRow("Language", language)
        layout.addLayout(form)
        show = QCheckBox("Show API key")
        show.toggled.connect(lambda checked: key.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password))
        layout.addWidget(show)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        def save():
            try:
                save_groq_key(key.text())
                self.settings.set("edge_tts.groq_model", model.text().strip() or "whisper-large-v3-turbo")
                self.settings.set("edge_tts.groq_language", language.text().strip() or "en")
                dialog.accept()
            except Exception as exc:
                QMessageBox.warning(dialog, "Secure key storage", str(exc))
        buttons.accepted.connect(save)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _start_worker(self, worker, message):
        if self._thread is not None and self._thread.isRunning():
            return
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        if hasattr(worker, "progress"):
            worker.progress.connect(self._progress_update)
        worker.finished.connect(self._operation_finished)
        worker.failed.connect(self._operation_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._thread, self._worker = thread, worker
        self.status.setText(message)
        self.progress.setValue(0)
        self._refresh_controls()
        thread.finished.connect(lambda: self._clear_operation_thread(thread))
        thread.start()

    def _clear_operation_thread(self, thread):
        if self._thread is thread:
            self._thread = self._worker = None
        self._refresh_controls()

    def _progress_update(self, event):
        done, total = event.get("done"), event.get("total")
        if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total:
            self.progress.setValue(max(0, min(100, int(done * 100 / total))))
        self.status.setText(f"{event.get('stage', 'Processing')} · {event.get('message', event.get('status', 'Working…'))}")

    def _operation_finished(self, result):
        auto = result.get("auto_transcription", {})
        state = auto.get("status")
        diagnostic_event("preprocess.edge-tts", "Narration result: %s", state or "completed", level=40 if state == "failed" else 20)
        if state not in {"cancelled", "failed"}:
            self.progress.setValue(100)
        if "transcription_summary" in result:
            summary = result.get("transcription_summary", {})
            self.status.setText("Partial · retry failed transcripts." if summary.get("failed") else "Completed · section transcripts are ready.")
            audio = f"Audio: {result['audio_path']}\n" if result.get("audio_path") else ""
            transcript = (f"Combined transcript: {result['transcript_file']}\n" if result.get("transcript_file")
                          else "Individual section transcripts saved (combined export disabled).\n")
            self.output_label.setText(audio + transcript +
                f"Sections completed: {summary.get('completed', 0)}/{summary.get('total_sections', 0)}")
        else:
            if state == "missing_key":
                self.status.setText("Audio ready · add Groq API key and retry transcription.")
            elif state == "cancelled":
                self.status.setText("Audio ready · transcription cancelled. Retry to finish.")
            elif state == "failed":
                self.status.setText("Audio ready · transcription failed. Retry missing / failed transcripts.")
            else:
                self.status.setText("Completed · sectioned narration is ready.")
            self.output_label.setText(
                (f"Audio: {result['audio_path']}\n" if result.get("audio_path") else "Individual section audio saved.\n")
                + f"Manifest: {result.get('sections_manifest_file', '')}"
                + (f"\nTranscription error: {auto['error']}" if auto.get("error") else "")
            )
        self._refresh_history()
        self._refresh_controls()

    def _operation_failed(self, error):
        diagnostic_event("preprocess.edge-tts", "%s", error, level=40)
        self.status.setText(("Cancelled · " if self._worker and self._worker.cancel_event.is_set() else "Failed · ") + str(error))
        QMessageBox.warning(self, "Edge TTS", str(error))
        self._refresh_controls()

    def _worker_error(self, error):
        diagnostic_event("preprocess.edge-tts", "%s", error, level=40)
        self.status.setText("Unavailable · " + str(error))
        QMessageBox.warning(self, "Edge TTS", str(error))

    def cancel(self):
        if isinstance(self._worker, (_NarrationWorker, _TranscriptionWorker)):
            self._worker.cancel()
            self.status.setText("Cancellation requested…")
        self._refresh_controls()
