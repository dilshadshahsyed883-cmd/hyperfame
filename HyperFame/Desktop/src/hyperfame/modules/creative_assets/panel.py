"""Integrated Creative Assets tab for the unified HyperFame Studio workspace."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

try:
    from PySide6.QtMultimedia import QSoundEffect
except ImportError:  # Multimedia is optional on stripped-down desktop builds.
    QSoundEffect = None

from .catalog import AssetSourceUnavailable, build_catalogue
from .service import (
    CreativeAssetError,
    add_builtin_sound_to_timeline,
    add_font_to_project,
    add_user_font_to_project,
    apply_font_to_text_clips,
    import_user_font_to_library,
    list_user_fonts,
    add_mine_sound_to_timeline,
    add_overlay_to_timeline,
    add_text_preset_to_project,
    apply_color_grading_recipe,
    clear_color_grading,
    apply_filter_look_layer,
    clear_filter_look_layers,
    import_user_sound_to_mine,
    list_mine_sounds,
    remove_mine_sound,
    write_asset_manifest,
)
from .captions import (
    CaptionPresetStore,
    apply_srt_cues,
    apply_builtin_caption_preset,
    apply_custom_caption_preset,
    capture_caption_preset_from_clip,
    update_custom_caption_preset_from_clip,
    builtin_caption_preset,
    configure_gpu_caption_request,
    export_project_srt,
    export_word_timings_json,
    parse_srt_file,
)


class CreativeAssetsPanel(QWidget):
    """A single project-aware panel; assets are copied into the active project."""

    def __init__(self, settings, project_context, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.project_context = project_context
        self.catalogue = None
        self.caption_store = CaptionPresetStore()
        self.staged_srt_cues = []
        self._registered_font_paths = set()
        self.player = QSoundEffect(self) if QSoundEffect is not None else None
        self.status = QLabel("Creative Assets are loading…")
        self.status.setWordWrap(True)
        self.status.setObjectName("Muted")

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_sounds_tab(), "Sound Effects")
        self.tabs.addTab(self._build_fonts_tab(), "Fonts")
        self.tabs.addTab(self._build_text_tab(), "Text Presets")
        self.tabs.addTab(self._build_captions_tab(), "Captions")
        self.tabs.addTab(self._build_grading_tab(), "Color Grading")
        self.tabs.addTab(self._build_overlays_tab(), "PNG Overlays")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        heading = QLabel("Creative Assets")
        heading.setStyleSheet("font-size: 18px; font-weight: 700;")
        layout.addWidget(heading)
        layout.addWidget(self.status)
        self.undo_button = QPushButton("Undo")
        self.redo_button = QPushButton("Redo")
        self.undo_button.clicked.connect(self.project_context.undo)
        self.redo_button.clicked.connect(self.project_context.redo)
        self.undo_button.setEnabled(False)
        self.redo_button.setEnabled(False)
        self.project_context.undo_stack.canUndoChanged.connect(self.undo_button.setEnabled)
        self.project_context.undo_stack.canRedoChanged.connect(self.redo_button.setEnabled)
        self.manifest_button = QPushButton("Generate SHA-256 Asset Manifest")
        self.manifest_button.clicked.connect(self._generate_manifest)
        layout.addLayout(self._button_row(self.undo_button, self.redo_button, self.manifest_button))
        layout.addWidget(self.tabs, 1)

        self.project_context.projectChanged.connect(self._refresh_project_state)
        self.project_context.projectUpdated.connect(self._refresh_project_state)
        self._load_catalogue()

    def _button_row(self, *buttons):
        row = QHBoxLayout()
        for button in buttons:
            row.addWidget(button)
        row.addStretch(1)
        return row

    def _build_sounds_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.sound_list = QListWidget()
        self.sound_list.itemDoubleClicked.connect(lambda *_: self._preview_sound())
        layout.addWidget(self.sound_list, 1)
        self.sound_preview_button = QPushButton("Preview")
        self.sound_add_button = QPushButton("Add to Timeline")
        self.sound_favorite_button = QPushButton("Favorite")
        self.sound_import_button = QPushButton("Import WAV to Mine")
        self.sound_remove_mine_button = QPushButton("Remove from Mine")
        self.sound_preview_button.clicked.connect(self._preview_sound)
        self.sound_add_button.clicked.connect(self._add_selected_sound)
        self.sound_favorite_button.clicked.connect(self._toggle_sound_favorite)
        self.sound_import_button.clicked.connect(self._import_mine_sound)
        self.sound_remove_mine_button.clicked.connect(self._remove_selected_mine_sound)
        layout.addLayout(self._button_row(
            self.sound_preview_button, self.sound_add_button,
            self.sound_favorite_button, self.sound_import_button,
            self.sound_remove_mine_button,
        ))
        return page

    def _build_fonts_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.font_list = QListWidget()
        layout.addWidget(self.font_list, 1)
        self.font_add_button = QPushButton("Add Selected Font to Project")
        self.font_import_button = QPushButton("Import Custom TTF/OTF")
        self.font_apply_button = QPushButton("Apply to Selected Text Clip")
        self.font_add_button.clicked.connect(self._add_selected_font)
        self.font_import_button.clicked.connect(self._import_user_font)
        self.font_apply_button.clicked.connect(self._apply_font_to_text_clip)
        layout.addLayout(self._button_row(
            self.font_add_button, self.font_import_button, self.font_apply_button,
        ))
        return page

    def _build_text_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.text_preset_list = QListWidget()
        layout.addWidget(self.text_preset_list, 1)
        self.text_add_button = QPushButton("Import Preset")
        self.text_title_button = QPushButton("Create Title Clip")
        self.text_add_button.clicked.connect(self._add_text_preset)
        self.text_title_button.clicked.connect(self._create_title_clip)
        layout.addLayout(self._button_row(self.text_add_button, self.text_title_button))
        return page

    def _build_captions_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.caption_list = QListWidget()
        self.caption_list.currentItemChanged.connect(self._preview_selected_caption_preset)
        layout.addWidget(QLabel("Nine source GPU caption styles"))
        layout.addWidget(self.caption_list, 1)
        self.caption_style_preview = QLabel("Select a caption style for a non-destructive preview.")
        self.caption_style_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption_style_preview.setMinimumHeight(72)
        self.caption_style_preview.setWordWrap(True)
        layout.addWidget(self.caption_style_preview)

        source_group = QGroupBox("GPU Caption Source")
        source_layout = QFormLayout(source_group)
        self.caption_source = QComboBox()
        self.caption_model = QComboBox()
        for label, model in (
            ("Tiny · fastest", "tiny"),
            ("Base", "base"),
            ("Small · balanced", "small"),
            ("Medium", "medium"),
            ("Large v3 · highest accuracy", "large-v3"),
            ("Turbo · faster large model", "turbo"),
        ):
            self.caption_model.addItem(label, model)
        self.caption_model.setCurrentIndex(self.caption_model.findData("small"))
        self.caption_language = QComboBox()
        self.caption_language.addItem("Auto detect", None)
        self.caption_language.addItem("English", "en")
        self.caption_language.addItem("Urdu", "ur")
        self.caption_language.addItem("Arabic", "ar")
        self.caption_language.addItem("Spanish", "es")
        self.caption_language.addItem("French", "fr")
        self.caption_language.addItem("German", "de")
        self.caption_word_group_enabled = QCheckBox("Enable word grouping")
        self.caption_word_group_min = QSpinBox()
        self.caption_word_group_min.setRange(1, 20)
        self.caption_word_group_min.setValue(1)
        self.caption_word_group_max = QSpinBox()
        self.caption_word_group_max.setRange(1, 20)
        self.caption_word_group_max.setValue(4)
        source_layout.addRow("Audio / video clip", self.caption_source)
        source_layout.addRow("GPU speech model", self.caption_model)
        source_layout.addRow("Language", self.caption_language)
        source_layout.addRow(self.caption_word_group_enabled)
        source_layout.addRow("Minimum words", self.caption_word_group_min)
        source_layout.addRow("Maximum words", self.caption_word_group_max)
        layout.addWidget(source_group)

        self.caption_target_list = QListWidget()
        self.caption_target_list.setMaximumHeight(150)
        target_group = QGroupBox("Existing Text / Caption Clips — check targets")
        target_layout = QVBoxLayout(target_group)
        target_layout.addWidget(self.caption_target_list)
        self.caption_apply_builtin_selected = QPushButton("Apply Built-in to Selected")
        self.caption_apply_builtin_all = QPushButton("Apply Built-in to All")
        self.caption_apply_builtin_selected.clicked.connect(self._apply_builtin_selected)
        self.caption_apply_builtin_all.clicked.connect(self._apply_builtin_all)
        target_layout.addLayout(self._button_row(
            self.caption_apply_builtin_selected, self.caption_apply_builtin_all,
        ))
        layout.addWidget(target_group)

        self.srt_preview_list = QListWidget()
        self.srt_preview_list.setMaximumHeight(120)
        layout.addWidget(QLabel("SRT staging preview — no project changes until Apply"))
        layout.addWidget(self.srt_preview_list)
        self.caption_gpu_button = QPushButton("Save GPU Caption Request")
        self.caption_import_button = QPushButton("Load SRT for Preview")
        self.caption_apply_srt_button = QPushButton("Apply Preview to Timeline")
        self.caption_export_button = QPushButton("Export SRT")
        self.caption_words_export_button = QPushButton("Export Word Timing JSON")
        self.caption_gpu_button.clicked.connect(self._configure_gpu_captions)
        self.caption_import_button.clicked.connect(self._preview_srt)
        self.caption_apply_srt_button.clicked.connect(self._apply_staged_srt)
        self.caption_export_button.clicked.connect(self._export_srt)
        self.caption_words_export_button.clicked.connect(self._export_word_timings)
        layout.addLayout(self._button_row(
            self.caption_gpu_button, self.caption_import_button,
            self.caption_apply_srt_button, self.caption_export_button,
            self.caption_words_export_button,
        ))

        custom_group = QGroupBox("My Caption Presets")
        custom_layout = QVBoxLayout(custom_group)
        self.caption_clip_source = QComboBox()
        custom_layout.addWidget(QLabel("Capture / update style from a text clip"))
        custom_layout.addWidget(self.caption_clip_source)
        self.custom_caption_list = QListWidget()
        custom_layout.addWidget(self.custom_caption_list)
        self.caption_save_custom = QPushButton("Save Clip Style")
        self.caption_update_custom = QPushButton("Update Selected")
        self.caption_apply_custom = QPushButton("Apply Custom to Selected")
        self.caption_apply_custom_all = QPushButton("Apply Custom to All")
        self.caption_rename_custom = QPushButton("Rename")
        self.caption_delete_custom = QPushButton("Delete")
        self.caption_save_custom.clicked.connect(self._save_custom_caption)
        self.caption_update_custom.clicked.connect(self._update_custom_caption)
        self.caption_apply_custom.clicked.connect(self._apply_custom_caption)
        self.caption_apply_custom_all.clicked.connect(self._apply_custom_caption_all)
        self.caption_rename_custom.clicked.connect(self._rename_custom_caption)
        self.caption_delete_custom.clicked.connect(self._delete_custom_caption)
        custom_layout.addLayout(self._button_row(
            self.caption_save_custom, self.caption_update_custom,
            self.caption_apply_custom, self.caption_apply_custom_all,
            self.caption_rename_custom, self.caption_delete_custom,
        ))
        layout.addWidget(custom_group)
        return page

    def _build_grading_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(
            "Named Color Grading Presets are listed below. Their exact LUT/filter "
            "recipes are not present in the pinned source data, so they remain disabled "
            "rather than using guessed values."
        ))
        self.named_grade_list = QListWidget()
        layout.addWidget(self.named_grade_list)

        recipe_group = QGroupBox("Build a Native Adjust + LUT Recipe")
        form = QFormLayout(recipe_group)
        self.grade_lut = QComboBox()
        self.grade_lut.addItem("No LUT", None)
        self.grade_intensity = QSpinBox()
        self.grade_intensity.setRange(0, 100)
        self.grade_intensity.setValue(75)
        self.grade_include_adjust = QCheckBox("Include Adjust stage")
        self.grade_include_adjust.setChecked(True)
        self.grade_images = QCheckBox("Images")
        self.grade_images.setChecked(True)
        self.grade_video = QCheckBox("Video clips")
        self.grade_video.setChecked(True)
        form.addRow("LUT stage", self.grade_lut)
        form.addRow("LUT intensity", self.grade_intensity)
        form.addRow(self.grade_include_adjust)
        form.addRow("Targets", self._button_row(self.grade_images, self.grade_video))

        self.grade_spins = {}
        fields = (
            ("temperature", 6500, 2000, 11000, 100),
            ("exposure", 0, -3, 3, 0.1),
            ("tint", 0, -100, 100, 1),
            ("saturation", 0, -100, 100, 1),
            ("brightness", 0, -100, 100, 1),
            ("contrast", 0, -100, 100, 1),
            ("highlights", 0, -100, 100, 1),
            ("shadows", 0, -100, 100, 1),
            ("whites", 0, -100, 100, 1),
            ("blacks", 0, -100, 100, 1),
            ("sharpen", 0, 0, 100, 1),
            ("fade", 0, 0, 100, 1),
            ("vignette", 0, 0, 100, 1),
        )
        for name, value, minimum, maximum, step in fields:
            spin = QDoubleSpinBox()
            spin.setRange(minimum, maximum)
            spin.setDecimals(2 if name == "exposure" else 0)
            spin.setSingleStep(step)
            spin.setValue(value)
            self.grade_spins[name] = spin
            form.addRow(name.title(), spin)
        layout.addWidget(recipe_group)
        self.grade_apply_button = QPushButton("Apply Custom Recipe to Selected Types")
        self.grade_clear_button = QPushButton("Clear Preset-Owned Grading")
        self.grade_apply_button.clicked.connect(self._apply_custom_grade)
        self.grade_clear_button.clicked.connect(self._clear_grade)
        layout.addLayout(self._button_row(self.grade_apply_button, self.grade_clear_button))
        self.color_look_summary = QLabel(
            "The 21 source filter looks are native Concat layer effects. Add a full-duration "
            "layer to the timeline; this remains separate from per-clip Adjust + LUT recipes."
        )
        self.color_look_summary.setWordWrap(True)
        self.color_look_summary.setObjectName("Muted")
        layout.addWidget(self.color_look_summary)
        look_group = QGroupBox("Source Filter Looks — 21")
        look_layout = QHBoxLayout(look_group)
        self.color_look_list = QListWidget()
        self.color_look_details = QLabel("Select a source look to inspect its exact values.")
        self.color_look_details.setWordWrap(True)
        self.color_look_details.setObjectName("Muted")
        self.color_look_list.currentItemChanged.connect(self._show_color_look_details)
        look_layout.addWidget(self.color_look_list, 1)
        look_controls = QVBoxLayout()
        look_controls.addWidget(self.color_look_details, 1)
        self.color_look_opacity = QDoubleSpinBox()
        self.color_look_opacity.setRange(0.0, 1.0)
        self.color_look_opacity.setDecimals(2)
        self.color_look_opacity.setSingleStep(0.05)
        self.color_look_opacity.setValue(1.0)
        look_controls.addWidget(QLabel("Layer opacity"))
        look_controls.addWidget(self.color_look_opacity)
        self.color_look_apply_button = QPushButton("Add Filter Look Layer")
        self.color_look_clear_button = QPushButton("Clear Filter Look Layers")
        self.color_look_apply_button.clicked.connect(self._add_filter_look_layer)
        self.color_look_clear_button.clicked.connect(self._clear_filter_look_layers)
        look_controls.addWidget(self.color_look_apply_button)
        look_controls.addWidget(self.color_look_clear_button)
        look_layout.addLayout(look_controls, 2)
        layout.addWidget(look_group)
        layout.addStretch(1)
        return page

    def _build_overlays_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.overlay_list = QListWidget()
        layout.addWidget(self.overlay_list, 1)
        self.overlay_add_button = QPushButton("Add Overlay to Timeline")
        self.overlay_add_button.clicked.connect(self._add_overlay)
        layout.addLayout(self._button_row(self.overlay_add_button))
        return page

    def _generate_manifest(self):
        try:
            path = write_asset_manifest()
            self._show_success(f"Creative asset manifest generated: {path}")
        except Exception as exc:
            self._show_error(str(exc))

    def _load_catalogue(self):
        try:
            self.catalogue = build_catalogue()
        except (AssetSourceUnavailable, OSError, ValueError) as exc:
            self.status.setText(str(exc))
            self.status.setStyleSheet("color: #e5a45a;")
            self._refresh_project_state()
            return
        counts = self.catalogue["counts"]
        self.status.setText(
            f'{counts["sounds"]} sounds • {counts["font_families"]} font families / '
            f'{counts["font_files"]} files • {counts["text_presets"]} text presets • '
            f'{counts["gpu_caption_presets"]} GPU caption styles • '
            f'{counts["overlays"]} PNG overlays'
        )
        self._populate_lists()
        self._refresh_project_state()

    def _populate_lists(self):
        if self.catalogue is None:
            return
        favorites = set(self.settings.get("creative_assets.sound_favorites", []))
        self.sound_list.clear()
        for sound in self.catalogue["sounds"]:
            star = "★ " if sound["id"] in favorites else ""
            label = f'{star}{sound["name"]}  •  {sound["category"]}  •  {sound["duration_seconds"]:.2f}s'
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, ("builtin", sound["id"]))
            self.sound_list.addItem(item)
        for sound in list_mine_sounds():
            item = QListWidgetItem(f'Mine: {sound["name"]}  •  {sound["duration"]:.2f}s')
            item.setData(Qt.ItemDataRole.UserRole, ("mine", sound["id"]))
            self.sound_list.addItem(item)

        self.font_list.clear()
        for font in self.catalogue["fonts"]:
            item = QListWidgetItem(f'{font["family"]}  •  {len(font["files"])} bundled files')
            item.setData(Qt.ItemDataRole.UserRole, ("bundled", font["family"]))
            self.font_list.addItem(item)
        for font in list_user_fonts():
            item = QListWidgetItem(f'Mine: {font["family"]}  •  local-only / not GPU-portable')
            item.setData(Qt.ItemDataRole.UserRole, ("user", font["id"]))
            self.font_list.addItem(item)

        self.text_preset_list.clear()
        for preset in self.catalogue["text_presets"]:
            item = QListWidgetItem(preset["name"])
            item.setData(Qt.ItemDataRole.UserRole, preset["id"])
            self.text_preset_list.addItem(item)

        self.caption_list.clear()
        for preset in self.catalogue["caption_presets"]:
            item = QListWidgetItem(preset["name"])
            item.setData(Qt.ItemDataRole.UserRole, preset["id"])
            self.caption_list.addItem(item)

        self.named_grade_list.clear()
        for preset in self.catalogue["color_grading_presets"]:
            item = QListWidgetItem(preset["name"] + "  •  recipe not source-verified")
            item.setData(Qt.ItemDataRole.UserRole, preset["id"])
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.named_grade_list.addItem(item)

        self.grade_lut.clear()
        self.grade_lut.addItem("No LUT", None)
        for lut in self.catalogue["cinematic_luts"]:
            self.grade_lut.addItem(lut["name"], lut["id"])

        self.color_look_list.clear()
        for look in self.catalogue["color_looks"]:
            item = QListWidgetItem(f'{look["name"]}  •  {look["id"]}')
            item.setData(Qt.ItemDataRole.UserRole, look["id"])
            self.color_look_list.addItem(item)

        self.overlay_list.clear()
        for overlay in self.catalogue["overlays"]:
            item = QListWidgetItem(
                f'{overlay["name"]}  •  {overlay["category"]}  •  '
                f'{overlay["width"]}×{overlay["height"]}'
            )
            item.setData(Qt.ItemDataRole.UserRole, overlay["id"])
            self.overlay_list.addItem(item)
        self._refresh_custom_caption_presets()
        self._refresh_caption_sources()

    def _show_color_look_details(self, current, _previous=None):
        if current is None or self.catalogue is None:
            return
        look_id = current.data(Qt.ItemDataRole.UserRole)
        look = next((item for item in self.catalogue["color_looks"] if item.get("id") == look_id), None)
        if look is None:
            return
        fields = ("brightness", "contrast", "saturation", "temperature", "exposure", "sharpen")
        lines = [str(look.get("name", look_id)), str(look_id), ""]
        lines.extend(f"{name}: {look.get(name)}" for name in fields if name in look)
        lines.extend(["", "Source-defined filter-look recipe. Kept separate from the native per-clip Adjust + LUT chain."])
        self.color_look_details.setText("\n".join(lines))

    def _refresh_custom_caption_presets(self):
        self.custom_caption_list.clear()
        try:
            for preset in self.caption_store.list():
                item = QListWidgetItem(preset["name"])
                item.setData(Qt.ItemDataRole.UserRole, preset["id"])
                self.custom_caption_list.addItem(item)
        except CreativeAssetError as exc:
            self._show_error(str(exc))

    def _refresh_caption_sources(self):
        self.caption_source.clear()
        self.caption_clip_source.clear()
        self.caption_target_list.clear()
        if not getattr(self.project_context, "is_open", False):
            return
        try:
            from hyperfame.core.timeline import TimelineDocument
            timeline = TimelineDocument.from_dict(self.project_context.document.get("timeline", {}))
        except Exception:
            return
        self.caption_clip_source.clear()
        for clip in timeline.clips:
            if clip.kind in {"audio", "video"}:
                label = clip.label or clip.clip_id
                self.caption_source.addItem(f"{label}  •  {clip.kind}", clip.clip_id)
            elif clip.kind == "text":
                label = clip.label or clip.clip_id
                self.caption_clip_source.addItem(f"{label}  •  text", clip.clip_id)
                target = QListWidgetItem(label)
                target.setData(Qt.ItemDataRole.UserRole, clip.clip_id)
                target.setFlags(target.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                target.setCheckState(Qt.CheckState.Unchecked)
                self.caption_target_list.addItem(target)

    def _refresh_project_state(self, *_args):
        self._register_project_fonts()
        self._refresh_caption_sources()

    def _register_project_fonts(self):
        if not getattr(self.project_context, "is_open", False):
            return
        for asset in self.project_context.document.get("assets", []):
            if asset.get("media_type") != "font":
                continue
            path = str(asset.get("path") or "")
            if not path or path in self._registered_font_paths:
                continue
            if QFontDatabase.addApplicationFont(path) >= 0:
                self._registered_font_paths.add(path)

    def _selected_item_data(self, widget):
        item = widget.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _show_error(self, message: str):
        self.status.setText(message)
        self.status.setStyleSheet("color: #e5a45a;")
        QMessageBox.warning(self, "Creative Assets", message)

    def _show_success(self, message: str):
        self.status.setText(message)
        self.status.setStyleSheet("")

    def _preview_sound(self):
        selected = self._selected_item_data(self.sound_list)
        if not selected:
            return
        if self.player is None:
            self._show_error("Audio preview is unavailable in this desktop build.")
            return
        kind, sound_id = selected
        try:
            if kind == "mine":
                sound = next(item for item in list_mine_sounds() if item["id"] == sound_id)
                path = sound["path"]
            else:
                from .service import preview_builtin_sound_path
                path = str(preview_builtin_sound_path(sound_id))
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self.player.setLoopCount(1)
            self.player.setVolume(0.9)
            self.player.play()
        except Exception as exc:
            self._show_error(str(exc))

    def _add_selected_sound(self):
        selected = self._selected_item_data(self.sound_list)
        if not selected:
            return
        try:
            kind, sound_id = selected
            if kind == "mine":
                clip_id = add_mine_sound_to_timeline(self.project_context, sound_id)
            else:
                clip_id = add_builtin_sound_to_timeline(self.project_context, sound_id)
            self._show_success(f"Sound added to the active timeline: {clip_id}")
        except Exception as exc:
            self._show_error(str(exc))

    def _toggle_sound_favorite(self):
        selected = self._selected_item_data(self.sound_list)
        if not selected or selected[0] != "builtin":
            return
        favorites = set(self.settings.get("creative_assets.sound_favorites", []))
        if selected[1] in favorites:
            favorites.remove(selected[1])
        else:
            favorites.add(selected[1])
        self.settings.set("creative_assets.sound_favorites", sorted(favorites))
        self._populate_lists()

    def _import_mine_sound(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import WAV to Mine", "", "WAV audio (*.wav)")
        if not path:
            return
        try:
            sound = import_user_sound_to_mine(path)
            self._populate_lists()
            self._show_success(f'Added to Mine: {sound["name"]}')
        except Exception as exc:
            self._show_error(str(exc))

    def _remove_selected_mine_sound(self):
        selected = self._selected_item_data(self.sound_list)
        if not selected or selected[0] != "mine":
            self._show_error("Select a Mine sound to remove from the global library.")
            return
        try:
            removed = remove_mine_sound(selected[1])
            self._populate_lists()
            if removed:
                self._show_success(
                    "Removed the WAV from Mine. Any project-owned copies remain available in their projects."
                )
            else:
                self._show_error("That Mine sound is no longer present.")
        except Exception as exc:
            self._show_error(str(exc))

    def _add_selected_font(self):
        selected = self._selected_item_data(self.font_list)
        if not selected:
            return
        try:
            kind, value = selected
            if kind == "user":
                asset_ids = [add_user_font_to_project(self.project_context, value)]
                family = next(item["family"] for item in list_user_fonts() if item["id"] == value)
                gpu_note = " This font is local-only; GPU export will reject it explicitly."
            else:
                family = value
                asset_ids = add_font_to_project(self.project_context, family)
                gpu_note = " Script fallback fonts and their license notices were included."
            self._register_project_fonts()
            self._show_success(f"Installed {family} into this project.{gpu_note}")
        except Exception as exc:
            self._show_error(str(exc))

    def _import_user_font(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import a Custom Font", "", "Font files (*.ttf *.otf)"
        )
        if not path:
            return
        try:
            font_id = QFontDatabase.addApplicationFont(path)
            families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
            family = families[0] if families else ""
            if not family:
                family, accepted = QInputDialog.getText(self, "Font Family Name", "Enter the font family name:")
                if not accepted or not family.strip():
                    return
            license_note, accepted = QInputDialog.getText(
                self, "Font License Note", "License / provenance note (leave blank if unknown):"
            )
            if not accepted:
                return
            record = import_user_font_to_library(path, family, license_note)
            self._populate_lists()
            self._show_success(
                f'Imported {record["family"]} to Mine for local use. GPU export will reject unsupported custom fonts.'
            )
        except Exception as exc:
            self._show_error(str(exc))

    def _apply_font_to_text_clip(self):
        selected = self._selected_item_data(self.font_list)
        clip_id = self.caption_clip_source.currentData()
        if not selected or not clip_id:
            self._show_error("Select a font and a text clip in the Captions tab.")
            return
        try:
            kind, value = selected
            if kind == "user":
                family = next(item["family"] for item in list_user_fonts() if item["id"] == value)
            else:
                family = value
            applied = apply_font_to_text_clips(self.project_context, family, [clip_id])
            note = " Local-only font: GPU rendering is explicitly unsupported." if kind == "user" else ""
            self._show_success(f"Applied {family} to {len(applied)} text clip.{note}")
        except Exception as exc:
            self._show_error(str(exc))

    def _add_text_preset(self):
        preset_id = self._selected_item_data(self.text_preset_list)
        if not preset_id:
            return
        try:
            path = add_text_preset_to_project(self.project_context, preset_id)
            self._show_success(f"Text preset imported into the project: {path}")
        except Exception as exc:
            self._show_error(str(exc))

    def _create_title_clip(self):
        preset_id = self._selected_item_data(self.text_preset_list)
        if not preset_id:
            return
        text, accepted = QInputDialog.getMultiLineText(self, "Create Title Clip", "Title text:")
        if not accepted or not text.strip():
            return
        try:
            from .captions import add_title_clip
            clip_id = add_title_clip(self.project_context, text.strip(), preset_id)
            self._show_success(f"Title clip created: {clip_id}")
        except Exception as exc:
            self._show_error(str(exc))

    def _preview_selected_caption_preset(self, current, _previous=None):
        if current is None:
            return
        preset_id = current.data(Qt.ItemDataRole.UserRole)
        try:
            preset = builtin_caption_preset(preset_id)
            style = preset["style"]
            family = style.get("fontFamily", "Hanken Grotesk")
            size = max(10, min(54, round(float(style.get("fontSize", 0.05)) * 600)))
            font = QFont(family)
            font.setPointSize(size)
            font.setWeight(QFont.Weight(int(max(100, min(900, style.get("fontWeight", 600))))))
            self.caption_style_preview.setFont(font)
            self.caption_style_preview.setText(preset.get("sample") or "Sample caption")
            color = str(style.get("color") or "#ffffff")
            background = str(style.get("background") or "#171b26")
            self.caption_style_preview.setStyleSheet(
                f"color:{color};background:{background};padding:12px;"
                f"border-radius:{max(0, round(float(style.get('backgroundRadius', 0))*80))}px;"
            )
        except Exception as exc:
            self.caption_style_preview.setText(f"Preview unavailable: {exc}")

    def _checked_caption_clip_ids(self):
        result = []
        for index in range(self.caption_target_list.count()):
            item = self.caption_target_list.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                result.append(item.data(Qt.ItemDataRole.UserRole))
        return result

    def _all_caption_clip_ids(self):
        return [
            self.caption_target_list.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(self.caption_target_list.count())
        ]

    def _apply_builtin_selected(self):
        preset_id = self._selected_caption_preset()
        clip_ids = self._checked_caption_clip_ids()
        if not preset_id or not clip_ids:
            self._show_error("Select a built-in caption style and check one or more text clips.")
            return
        try:
            applied = apply_builtin_caption_preset(self.project_context, preset_id, clip_ids)
            self._show_success(f"Applied built-in caption style to {len(applied)} selected clips.")
        except Exception as exc:
            self._show_error(str(exc))

    def _apply_builtin_all(self):
        preset_id = self._selected_caption_preset()
        clip_ids = self._all_caption_clip_ids()
        if not preset_id or not clip_ids:
            self._show_error("Select a built-in caption style and ensure the project has text clips.")
            return
        try:
            applied = apply_builtin_caption_preset(self.project_context, preset_id, clip_ids)
            self._show_success(f"Applied built-in caption style to all {len(applied)} text clips.")
        except Exception as exc:
            self._show_error(str(exc))

    def _selected_caption_preset(self):
        return self._selected_item_data(self.caption_list)

    def _configure_gpu_captions(self):
        preset_id = self._selected_caption_preset()
        source_id = self.caption_source.currentData()
        if not preset_id or not source_id:
            self._show_error("Select one of the nine GPU caption styles and an audio/video source clip.")
            return
        try:
            word_group = None
            if self.caption_word_group_enabled.isChecked():
                word_group = {
                    "min": self.caption_word_group_min.value(),
                    "max": self.caption_word_group_max.value(),
                }
            request = configure_gpu_caption_request(
                self.project_context, source_id, preset_id,
                language=self.caption_language.currentData(),
                word_group=word_group,
                model=self.caption_model.currentData(),
            )
            self._show_success(
                f'GPU caption request saved for source clip {request["sourceClipId"]}. '
                "Upload the project through Render & Export → Remote GPU Worker."
            )
        except Exception as exc:
            self._show_error(str(exc))

    def _preview_srt(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load SRT captions for preview", "", "SubRip subtitles (*.srt)")
        if not path:
            return
        try:
            cues = parse_srt_file(path)
            self.staged_srt_cues = cues
            self.srt_preview_list.clear()
            for cue in cues:
                start = cue["start_ms"] / 1000.0
                end = cue["end_ms"] / 1000.0
                item = QListWidgetItem(f'{start:0.3f}s–{end:0.3f}s  •  {cue["text"]}')
                item.setData(Qt.ItemDataRole.UserRole, cue["index"])
                self.srt_preview_list.addItem(item)
            self._show_success(
                f"Staged {len(cues)} SRT cues. The project and undo history are unchanged until Apply."
            )
        except Exception as exc:
            self._show_error(str(exc))

    def _apply_staged_srt(self):
        if not self.staged_srt_cues:
            self._show_error("Load an SRT file and preview its cues first.")
            return
        try:
            preset_id = self._selected_caption_preset() or "cuda-caption.classic-subtitle"
            clip_ids = apply_srt_cues(self.project_context, self.staged_srt_cues, preset_id=preset_id)
            applied_count = len(clip_ids)
            self.staged_srt_cues = []
            self._show_success(f"Applied {applied_count} staged SRT cues as editable text clips.")
        except Exception as exc:
            self._show_error(str(exc))

    def _export_srt(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export SRT captions", "captions.srt", "SubRip subtitles (*.srt)")
        if not path:
            return
        try:
            Path(path).write_text(export_project_srt(self.project_context), encoding="utf-8")
            self._show_success(f"Exported captions to {path}")
        except Exception as exc:
            self._show_error(str(exc))

    def _export_word_timings(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export word timing JSON", "caption-word-timings.json", "JSON files (*.json)"
        )
        if not path:
            return
        try:
            Path(path).write_text(export_word_timings_json(self.project_context), encoding="utf-8")
            self._show_success(f"Exported word timing data to {path}")
        except Exception as exc:
            self._show_error(str(exc))

    def _save_custom_caption(self):
        preset_id = self._selected_caption_preset()
        clip_id = self.caption_clip_source.currentData()
        if not preset_id and not clip_id:
            self._show_error("Select a built-in caption style or an existing text clip.")
            return
        name, accepted = QInputDialog.getText(self, "Save Caption Preset", "Preset name:")
        if not accepted:
            return
        try:
            clip_id = self.caption_clip_source.currentData()
            word_group = None
            if self.caption_word_group_enabled.isChecked():
                word_group = {
                    "min": self.caption_word_group_min.value(),
                    "max": self.caption_word_group_max.value(),
                }
            if clip_id:
                saved = capture_caption_preset_from_clip(
                    self.project_context, clip_id, name, word_group=word_group
                )
            else:
                preset = builtin_caption_preset(preset_id)
                saved = self.caption_store.save(
                    name, {
                        "style": preset["style"], "transform": preset["position"],
                        "keyframes": preset.get("keyframes", []), "word_group": word_group,
                    }
                )
            self._refresh_custom_caption_presets()
            self._show_success(f'Saved custom caption preset: {saved["name"]}')
        except Exception as exc:
            self._show_error(str(exc))

    def _update_custom_caption(self):
        selected = self._selected_item_data(self.custom_caption_list)
        clip_id = self.caption_clip_source.currentData()
        if not selected or not clip_id:
            self._show_error("Select a saved custom preset and a text clip to update it.")
            return
        try:
            saved = update_custom_caption_preset_from_clip(self.project_context, selected, clip_id)
            self._refresh_custom_caption_presets()
            self._show_success(f'Updated custom caption preset: {saved["name"]}')
        except Exception as exc:
            self._show_error(str(exc))

    def _apply_custom_caption(self):
        selected = self._selected_item_data(self.custom_caption_list)
        clip_ids = self._checked_caption_clip_ids()
        if not clip_ids:
            clip_id = self.caption_clip_source.currentData()
            clip_ids = [clip_id] if clip_id else []
        if not selected or not clip_ids:
            self._show_error("Select a custom preset and one or more text clips.")
            return
        try:
            applied = apply_custom_caption_preset(self.project_context, selected, clip_ids)
            self._show_success(f"Applied custom caption style to {len(applied)} selected clips.")
        except Exception as exc:
            self._show_error(str(exc))

    def _apply_custom_caption_all(self):
        selected = self._selected_item_data(self.custom_caption_list)
        clip_ids = self._all_caption_clip_ids()
        if not selected or not clip_ids:
            self._show_error("Select a custom preset and ensure the project has text clips.")
            return
        try:
            applied = apply_custom_caption_preset(self.project_context, selected, clip_ids)
            self._show_success(f"Applied custom caption style to all {len(applied)} text clips.")
        except Exception as exc:
            self._show_error(str(exc))

    def _rename_custom_caption(self):
        selected = self._selected_item_data(self.custom_caption_list)
        if not selected:
            return
        name, accepted = QInputDialog.getText(self, "Rename Caption Preset", "New name:")
        if not accepted:
            return
        try:
            saved = self.caption_store.rename(selected, name)
            self._refresh_custom_caption_presets()
            self._show_success(f'Renamed caption preset: {saved["name"]}')
        except Exception as exc:
            self._show_error(str(exc))

    def _delete_custom_caption(self):
        selected = self._selected_item_data(self.custom_caption_list)
        if not selected:
            return
        if QMessageBox.question(self, "Delete Caption Preset", "Delete this custom caption preset?") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.caption_store.delete(selected)
            self._refresh_custom_caption_presets()
            self._show_success("Custom caption preset deleted.")
        except Exception as exc:
            self._show_error(str(exc))

    def _apply_custom_grade(self):
        recipe = {
            "id": "custom",
            "name": "Custom Adjust + LUT",
            "adjust": {},
            "lut_id": self.grade_lut.currentData(),
            "lut_intensity": self.grade_intensity.value(),
            "order": ["adjust", "lut"] if self.grade_include_adjust.isChecked() and self.grade_lut.currentData()
                     else (["adjust"] if self.grade_include_adjust.isChecked() else ["lut"]),
        }
        if self.grade_include_adjust.isChecked():
            recipe["adjust"] = {name: spin.value() for name, spin in self.grade_spins.items()}
        if not recipe["lut_id"] and not recipe["adjust"]:
            self._show_error("Enable an Adjust stage or choose a LUT.")
            return
        try:
            applied = apply_color_grading_recipe(
                self.project_context, recipe,
                include_images=self.grade_images.isChecked(),
                include_video=self.grade_video.isChecked(),
            )
            self._show_success(f"Applied native grading to {len(applied)} image/video clips.")
        except Exception as exc:
            self._show_error(str(exc))

    def _clear_grade(self):
        try:
            cleared = clear_color_grading(self.project_context)
            self._show_success(f"Cleared preset-owned grading from {len(cleared)} clips.")
        except Exception as exc:
            self._show_error(str(exc))

    def _add_filter_look_layer(self):
        look_id = self._selected_item_data(self.color_look_list)
        if not look_id:
            self._show_error("Select one of the 21 source filter looks first.")
            return
        try:
            clip_id = apply_filter_look_layer(
                self.project_context,
                look_id,
                opacity=self.color_look_opacity.value(),
            )
            self._show_success(f"Added full-duration filter look layer ({clip_id[:8]}).")
        except Exception as exc:
            self._show_error(str(exc))

    def _clear_filter_look_layers(self):
        try:
            removed = clear_filter_look_layers(self.project_context)
            self._show_success(f"Removed {len(removed)} Creative Assets filter look layer(s).")
        except Exception as exc:
            self._show_error(str(exc))

    def _add_overlay(self):
        overlay_id = self._selected_item_data(self.overlay_list)
        if not overlay_id:
            return
        try:
            clip_id = add_overlay_to_timeline(self.project_context, overlay_id)
            self._show_success(f"Overlay added to the active timeline: {clip_id}")
        except Exception as exc:
            self._show_error(str(exc))
