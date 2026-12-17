"""PySide6 C Builder workspace host."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path

from PySide6.QtCore import QThread, Signal, Qt, QSignalBlocker, QUrl, QSize
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QPushButton, QPlainTextEdit, QSpinBox, QTabWidget,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QInputDialog, QScrollArea,
)

from hyperfame.core.keyframes import KEYFRAME_PROPERTIES, INTERPOLATIONS, normalize_keyframes
from hyperfame.core.media_library import MediaAsset
from hyperfame.core.project import PROJECT_FILENAME, create_project, load_project, save_project
from hyperfame.core.settings import SettingsStore
from hyperfame.core.storage import safe_storage_name, storage_root, unique_storage_path
from hyperfame.preview.server import PreviewServer
import hyperfame.ui.browser_preview as browser_preview_module
from hyperfame.core.timeline import TimelineClip, TimelineDocument
from hyperfame.core.transcript import TranscriptCue
from hyperfame.core.timeline_ops import add_clip, add_track, remove_clip, split_clip, find_clip
from hyperfame.core.timeline_json import (
    apply_timeline_payload, build_timeline_payload,
    create_empty_timeline_payload, load_timeline_json, planner_state,
    save_planner_state, validate_project_timeline, write_timeline_json,
)

from .catalog import scan_library, merge_catalogs, keyword_for_asset
from .media_preview import create_media_preview
from .concat_bridge import import_concat_document, export_concat_document
from .engine import build_timeline, validate_production_readiness
from .models import CBuilderPreferences
from .manifest import load_project_manifest
from .narration import (
    duration_cues, export_srt, parse_transcript_file, probe_audio_duration, script_to_cues,
)


class _ScanWorker(QThread):
    finished_assets = Signal(object)
    failed = Signal(str)

    def __init__(self, folders: list[Path], parent=None) -> None:
        super().__init__(parent)
        self.folders = folders

    def run(self) -> None:
        try:
            catalogs = []
            for folder in self.folders:
                if folder.is_dir():
                    catalogs.append(scan_library(folder))
            self.finished_assets.emit(merge_catalogs(*catalogs))
        except Exception as exc:
            self.failed.emit(str(exc))


class _MediaPreviewWorker(QThread):
    completed_preview = Signal(str, str, str, int)

    def __init__(self, asset: MediaAsset, cache_dir: Path, generation: int, parent=None) -> None:
        super().__init__(parent)
        self.asset = asset
        self.cache_dir = cache_dir
        self.generation = generation

    def run(self) -> None:
        preview_path, message = create_media_preview(self.asset, self.cache_dir)
        self.completed_preview.emit(
            self.asset.asset_id, preview_path or "", message, self.generation
        )


class CBuilderHost(QWidget):
    """Isolated C Builder module; shares HyperFame's project and timeline contracts."""

    def __init__(self, settings: SettingsStore | None = None, project_context=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings or SettingsStore()
        self.project_context = project_context
        self.project_root: Path | None = None
        self.project: dict | None = None
        self.assets: list[MediaAsset] = []
        self.cues = []
        self.narration_sections: list[dict] = []
        self.manifest_path: str | None = None
        self.scan_worker: _ScanWorker | None = None
        self._scan_generation = 0
        self._scan_pending = False
        self._assets_by_id: dict[str, MediaAsset] = {}
        self._preview_worker: _MediaPreviewWorker | None = None
        self._preview_generation = 0
        self._pending_preview: tuple[MediaAsset, int] | None = None
        self.preferences = CBuilderPreferences()
        self.preview_plan: list[dict] | None = None
        self.preview_timeline: TimelineDocument | None = None
        self.preview_project: dict | None = None
        self.preview_signature: str | None = None
        self.preview_base_timeline: str | None = None
        self.preview_intro_duration = 0.0
        self.preview_preferences: CBuilderPreferences | None = None

        layout = QVBoxLayout(self)
        heading = QLabel("Timeline Planner")
        heading.setStyleSheet("font-size: 22px; font-weight: 600;")
        layout.addWidget(heading)
        layout.addWidget(QLabel(
            "JSON-driven visual storyboard, media inventory, narration and production requirements. "
            "The active project's native timeline JSON controls scene order and timing."
        ))

        self.tabs = QTabWidget()
        if self.project_context is None:
            self.tabs.addTab(self._project_tab(), "Project")
        else:
            self.tabs.addTab(self._shared_project_tab(), "Active Project")
        self.tabs.addTab(self._media_tab(), "Media Library")
        self.tabs.addTab(self._narration_tab(), "Narration & Script")
        self.tabs.addTab(self._planning_tab(), "Scene Planning")
        self.timeline_tab = self._scene_tab()
        self.tabs.addTab(self.timeline_tab, "Timeline Planner")
        self.tabs.addTab(self._style_tab(), "Typography & Composition")
        self.tabs.addTab(self._motion_tab(), "Motion & Keyframes")
        # Keep legacy widgets instantiated for compatibility with project/MCP
        # adapters, but expose only the JSON-first planner workflow.
        self.tabs.hide()
        self.json_workspace = self._build_json_workspace()
        self.workspace_tabs = QTabWidget(self)
        self.workspace_tabs.setDocumentMode(True)
        self.workspace_tabs.addTab(self.json_workspace, "Timeline & Editing")
        self.creative_assets_panel = None
        if self.project_context is not None:
            # Reuse the full source-backed font, title, caption and preset system
            # inside C Builder rather than exposing disconnected placeholder controls.
            from hyperfame.modules.creative_assets.panel import CreativeAssetsPanel
            self.creative_assets_panel = CreativeAssetsPanel(
                self.settings, self.project_context, parent=self
            )
            self.workspace_tabs.addTab(self.creative_assets_panel, "Typography & Creative Assets")
        layout.addWidget(self.workspace_tabs, 1)
        if self.project_context is not None:
            self.project_context.projectChanged.connect(self._on_shared_project_changed)
            self.project_context.projectUpdated.connect(self._on_shared_project_updated)
            if self.project_context.is_open:
                self._on_shared_project_changed(self.project_context.root, self.project_context.document)

    def _build_json_workspace(self) -> QWidget:
        """Expose native media, timeline, clip inspector and keyframe editing."""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 12, 10, 10)
        layout.setSpacing(8)

        heading = QLabel("C Builder · Native Timeline Editor")
        heading.setStyleSheet("font-size: 18px; font-weight: 700;")
        layout.addWidget(heading)
        description = QLabel(
            "Edit the active HyperFame project directly. Media, tracks, clip timing, "
            "transforms and keyframes are saved to the native project timeline."
        )
        description.setWordWrap(True)
        layout.addWidget(description)

        project_card = QFrame(page)
        project_card.setObjectName("PanelSubtle")
        project_layout = QVBoxLayout(project_card)
        project_layout.setContentsMargins(12, 8, 12, 8)
        project_layout.setSpacing(4)
        self.json_project_status = QLabel("No project selected. Open a project using the main project selector.")
        self.json_project_status.setWordWrap(True)
        project_layout.addWidget(self.json_project_status)
        self.json_inventory_status = QLabel("Media inventory is scanned automatically when a project opens.")
        self.json_inventory_status.setObjectName("Muted")
        project_layout.addWidget(self.json_inventory_status)
        self.json_timeline_status = QLabel("No timeline loaded.")
        project_layout.addWidget(self.json_timeline_status)
        layout.addWidget(project_card)

        import_row = QHBoxLayout()
        self.import_timeline_json_button = QPushButton("Import Timeline JSON")
        self.import_timeline_json_button.setObjectName("Primary")
        self.import_timeline_json_button.clicked.connect(self._import_timeline_json)
        import_row.addWidget(self.import_timeline_json_button)
        import_row.addStretch(1)
        layout.addLayout(import_row)
        self.json_import_status = QLabel("Timeline JSON is the source of truth for scene order, timing and media references.")
        self.json_import_status.setWordWrap(True)
        self.json_import_status.setObjectName("Muted")
        layout.addWidget(self.json_import_status)

        media_panel = QFrame(page)
        media_panel.setObjectName("PanelSubtle")
        media_layout = QVBoxLayout(media_panel)
        media_layout.setContentsMargins(10, 8, 10, 8)
        media_layout.setSpacing(5)
        media_layout.addWidget(QLabel("MEDIA LIBRARY"))
        media_form = QFormLayout()
        for title, field in (
            ("Main clips", self.media_folder),
            ("Supporting clips", self.support_folder),
            ("Narration", self.narration_folder),
            ("Music", self.music_folder),
            ("Intro", self.intro_folder),
        ):
            browse = QPushButton("Browse…")
            browse.clicked.connect(
                lambda _checked=False, target=field, name=title: self._browse_library(target, name)
            )
            row = QHBoxLayout()
            row.addWidget(field, 1)
            row.addWidget(browse)
            media_form.addRow(title, row)
        media_layout.addLayout(media_form)
        media_filters = QHBoxLayout()
        media_filters.addWidget(self.media_filter)
        media_filters.addWidget(self.media_search, 1)
        media_layout.addLayout(media_filters)
        media_actions = QHBoxLayout()
        media_actions.addWidget(self.scan_button)
        add_media = QPushButton("Add Selected Media to Timeline")
        add_media.clicked.connect(self._add_selected_media)
        media_actions.addWidget(add_media)
        media_actions.addWidget(self.media_status, 1)
        media_layout.addLayout(media_actions)
        media_layout.addWidget(self.media_table, 1)
        layout.addWidget(media_panel, 2)

        editor_panel = QFrame(page)
        editor_panel.setObjectName("PanelSubtle")
        editor_layout = QVBoxLayout(editor_panel)
        editor_layout.setContentsMargins(10, 8, 10, 8)
        editor_layout.setSpacing(6)
        editor_layout.addWidget(QLabel("TIMELINE CLIPS"))
        self.editor_table = QTableWidget(0, 6, editor_panel)
        self.editor_table.setHorizontalHeaderLabels(
            ["Start (s)", "Duration (s)", "Track", "Type", "Media / Label", "Clip ID"]
        )
        self.editor_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.editor_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.editor_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.editor_table.setColumnHidden(5, True)
        self.editor_table.currentCellChanged.connect(self._select_editor_clip_row)
        editor_layout.addWidget(self.editor_table, 2)

        operations = QHBoxLayout()
        for title, callback in (
            ("Add Track", self._add_editor_track),
            ("Duplicate", self._duplicate_selected_clip),
            ("Split", self._split_selected_clip),
            ("Delete", self._remove_clip),
            ("Ripple Delete", self._ripple_remove_clip),
            ("Move Earlier", self._move_scene_up),
            ("Move Later", self._move_scene_down),
            ("Save", self._save_project),
        ):
            button = QPushButton(title)
            button.clicked.connect(callback)
            operations.addWidget(button)
        editor_layout.addLayout(operations)
        track_operations = QHBoxLayout()
        for title, callback in (
            ("Track Up", lambda: self._move_editor_track(-1)),
            ("Track Down", lambda: self._move_editor_track(1)),
            ("Delete Track", self._delete_editor_track),
        ):
            button = QPushButton(title)
            button.clicked.connect(callback)
            track_operations.addWidget(button)
        track_operations.addStretch(1)
        editor_layout.addLayout(track_operations)

        self.clip_start = QDoubleSpinBox()
        self.clip_start.setRange(0, 86400)
        self.clip_start.setDecimals(3)
        self.clip_start.setSuffix(" s")
        self.split_time = QDoubleSpinBox()
        self.split_time.setRange(0, 86400)
        self.split_time.setDecimals(3)
        self.split_time.setSuffix(" s")
        inspector = QFormLayout()
        inspector.addRow("Timeline start", self.clip_start)
        inspector.addRow("Track", self.clip_track)
        self.clip_track.show()
        inspector.addRow("Duration", self.clip_duration)
        inspector.addRow("Source in", self.clip_source_in)
        inspector.addRow("Playback speed", self.clip_speed)
        inspector.addRow("Audio gain", self.clip_volume)
        inspector.addRow("Opacity", self.clip_opacity)
        inspector.addRow("Split at timeline time", self.split_time)
        editor_layout.addLayout(inspector)
        apply_clip = QPushButton("Apply Clip Properties")
        apply_clip.clicked.connect(self._apply_clip_properties)
        editor_layout.addWidget(apply_clip)

        editor_layout.addWidget(QLabel("MOTION & KEYFRAMES"))
        motion_form = QFormLayout()
        motion_form.addRow("Property", self.motion_property)
        motion_form.addRow("Local time", self.motion_time)
        motion_form.addRow("Value", self.motion_value)
        motion_form.addRow("Interpolation", self.motion_interpolation)
        editor_layout.addLayout(motion_form)
        key_actions = QHBoxLayout()
        set_key = QPushButton("Set / Update Keyframe")
        set_key.clicked.connect(self._add_keyframe)
        delete_key = QPushButton("Delete Selected Keyframe")
        delete_key.clicked.connect(self._delete_keyframe)
        key_actions.addWidget(set_key)
        key_actions.addWidget(delete_key)
        key_actions.addWidget(self.keyframe_status, 1)
        editor_layout.addLayout(key_actions)
        editor_layout.addWidget(self.keyframe_table, 1)

        style_panel = QFrame(editor_panel)
        style_panel.setObjectName("PanelSubtle")
        style_layout = QVBoxLayout(style_panel)
        style_layout.setContentsMargins(8, 8, 8, 8)
        style_layout.addWidget(QLabel("TYPOGRAPHY & COMPOSITION"))
        style_form = QFormLayout()
        for title, widget in (
            ("Font family", self.font_family),
            ("Font size", self.font_size),
            ("Font weight", self.caption_weight),
            ("Italic", self.caption_italic),
            ("Text color", self.caption_color),
            ("Outline color", self.caption_outline),
            ("Outline width", self.caption_stroke_width),
            ("Text alignment", self.caption_align),
            ("Caption position", self.caption_position),
            ("Text shadow", self.caption_shadow),
            ("Text background", self.caption_background),
            ("Background opacity", self.caption_background_opacity),
            ("Background padding X", self.caption_background_padding_x),
            ("Background padding Y", self.caption_background_padding_y),
            ("Background corner radius", self.caption_background_radius),
            ("Letter spacing", self.caption_tracking),
            ("Line height", self.caption_line_height),
            ("Text opacity", self.caption_opacity),
            ("Maximum text width", self.caption_max_width),
            ("Text animation", self.caption_animation),
            ("Media fit", self.fit_mode),
            ("Canvas background", self.background_color),
            ("Transition", self.transition),
            ("Visual opacity", self.opacity),
            ("Music source", self.music_combo),
            ("Enable music", self.music_enabled),
            ("Music volume", self.music_volume),
            ("Music under supporting clips", self.music_supporting_volume),
        ):
            style_form.addRow(title, widget)
        style_layout.addLayout(style_form)
        apply_style = QPushButton("Apply Typography & Composition")
        apply_style.clicked.connect(self._apply_style)
        style_layout.addWidget(apply_style)
        editor_layout.addWidget(style_panel)

        editor_scroll = QScrollArea(page)
        editor_scroll.setWidgetResizable(True)
        editor_scroll.setWidget(editor_panel)
        layout.addWidget(editor_scroll, 3)

        self._refresh_json_workspace_status()
        return page

    def _select_editor_clip_row(self, row: int, *_args) -> None:
        if row < 0 or not hasattr(self, "editor_table"):
            return
        cell = self.editor_table.item(row, 0)
        clip_id = cell.data(Qt.ItemDataRole.UserRole) if cell else None
        if not clip_id:
            return
        for table_row in range(self.timeline_table.rowCount()):
            bridge = self.timeline_table.item(table_row, 0)
            if bridge and bridge.data(Qt.ItemDataRole.UserRole) == clip_id:
                self.timeline_table.selectRow(table_row)
                self._load_clip_inspector()
                return

    def _refresh_json_editor(self) -> None:
        if not hasattr(self, "editor_table"):
            return
        table = self.editor_table
        selected_id = self._selected_clip_id()
        table_blocker = QSignalBlocker(table)
        if not self.project:
            table.setRowCount(0)
            del table_blocker
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
        except (TypeError, ValueError):
            table.setRowCount(0)
            del table_blocker
            return
        tracks = {track.track_id: track.name for track in timeline.tracks}
        assets = {
            str(row.get("asset_id")): str(row.get("filename") or row.get("path") or row.get("asset_id"))
            for row in self.project.get("assets", []) if isinstance(row, dict)
        }
        ordered = sorted(timeline.clips, key=lambda clip: (clip.start, tracks.get(clip.track_id, ""), clip.clip_id))
        table.setRowCount(len(ordered))
        selected_row = -1
        for row, clip in enumerate(ordered):
            values = [
                f"{clip.start:.3f}", f"{clip.duration:.3f}",
                tracks.get(clip.track_id, clip.track_id), clip.kind,
                clip.label or assets.get(clip.asset_id, clip.asset_id), clip.clip_id,
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, clip.clip_id)
                table.setItem(row, column, item)
            if clip.clip_id == selected_id:
                selected_row = row
        table.setCurrentCell(selected_row, 0)
        del table_blocker

    def _add_editor_track(self) -> None:
        if not self.project or not self.project_root:
            QMessageBox.information(self, "C Builder", "Open a project first.")
            return
        name, accepted = QInputDialog.getText(self, "Add Track", "Track name:")
        if not accepted or not name.strip():
            return
        kind, accepted = QInputDialog.getItem(
            self, "Track Type", "Track type:",
            ["video", "image", "audio", "text", "overlay"], 0, False,
        )
        if not accepted:
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            add_track(timeline, name, kind=kind)
            self.project["timeline"] = timeline.to_dict()
            self._save_active_project()
            self._refresh_timeline()
            self.json_import_status.setText(f"Track added: {name} ({kind}).")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Add Track", str(exc))

    def _move_editor_track(self, direction: int) -> None:
        if not self.project or not self.project_root:
            return
        track_id = self.clip_track.currentData()
        if not track_id:
            QMessageBox.information(self, "Tracks", "Select a track in the clip inspector first.")
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            ordered = sorted(timeline.tracks, key=lambda item: (item.order, item.track_id))
            index = next(i for i, item in enumerate(ordered) if item.track_id == track_id)
            target = index + direction
            if target < 0 or target >= len(ordered):
                return
            ordered[index], ordered[target] = ordered[target], ordered[index]
            for order, track in enumerate(ordered):
                track.order = order
            self.project["timeline"] = timeline.to_dict()
            self._save_active_project()
            self._refresh_timeline()
            self.json_import_status.setText("Track layer order updated.")
        except (OSError, ValueError, StopIteration) as exc:
            QMessageBox.warning(self, "Move Track", str(exc))

    def _delete_editor_track(self) -> None:
        if not self.project or not self.project_root:
            return
        track_id = self.clip_track.currentData()
        if not track_id:
            QMessageBox.information(self, "Tracks", "Select a track in the clip inspector first.")
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            track = next(item for item in timeline.tracks if item.track_id == track_id)
            clip_count = sum(1 for clip in timeline.clips if clip.track_id == track_id)
            answer = QMessageBox.question(
                self, "Delete Track",
                f"Delete '{track.name}' and its {clip_count} clip(s)? This cannot be undone.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            timeline.tracks = [item for item in timeline.tracks if item.track_id != track_id]
            timeline.clips = [item for item in timeline.clips if item.track_id != track_id]
            for order, item in enumerate(sorted(timeline.tracks, key=lambda row: (row.order, row.track_id))):
                item.order = order
            timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
            timeline.validate()
            self.project["timeline"] = timeline.to_dict()
            self._save_active_project()
            self._refresh_timeline()
            self.json_import_status.setText(f"Track deleted: {track.name}.")
        except (OSError, ValueError, StopIteration) as exc:
            QMessageBox.warning(self, "Delete Track", str(exc))

    def _duplicate_selected_clip(self) -> None:
        if not self.project or not self.project_root:
            return
        clip_id = self._selected_clip_id()
        if not clip_id:
            QMessageBox.information(self, "Duplicate Clip", "Select a timeline clip first.")
            return
        try:
            import uuid
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            original = find_clip(timeline, clip_id)
            duplicate = deepcopy(original)
            duplicate.clip_id = str(uuid.uuid4())
            duplicate.start = original.end
            duplicate.label = f"{original.label} (Copy)" if original.label else "Clip Copy"
            timeline.clips.append(duplicate)
            timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
            timeline.validate()
            self.project["timeline"] = timeline.to_dict()
            self._save_active_project()
            self._refresh_timeline()
            self._select_scene_by_id(duplicate.clip_id)
            self.json_import_status.setText("Clip duplicated after the selected clip.")
        except (OSError, ValueError, StopIteration) as exc:
            QMessageBox.warning(self, "Duplicate Clip", str(exc))

    def _split_selected_clip(self) -> None:
        if not self.project or not self.project_root:
            return
        clip_id = self._selected_clip_id()
        if not clip_id:
            QMessageBox.information(self, "Split Clip", "Select a timeline clip first.")
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            _first, second = split_clip(timeline, clip_id, self.split_time.value())
            self.project["timeline"] = timeline.to_dict()
            self._save_active_project()
            self._refresh_timeline()
            self._select_scene_by_id(second.clip_id)
            self.json_import_status.setText(f"Clip split at {self.split_time.value():.3f}s.")
        except (OSError, ValueError, StopIteration) as exc:
            QMessageBox.warning(self, "Split Clip", str(exc))

    def _ripple_remove_clip(self) -> None:
        self._edit_clip(lambda timeline, ident: remove_clip(timeline, ident, ripple=True))

    def _refresh_json_workspace_status(self) -> None:
        if not hasattr(self, "json_project_status"):
            return
        if not self.project or not self.project_root:
            self.json_project_status.setText("No project selected. Open a project using the main project selector.")
            self.json_inventory_status.setText("Media inventory is scanned automatically when a project opens.")
            self.json_timeline_status.setText("No timeline loaded.")
            self.import_timeline_json_button.setEnabled(False)
            self._refresh_json_editor()
            return
        self.json_project_status.setText(
            f"{self.project.get('title', self.project_root.name)}\n{self.project_root}"
        )
        self.json_inventory_status.setText(self.media_status.text())
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            visual_count = sum(1 for clip in timeline.clips if clip.kind in {"video", "image"})
            self.json_timeline_status.setText(
                f"Timeline: {visual_count} visual scenes · {len(timeline.clips)} total clips · "
                f"{timeline.duration:.2f}s"
            )
        except (TypeError, ValueError):
            self.json_timeline_status.setText("Timeline JSON needs validation.")
        busy = bool(self.scan_worker and self.scan_worker.isRunning())
        self.import_timeline_json_button.setEnabled(not busy)
        if busy:
            self.json_import_status.setText(
                "Media inventory scan in progress. Timeline import will be available when it finishes."
            )
        self._refresh_json_editor()

    def _project_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.project_path = QLineEdit()
        self.project_path.setPlaceholderText("Choose a project folder")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_project)
        path_row = QHBoxLayout()
        path_row.addWidget(self.project_path, 1)
        path_row.addWidget(browse)
        form.addRow("Project folder", path_row)
        layout.addLayout(form)

        actions = QHBoxLayout()
        open_button = QPushButton("Open / Create Project")
        open_button.clicked.connect(self._open_project)
        scan_button = QPushButton("Scan Project Libraries")
        scan_button.clicked.connect(self._scan_media)
        actions.addWidget(open_button)
        actions.addWidget(scan_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        native_actions = QHBoxLayout()
        import_native = QPushButton("Import Native Concat JSON…")
        import_native.clicked.connect(self._import_concat_json)
        export_native = QPushButton("Export Native Concat JSON…")
        export_native.clicked.connect(self._export_concat_json)
        native_actions.addWidget(import_native)
        native_actions.addWidget(export_native)
        native_actions.addStretch(1)
        layout.addLayout(native_actions)
        self.project_status = QLabel("No C Builder project open.")
        self.project_status.setWordWrap(True)
        layout.addWidget(self.project_status)
        layout.addWidget(QLabel(
            "Recognized folders: Clips, Supporting clips, Narration, Music and intro/<project-name>. "
            "If a folder is absent, choose its location in the Media Library tab."
        ))
        layout.addStretch(1)
        return page

    def _shared_project_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.project_path = QLineEdit()
        self.project_path.setReadOnly(True)
        self.project_path.setPlaceholderText("No active project")
        self.project_status = QLabel("Open a project from the HyperFame project selector.")
        self.project_status.setWordWrap(True)
        layout.addWidget(QLabel("Shared active project"))
        layout.addWidget(self.project_path)
        layout.addWidget(self.project_status)
        layout.addWidget(QLabel("Project selection is managed by HyperFame. All Studio tools use this same project."))
        layout.addStretch(1)
        return page

    def _on_shared_project_changed(self, root, document) -> None:
        self._clear_preview_state()
        self._scan_generation += 1
        self._scan_pending = False
        self._preview_generation += 1
        self._pending_preview = None
        self.project_root = Path(root) if root else None
        self.project = document
        self.assets = []
        self._assets_by_id = {}
        self.cues = []
        self.narration_sections = []
        if not self.project_root or not self.project:
            self.project_path.clear()
            self.project_status.setText("No active project. Open or create one in HyperFame.")
            self.media_status.setText("No active project.")
            self.media_table.setRowCount(0)
            self.media_preview_label.setPixmap(QPixmap())
            self.media_preview_label.setText("No active project")
            self.media_preview_details.setText("Open a project to browse media.")
            self.keyword_table.setRowCount(0)
            self.support_table.setRowCount(0)
            self.cue_table.setRowCount(0)
            self.section_table.setRowCount(0)
            self.timeline_table.setRowCount(0)
            self.scene_cards.clear()
            self.keyframe_table.setRowCount(0)
            self.keyframe_status.setText("No scene selected.")
            self._refresh_json_workspace_status()
            return
        self.project_path.setText(str(self.project_root))
        self.project_status.setText(f"{self.project.get('title', self.project_root.name)}\n{self.project_root}")
        self._set_default_folders(self.project_root)
        self._restore_preferences()
        self._restore_planner_controls()
        self._scan_media()
        self._refresh_timeline()
        self._refresh_json_workspace_status()

    def _on_shared_project_updated(self, root, document) -> None:
        """Refresh project-backed scene data without discarding the media scan or editor state."""
        if not root or not document:
            return
        self._clear_preview_state()
        self.project_root = Path(root)
        self.project = document
        self.project_name.setText(str(document.get("title", self.project_root.name)))
        state = document.get("metadata", {}).get("c_builder", {})
        saved_preferences = CBuilderPreferences.from_dict(state.get("preferences", {}))
        self.output_folder.setText(str(storage_root()))
        self.project_status.setText(f"{document.get('title', self.project_root.name)}\\n{self.project_root}")
        self._restore_planner_controls()
        self._refresh_timeline()
        self._refresh_json_workspace_status()
    def _save_active_project(self) -> None:
        if not self.project or not self.project_root:
            raise ValueError("Open a HyperFame project first.")
        save_project(self.project_root, self.project)
        if self.project_context is not None:
            self.project_context.replace_document(self.project, persist=False)

    def _media_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.media_folder = QLineEdit()
        self.support_folder = QLineEdit()
        self.narration_folder = QLineEdit()
        self.music_folder = QLineEdit()
        self.intro_folder = QLineEdit()
        for label, field in (
            ("Main Clips", self.media_folder),
            ("Supporting clips", self.support_folder),
            ("Narration", self.narration_folder),
            ("Music", self.music_folder),
            ("Project intro", self.intro_folder),
        ):
            browse = QPushButton("Browse…")
            browse.clicked.connect(lambda _checked=False, target=field, title=label: self._browse_library(target, title))
            row = QHBoxLayout()
            row.addWidget(field, 1)
            row.addWidget(browse)
            form.addRow(label, row)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.scan_button = QPushButton("Scan Libraries")
        self.scan_button.clicked.connect(self._scan_media)
        actions.addWidget(self.scan_button)
        add_selected = QPushButton("Add Selected Asset to Scenes")
        add_selected.clicked.connect(self._add_selected_media)
        actions.addWidget(add_selected)
        self.media_status = QLabel("No media scanned.")
        actions.addWidget(self.media_status, 1)
        layout.addLayout(actions)

        filters = QHBoxLayout()
        self.media_filter = QComboBox()
        for label, value in (
            ("All Media", "all"), ("Videos", "video"), ("Images", "image"),
            ("Audio", "audio"), ("Speech", "speech"), ("Processed", "processed"),
        ):
            self.media_filter.addItem(label, value)
        self.media_filter.currentIndexChanged.connect(self._filter_media)
        self.media_search = QLineEdit()
        self.media_search.setPlaceholderText("Search filename, folder or media type…")
        self.media_search.textChanged.connect(self._filter_media)
        filters.addWidget(self.media_filter)
        filters.addWidget(self.media_search, 1)
        layout.addLayout(filters)

        browser = QHBoxLayout()
        self.media_table = QTableWidget(0, 7)
        self.media_table.setHorizontalHeaderLabels(
            ["Use", "Filename", "Type", "Duration", "Dimensions", "Size", "Keyword group"]
        )
        self.media_table.horizontalHeader().setStretchLastSection(True)
        self.media_table.setSortingEnabled(False)
        self.media_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.media_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.media_table.currentCellChanged.connect(lambda *_args: self._preview_selected_media())
        browser.addWidget(self.media_table, 1)

        preview_panel = QVBoxLayout()
        self.media_preview_label = QLabel("Select media to preview")
        self.media_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.media_preview_label.setMinimumSize(280, 180)
        self.media_preview_label.setMaximumWidth(360)
        self.media_preview_label.setStyleSheet(
            "background: #111827; border: 1px solid #334155; border-radius: 8px; color: #94A3B8;"
        )
        self.media_preview_details = QLabel("Image, video and audio previews appear here.")
        self.media_preview_details.setWordWrap(True)
        self.media_preview_details.setMaximumWidth(360)
        preview_panel.addWidget(self.media_preview_label, 1)
        preview_panel.addWidget(self.media_preview_details)
        browser.addLayout(preview_panel)
        layout.addLayout(browser, 1)

        layout.addWidget(QLabel("Keyword groups — enable/disable groups and adjust planning weight (0–100)."))
        self.keyword_table = QTableWidget(0, 5)
        self.keyword_table.setHorizontalHeaderLabels(["Use", "Keyword", "Type", "Assets", "Weight"])
        self.keyword_table.horizontalHeader().setStretchLastSection(True)
        self.keyword_table.setMaximumHeight(190)
        layout.addWidget(self.keyword_table)
        layout.addWidget(QLabel(
            "Supporting clips — select optional inserts and set their narration-clock anchor and source range."
        ))
        self.support_table = QTableWidget(0, 6)
        self.support_table.setHorizontalHeaderLabels(
            ["Use", "Filename", "Type", "Anchor (s)", "Source in (s)", "Source out (s)"]
        )
        self.support_table.horizontalHeader().setStretchLastSection(True)
        self.support_table.setMaximumHeight(210)
        layout.addWidget(self.support_table)
        return page

    def _narration_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.narration_combo = QComboBox()
        self.narration_combo.addItem("No narration audio", "")
        form.addRow("Narration audio", self.narration_combo)
        layout.addLayout(form)
        actions = QHBoxLayout()
        import_button = QPushButton("Import SRT / WebVTT / JSON…")
        import_button.clicked.connect(self._import_transcript)
        script_button = QPushButton("Build cues from script")
        script_button.clicked.connect(self._script_to_cues)
        actions.addWidget(import_button)
        actions.addWidget(script_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        manifest_actions = QHBoxLayout()
        load_manifest_button = QPushButton("Load Ordered Section Manifest…")
        load_manifest_button.clicked.connect(self._load_project_manifest_dialog)
        clear_manifest_button = QPushButton("Clear Sections")
        clear_manifest_button.clicked.connect(self._clear_project_manifest)
        manifest_actions.addWidget(load_manifest_button)
        manifest_actions.addWidget(clear_manifest_button)
        manifest_actions.addStretch(1)
        layout.addLayout(manifest_actions)
        self.manifest_status = QLabel("No ordered narration manifest loaded.")
        self.manifest_status.setWordWrap(True)
        layout.addWidget(self.manifest_status)
        self.section_table = QTableWidget(0, 4)
        self.section_table.setHorizontalHeaderLabels(["Section", "Narration audio", "Duration (s)", "Offset (s)"])
        self.section_table.horizontalHeader().setStretchLastSection(True)
        self.section_table.setMaximumHeight(135)
        layout.addWidget(self.section_table)
        layout.addWidget(QLabel("Editable narration script (paragraphs become approximate timed sections):"))
        self.script_edit = QPlainTextEdit()
        self.script_edit.setPlaceholderText("Paste narration text here, or import a timestamped transcript.")
        self.script_edit.setMaximumHeight(140)
        layout.addWidget(self.script_edit)
        self.cue_status = QLabel("No transcript cues loaded.")
        layout.addWidget(self.cue_status)
        self.cue_table = QTableWidget(0, 4)
        self.cue_table.setHorizontalHeaderLabels(["#", "Start", "End", "Narration text"])
        self.cue_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.cue_table, 1)
        export_row = QHBoxLayout()
        export_srt_button = QPushButton("Export Edited Captions as SRT…")
        export_srt_button.clicked.connect(self._export_srt)
        export_row.addWidget(export_srt_button)
        export_row.addStretch(1)
        layout.addLayout(export_row)
        return page

    def _planning_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()

        self.project_name = QLineEdit()
        self.project_name.setPlaceholderText("Project name")
        form.addRow("Project name / metadata", self.project_name)
        self.output_folder = QLineEdit(str(storage_root()))
        self.output_folder.setReadOnly(True)
        form.addRow("Render output location", self.output_folder)

        self.video_percent = QDoubleSpinBox()
        self.video_percent.setRange(0, 100)
        self.video_percent.setDecimals(1)
        self.video_percent.setValue(70)
        self.image_percent = QDoubleSpinBox()
        self.image_percent.setRange(0, 100)
        self.image_percent.setDecimals(1)
        self.image_percent.setValue(30)
        self.video_percent.valueChanged.connect(lambda value: self._sync_mix("video", value))
        self.image_percent.valueChanged.connect(lambda value: self._sync_mix("image", value))
        mix_row = QHBoxLayout()
        mix_row.addWidget(QLabel("Video"))
        mix_row.addWidget(self.video_percent)
        mix_row.addWidget(QLabel("Image"))
        mix_row.addWidget(self.image_percent)
        form.addRow("Overall visual allocation", mix_row)

        self.opening_video_percent = QDoubleSpinBox()
        self.opening_video_percent.setRange(0, 100)
        self.opening_video_percent.setDecimals(1)
        self.opening_video_percent.setValue(65)
        self.ending_video_percent = QDoubleSpinBox()
        self.ending_video_percent.setRange(0, 100)
        self.ending_video_percent.setDecimals(1)
        self.ending_video_percent.setValue(5)
        distribution_row = QHBoxLayout()
        distribution_row.addWidget(QLabel("Opening"))
        distribution_row.addWidget(self.opening_video_percent)
        distribution_row.addWidget(QLabel("Ending"))
        distribution_row.addWidget(self.ending_video_percent)
        form.addRow("Video distribution preference (%)", distribution_row)

        self.scene_seconds = QDoubleSpinBox()
        self.scene_seconds.setRange(0.25, 300)
        self.scene_seconds.setValue(4.0)
        form.addRow("Fallback scene duration (seconds)", self.scene_seconds)

        self.intro_mode = QComboBox()
        self.intro_mode.addItem("Disabled", "disabled")
        self.intro_mode.addItem("Automatic", "automatic")
        self.intro_mode.setCurrentIndex(1)
        form.addRow("Intro mode", self.intro_mode)
        self.intro_combo = QComboBox()
        self.intro_combo.addItem("No intro", "")
        form.addRow("Opening video", self.intro_combo)
        self.intro_duration = QDoubleSpinBox()
        self.intro_duration.setRange(0, 3600)
        self.intro_duration.setValue(0)
        form.addRow("Intro target / total duration (seconds; 0 = source duration)", self.intro_duration)
        self.intro_min_seconds = QDoubleSpinBox()
        self.intro_min_seconds.setRange(0.1, 3600)
        self.intro_min_seconds.setValue(2.0)
        self.intro_max_seconds = QDoubleSpinBox()
        self.intro_max_seconds.setRange(0.1, 3600)
        self.intro_max_seconds.setValue(3600.0)
        intro_range = QHBoxLayout()
        intro_range.addWidget(QLabel("Minimum"))
        intro_range.addWidget(self.intro_min_seconds)
        intro_range.addWidget(QLabel("Maximum"))
        intro_range.addWidget(self.intro_max_seconds)
        form.addRow("Intro duration range (seconds)", intro_range)

        self.intro_narration_combo = QComboBox()
        self.intro_narration_combo.addItem("No intro narration", "")
        form.addRow("Intro narration audio", self.intro_narration_combo)
        self.intro_music_combo = QComboBox()
        self.intro_music_combo.addItem("No intro music", "")
        form.addRow("Intro music audio", self.intro_music_combo)
        self.intro_music_volume = QDoubleSpinBox()
        self.intro_music_volume.setRange(0, 1)
        self.intro_music_volume.setSingleStep(0.05)
        self.intro_music_volume.setValue(0.15)
        form.addRow("Intro music volume", self.intro_music_volume)

        self.image_min_seconds = QDoubleSpinBox()
        self.image_min_seconds.setRange(0.1, 3600)
        self.image_min_seconds.setValue(3.0)
        self.image_max_seconds = QDoubleSpinBox()
        self.image_max_seconds.setRange(0.1, 3600)
        self.image_max_seconds.setValue(5.0)
        image_range = QHBoxLayout()
        image_range.addWidget(QLabel("Minimum"))
        image_range.addWidget(self.image_min_seconds)
        image_range.addWidget(QLabel("Maximum"))
        image_range.addWidget(self.image_max_seconds)
        form.addRow("Image duration range (seconds)", image_range)

        self.video_min_seconds = QDoubleSpinBox()
        self.video_min_seconds.setRange(0.1, 3600)
        self.video_min_seconds.setValue(2.5)
        self.video_max_seconds = QDoubleSpinBox()
        self.video_max_seconds.setRange(0.1, 3600)
        self.video_max_seconds.setValue(4.0)
        video_range = QHBoxLayout()
        video_range.addWidget(QLabel("Minimum"))
        video_range.addWidget(self.video_min_seconds)
        video_range.addWidget(QLabel("Maximum"))
        video_range.addWidget(self.video_max_seconds)
        form.addRow("Video duration range (seconds)", video_range)

        self.max_consecutive_video = QSpinBox()
        self.max_consecutive_video.setRange(0, 10000)
        self.max_consecutive_video.setValue(3)
        self.max_consecutive_image = QSpinBox()
        self.max_consecutive_image.setRange(0, 10000)
        self.max_consecutive_image.setValue(0)
        self.repeat_limit = QSpinBox()
        self.repeat_limit.setRange(0, 10000)
        self.repeat_limit.setValue(3)
        self.random_seed = QSpinBox()
        self.random_seed.setRange(0, 2147483647)
        self.random_seed.setValue(1)
        sequence_row = QHBoxLayout()
        sequence_row.addWidget(QLabel("Video run"))
        sequence_row.addWidget(self.max_consecutive_video)
        sequence_row.addWidget(QLabel("Image run"))
        sequence_row.addWidget(self.max_consecutive_image)
        sequence_row.addWidget(QLabel("Repeat limit"))
        sequence_row.addWidget(self.repeat_limit)
        form.addRow("Sequence limits (0 = unlimited)", sequence_row)
        form.addRow("Random seed", self.random_seed)

        self.captions_enabled = QCheckBox("Create caption clips from transcript text")
        self.captions_enabled.setChecked(True)
        form.addRow("Captions", self.captions_enabled)
        layout.addLayout(form)

        actions = QHBoxLayout()
        preview = QPushButton("Preview Plan")
        preview.clicked.connect(self._preview_plan)
        self.preview_intro_button = QPushButton("Preview Intro")
        self.preview_intro_button.setEnabled(False)
        self.preview_intro_button.clicked.connect(self._preview_intro)
        self.preview_video_button = QPushButton("Preview Video")
        self.preview_video_button.setEnabled(False)
        self.preview_video_button.clicked.connect(self._preview_video)
        reroll = QPushButton("Reroll")
        reroll.clicked.connect(self._reroll_plan)
        self.apply_plan_button = QPushButton("Apply to Native Timeline")
        self.apply_plan_button.setEnabled(False)
        self.apply_plan_button.clicked.connect(self._apply_preview)
        for button in (preview, self.preview_intro_button, self.preview_video_button, reroll, self.apply_plan_button):
            actions.addWidget(button)
        layout.addLayout(actions)

        self.plan_status = QLabel(
            "Preview first. The native project and timeline remain unchanged until you apply the plan."
        )
        self.plan_status.setWordWrap(True)
        self.readiness_status = QLabel("Production readiness has not been checked.")
        self.readiness_status.setWordWrap(True)
        layout.addWidget(self.plan_status)
        layout.addWidget(self.readiness_status)
        layout.addStretch(1)
        return page

    def _motion_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        help_text = QLabel(
            "Select a scene in the Scenes tab, then add local-time keyframes for position, "
            "scale, rotation, opacity or audio volume. This is a selected-object panel, not a multitrack timeline."
        )
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        form = QFormLayout()
        self.motion_property = QComboBox()
        self.motion_property.addItems(list(KEYFRAME_PROPERTIES))
        self.motion_time = QDoubleSpinBox()
        self.motion_time.setRange(0, 86400)
        self.motion_time.setDecimals(3)
        self.motion_time.setSuffix(" s")
        self.motion_value = QDoubleSpinBox()
        self.motion_value.setRange(-1000000, 1000000)
        self.motion_value.setDecimals(4)
        self.motion_interpolation = QComboBox()
        self.motion_interpolation.addItems(list(INTERPOLATIONS))
        form.addRow("Property", self.motion_property)
        form.addRow("Local scene time", self.motion_time)
        form.addRow("Value", self.motion_value)
        form.addRow("Interpolation to next key", self.motion_interpolation)
        layout.addLayout(form)
        actions = QHBoxLayout()
        set_key = QPushButton("Set / Update Keyframe")
        set_key.clicked.connect(self._add_keyframe)
        delete_key = QPushButton("Delete Selected Keyframe")
        delete_key.clicked.connect(self._delete_keyframe)
        actions.addWidget(set_key)
        actions.addWidget(delete_key)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.keyframe_table = QTableWidget(0, 4)
        self.keyframe_table.setHorizontalHeaderLabels(["Local Time", "Property", "Value", "Interpolation"])
        self.keyframe_table.horizontalHeader().setStretchLastSection(True)
        self.keyframe_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.keyframe_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.keyframe_table, 1)
        self.keyframe_status = QLabel("No scene selected.")
        layout.addWidget(self.keyframe_status)
        return page
    def _style_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.font_family = QComboBox()
        self.font_family.setEditable(True)
        try:
            from hyperfame.modules.creative_assets.catalog import build_catalogue
            from hyperfame.modules.creative_assets.service import list_user_fonts
            font_catalogue = build_catalogue()
            families = [item["family"] for item in font_catalogue.get("fonts", [])]
            families.extend(item["family"] for item in list_user_fonts())
            self.font_family.addItems(list(dict.fromkeys(families)))
        except Exception:
            self.font_family.addItems(["Arial", "Aptos", "Calibri", "Georgia", "Montserrat"])
        self.font_size = QSpinBox()
        self.font_size.setRange(8, 240)
        self.font_size.setValue(48)
        self.caption_color = QLineEdit("#FFFFFF")
        self.caption_outline = QLineEdit("#000000")
        self.caption_position = QComboBox()
        self.caption_position.addItems(["bottom", "center", "top"])
        self.caption_weight = QComboBox()
        for label, weight in (
            ("Thin (100)", 100), ("Extra Light (200)", 200), ("Light (300)", 300),
            ("Regular (400)", 400), ("Medium (500)", 500), ("Semi Bold (600)", 600),
            ("Bold (700)", 700), ("Extra Bold (800)", 800), ("Black (900)", 900),
        ):
            self.caption_weight.addItem(label, weight)
        self.caption_italic = QCheckBox("Italic")
        self.caption_align = QComboBox()
        self.caption_align.addItems(["left", "center", "right"])
        self.caption_stroke_width = QDoubleSpinBox()
        self.caption_stroke_width.setRange(0, 20)
        self.caption_stroke_width.setDecimals(1)
        self.caption_stroke_width.setSingleStep(0.5)
        self.caption_stroke_width.setValue(2.0)
        self.caption_shadow = QCheckBox("Enable text shadow")
        self.caption_shadow.setChecked(True)
        self.caption_background = QLineEdit()
        self.caption_background.setPlaceholderText("Blank = transparent; otherwise #RRGGBB")
        self.caption_background_opacity = QDoubleSpinBox()
        self.caption_background_opacity.setRange(0, 1)
        self.caption_background_opacity.setSingleStep(0.05)
        self.caption_background_opacity.setValue(0.75)
        self.caption_background_padding_x = QDoubleSpinBox()
        self.caption_background_padding_x.setRange(0, 0.2)
        self.caption_background_padding_x.setDecimals(3)
        self.caption_background_padding_x.setSingleStep(0.005)
        self.caption_background_padding_x.setValue(0.025)
        self.caption_background_padding_y = QDoubleSpinBox()
        self.caption_background_padding_y.setRange(0, 0.2)
        self.caption_background_padding_y.setDecimals(3)
        self.caption_background_padding_y.setSingleStep(0.005)
        self.caption_background_padding_y.setValue(0.012)
        self.caption_background_radius = QDoubleSpinBox()
        self.caption_background_radius.setRange(0, 0.2)
        self.caption_background_radius.setDecimals(3)
        self.caption_background_radius.setSingleStep(0.005)
        self.caption_background_radius.setValue(0.015)
        self.caption_tracking = QDoubleSpinBox()
        self.caption_tracking.setRange(-0.05, 0.2)
        self.caption_tracking.setDecimals(3)
        self.caption_tracking.setSingleStep(0.005)
        self.caption_line_height = QDoubleSpinBox()
        self.caption_line_height.setRange(0.5, 3.0)
        self.caption_line_height.setDecimals(2)
        self.caption_line_height.setSingleStep(0.05)
        self.caption_line_height.setValue(1.2)
        self.caption_opacity = QDoubleSpinBox()
        self.caption_opacity.setRange(0, 1)
        self.caption_opacity.setSingleStep(0.05)
        self.caption_opacity.setValue(1.0)
        self.caption_max_width = QDoubleSpinBox()
        self.caption_max_width.setRange(0.2, 1.0)
        self.caption_max_width.setDecimals(2)
        self.caption_max_width.setSingleStep(0.02)
        self.caption_max_width.setValue(0.84)
        self.caption_animation = QComboBox()
        for label, value in (
            ("None — keep existing motion", "none"),
            ("Fade In", "fade-in"), ("Fade Out", "fade-out"),
            ("Fade In + Out", "fade-in-out"), ("Pop In", "pop-in"),
            ("Slide Up", "slide-up"),
        ):
            self.caption_animation.addItem(label, value)
        self.fit_mode = QComboBox()
        self.fit_mode.addItems(["cover", "contain", "stretch"])
        self.background_color = QLineEdit("#000000")
        self.transition = QComboBox()
        self.transition.addItem("Cut", "cut")
        self.transition.addItem("Cross-fade", "cross-fade")
        self.transition.addItem("Fade to black", "fade-black")
        self.transition.addItem("Push", "push")
        self.transition.addItem("Wipe", "wipe")
        self.opacity = QDoubleSpinBox()
        self.opacity.setRange(0, 1)
        self.opacity.setSingleStep(0.05)
        self.opacity.setValue(1.0)
        self.music_combo = QComboBox()
        self.music_combo.addItem("No background music", "")
        self.music_enabled = QCheckBox("Add selected background music")
        self.music_volume = QDoubleSpinBox()
        self.music_volume.setRange(0, 1)
        self.music_volume.setSingleStep(0.05)
        self.music_volume.setValue(0.15)
        self.music_supporting_volume = QDoubleSpinBox()
        self.music_supporting_volume.setRange(0, 1)
        self.music_supporting_volume.setSingleStep(0.05)
        self.music_supporting_volume.setValue(0.05)
        form.addRow("Font family", self.font_family)
        form.addRow("Font size (px)", self.font_size)
        form.addRow("Font weight", self.caption_weight)
        form.addRow("Italic", self.caption_italic)
        form.addRow("Text color (#RRGGBB)", self.caption_color)
        form.addRow("Outline color (#RRGGBB)", self.caption_outline)
        form.addRow("Outline width (px)", self.caption_stroke_width)
        form.addRow("Text alignment", self.caption_align)
        form.addRow("Caption position", self.caption_position)
        form.addRow("Text shadow", self.caption_shadow)
        form.addRow("Text background (#RRGGBB)", self.caption_background)
        form.addRow("Background opacity", self.caption_background_opacity)
        form.addRow("Background padding X", self.caption_background_padding_x)
        form.addRow("Background padding Y", self.caption_background_padding_y)
        form.addRow("Background radius", self.caption_background_radius)
        form.addRow("Letter spacing", self.caption_tracking)
        form.addRow("Line height", self.caption_line_height)
        form.addRow("Text opacity", self.caption_opacity)
        form.addRow("Maximum text width", self.caption_max_width)
        form.addRow("Text animation", self.caption_animation)
        form.addRow("Image/video fit", self.fit_mode)
        form.addRow("Canvas background (#RRGGBB)", self.background_color)
        form.addRow("Transition metadata", self.transition)
        form.addRow("Visual opacity", self.opacity)
        form.addRow("Music source", self.music_combo)
        form.addRow("Music", self.music_enabled)
        form.addRow("Music volume", self.music_volume)
        form.addRow("Music volume during supporting clips", self.music_supporting_volume)
        layout.addLayout(form)
        apply_button = QPushButton("Apply Style to C Builder Clips")
        apply_button.clicked.connect(self._apply_style)
        layout.addWidget(apply_button)
        note = QLabel(
            "Typography styles are saved on native text clips and shared with the browser preview and native FFmpeg renderer. "
            "Use the Typography & Creative Assets tab for bundled fonts, custom fonts, title presets, caption presets and SRT tools."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)
        return page

    def _scene_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        json_actions = QHBoxLayout()
        import_json = QPushButton("Import Timeline JSON")
        import_json.clicked.connect(self._import_timeline_json)
        new_json = QPushButton("Create New Timeline")
        new_json.clicked.connect(self._create_timeline_json)
        export_json = QPushButton("Export Timeline JSON")
        export_json.clicked.connect(self._export_timeline_json)
        validate = QPushButton("Validate Requirements")
        validate.clicked.connect(self._validate_timeline_requirements)
        for button in (import_json, new_json, export_json, validate):
            json_actions.addWidget(button)
        json_actions.addStretch(1)
        layout.addLayout(json_actions)

        self.timeline_json_status = QLabel(
            "Timeline JSON is the source of truth for scene order, timing and media references."
        )
        self.timeline_json_status.setWordWrap(True)
        layout.addWidget(self.timeline_json_status)
        self.timeline_status = QLabel("Create or import a timeline JSON to begin.")
        layout.addWidget(self.timeline_status)

        self.scene_cards = QListWidget()
        self.scene_cards.setViewMode(QListView.ViewMode.IconMode)
        self.scene_cards.setFlow(QListView.Flow.LeftToRight)
        self.scene_cards.setWrapping(True)
        self.scene_cards.setResizeMode(QListView.ResizeMode.Adjust)
        self.scene_cards.setMovement(QListView.Movement.Static)
        self.scene_cards.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.scene_cards.setSpacing(10)
        self.scene_cards.setGridSize(QSize(250, 108))
        self.scene_cards.currentRowChanged.connect(self._select_scene_card_row)
        layout.addWidget(self.scene_cards, 1)

        # Keep the native table as a hidden selection/model bridge for existing edit actions.
        self.timeline_table = QTableWidget(0, 5, page)
        self.timeline_table.setHorizontalHeaderLabels(["Scene", "Media", "Type", "Duration", "Label"])
        self.timeline_table.itemSelectionChanged.connect(self._load_clip_inspector)
        self.timeline_table.hide()

        self.clip_track = QComboBox(page)
        self.clip_track.hide()
        inspector = QFormLayout()
        self.clip_duration = QDoubleSpinBox()
        self.clip_duration.setRange(0.1, 86400)
        self.clip_duration.setDecimals(3)
        self.clip_source_in = QDoubleSpinBox()
        self.clip_source_in.setRange(0, 86400)
        self.clip_source_in.setDecimals(3)
        self.clip_speed = QDoubleSpinBox()
        self.clip_speed.setRange(0.1, 8.0)
        self.clip_speed.setDecimals(2)
        self.clip_speed.setValue(1.0)
        self.clip_volume = QDoubleSpinBox()
        self.clip_volume.setRange(0, 4.0)
        self.clip_volume.setDecimals(2)
        self.clip_volume.setValue(1.0)
        self.clip_opacity = QDoubleSpinBox()
        self.clip_opacity.setRange(0, 1.0)
        self.clip_opacity.setSingleStep(0.05)
        self.clip_opacity.setValue(1.0)
        inspector.addRow("Scene duration (seconds)", self.clip_duration)
        inspector.addRow("Source in (seconds)", self.clip_source_in)
        inspector.addRow("Playback speed", self.clip_speed)
        inspector.addRow("Audio gain", self.clip_volume)
        inspector.addRow("Opacity", self.clip_opacity)
        layout.addLayout(inspector)

        edit_actions = QHBoxLayout()
        apply_clip = QPushButton("Apply Scene Properties")
        apply_clip.clicked.connect(self._apply_clip_properties)
        edit_actions.addWidget(apply_clip)
        for label, callback in (
            ("Move Up", self._move_scene_up),
            ("Move Down", self._move_scene_down),
            ("Remove", self._remove_clip),
            ("Save", self._save_project),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            edit_actions.addWidget(button)
        edit_actions.addStretch(1)
        layout.addLayout(edit_actions)

        requirements_panel = QFrame()
        requirements_panel.setObjectName("PanelSubtle")
        requirements_layout = QVBoxLayout(requirements_panel)
        requirements_layout.setContentsMargins(10, 8, 10, 8)
        requirements_layout.setSpacing(6)
        requirements_layout.addWidget(QLabel("Automatic requirements"))
        requirement_row = QHBoxLayout()
        self.require_visual_media = QCheckBox("Require visual scenes")
        self.require_visual_media.setChecked(True)
        self.require_narration = QCheckBox("Require narration")
        self.minimum_duration = QDoubleSpinBox()
        self.minimum_duration.setRange(0, 86400)
        self.minimum_duration.setDecimals(2)
        self.minimum_duration.setSuffix(" s min (0 = off)")
        self.maximum_duration = QDoubleSpinBox()
        self.maximum_duration.setRange(0, 86400)
        self.maximum_duration.setDecimals(2)
        self.maximum_duration.setSuffix(" s max (0 = off)")
        self.duration_tolerance = QDoubleSpinBox()
        self.duration_tolerance.setRange(0, 60)
        self.duration_tolerance.setDecimals(2)
        self.duration_tolerance.setValue(0.5)
        self.duration_tolerance.setSuffix(" s tolerance")
        for widget in (
            self.require_visual_media, self.require_narration,
            self.minimum_duration, self.maximum_duration, self.duration_tolerance,
        ):
            requirement_row.addWidget(widget)
        requirements_layout.addLayout(requirement_row)

        requirements_layout.addWidget(QLabel("Manual approvals"))
        approval_row = QHBoxLayout()
        self.approval_checkboxes = {
            "story_flow": QCheckBox("Story flow"),
            "visual_relevance": QCheckBox("Visual relevance"),
            "narration_captions": QCheckBox("Narration & captions"),
            "final_review": QCheckBox("Final review"),
        }
        for checkbox in self.approval_checkboxes.values():
            approval_row.addWidget(checkbox)
        approval_row.addStretch(1)
        requirements_layout.addLayout(approval_row)
        self.requirements_status = QLabel("Automatic checks and manual approvals have not been completed.")
        self.requirements_status.setWordWrap(True)
        requirements_layout.addWidget(self.requirements_status)
        layout.addWidget(requirements_panel)

        for checkbox in (self.require_visual_media, self.require_narration, *self.approval_checkboxes.values()):
            checkbox.stateChanged.connect(self._persist_planner_controls)
        for control in (self.minimum_duration, self.maximum_duration, self.duration_tolerance):
            control.editingFinished.connect(self._persist_planner_controls)
        return page

    def _select_scene_card_row(self, row: int) -> None:
        if row < 0:
            return
        item = self.scene_cards.item(row)
        clip_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not clip_id:
            return
        for table_row in range(self.timeline_table.rowCount()):
            cell = self.timeline_table.item(table_row, 0)
            if cell and cell.data(Qt.ItemDataRole.UserRole) == clip_id:
                self.timeline_table.selectRow(table_row)
                return

    def _restore_planner_controls(self) -> None:
        if not self.project or not hasattr(self, "approval_checkboxes"):
            return
        try:
            state = planner_state(self.project)
        except (TypeError, ValueError):
            return
        requirements = state["requirements"]
        blockers = [
            QSignalBlocker(self.require_visual_media),
            QSignalBlocker(self.require_narration),
            QSignalBlocker(self.minimum_duration),
            QSignalBlocker(self.maximum_duration),
            QSignalBlocker(self.duration_tolerance),
        ]
        self.require_visual_media.setChecked(requirements["require_visual_media"])
        self.require_narration.setChecked(requirements["require_narration"])
        self.minimum_duration.setValue(requirements["minimum_duration_seconds"])
        self.maximum_duration.setValue(requirements["maximum_duration_seconds"])
        self.duration_tolerance.setValue(requirements["duration_tolerance_seconds"])
        for key, checkbox in self.approval_checkboxes.items():
            blockers.append(QSignalBlocker(checkbox))
            checkbox.setChecked(state["manual_approvals"].get(key, False))
        del blockers
        if state["approvals_stale"]:
            self.requirements_status.setText(
                "Project content changed. Previous manual approvals have been reset; review again."
            )

    def _persist_planner_controls(self, *_args) -> None:
        if not self.project or not self.project_root or not hasattr(self, "approval_checkboxes"):
            return
        try:
            requirements = {
                "require_visual_media": self.require_visual_media.isChecked(),
                "require_narration": self.require_narration.isChecked(),
                "minimum_duration_seconds": self.minimum_duration.value(),
                "maximum_duration_seconds": self.maximum_duration.value(),
                "duration_tolerance_seconds": self.duration_tolerance.value(),
            }
            approvals = {
                key: checkbox.isChecked()
                for key, checkbox in self.approval_checkboxes.items()
            }
            self.project = save_planner_state(self.project, requirements, approvals)
            self._save_active_project()
        except (OSError, TypeError, ValueError) as exc:
            self.requirements_status.setText(f"Unable to save planner requirements: {exc}")

    def _validate_timeline_requirements(self) -> None:
        if not self.project or not self.project_root:
            QMessageBox.information(self, "Timeline Planner", "Open a HyperFame project first.")
            return
        self._persist_planner_controls()
        result = validate_project_timeline(self.project)
        lines = []
        if result["errors"]:
            lines.extend("ERROR: " + item for item in result["errors"])
        if result["warnings"]:
            lines.extend("WARNING: " + item for item in result["warnings"])
        if result["manual_pending"]:
            lines.append("MANUAL REVIEW REQUIRED: " + ", ".join(result["manual_pending"]))
        if not lines:
            lines.append("All automatic requirements passed and all manual approvals are complete.")
        summary = (
            f"{result['scene_count']} visual scenes · {result['timeline_clip_count']} total clips · "
            f"{result['duration']:.2f}s"
        )
        self.requirements_status.setText(
            ("READY · " if result["ready"] else "NOT READY · ") + summary + "\n" + "\n".join(lines)
        )
        if result["ready"]:
            QMessageBox.information(self, "Timeline Requirements", summary + "\nAll checks passed.")
        else:
            QMessageBox.warning(self, "Timeline Requirements", summary + "\n" + "\n".join(lines))

    def _create_timeline_json(self) -> None:
        if not self.project or not self.project_root:
            QMessageBox.information(self, "Timeline Planner", "Open a HyperFame project first.")
            return
        try:
            current = TimelineDocument.from_dict(self.project.get("timeline", {}))
            if current.clips:
                answer = QMessageBox.question(
                    self, "Create New Timeline",
                    "This replaces the current timeline with a new empty JSON timeline. Media inventory and project settings are preserved. Continue?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
            payload = create_empty_timeline_payload(self.project)
            self.project = apply_timeline_payload(self.project, payload)
            self._save_active_project()
            self._restore_planner_controls()
            self._refresh_timeline()
            self.timeline_json_status.setText("New empty timeline created in the active project. Export JSON whenever you need a separate file.")
        except (OSError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Create Timeline", str(exc))

    def _import_timeline_json(self) -> None:
        if not self.project or not self.project_root:
            QMessageBox.information(self, "Timeline Planner", "Open a HyperFame project first.")
            return
        if self.scan_worker and self.scan_worker.isRunning():
            QMessageBox.information(
                self, "Timeline Planner",
                "Wait for the media inventory scan to finish before importing a timeline."
            )
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "Import HyperFame Timeline JSON", str(self.project_root),
            "HyperFame Timeline JSON (*.json)"
        )
        if not filename:
            return
        try:
            payload = load_timeline_json(filename, self.project)
            current = TimelineDocument.from_dict(self.project.get("timeline", {}))
            if current.clips:
                answer = QMessageBox.question(
                    self, "Replace Current Timeline",
                    "Importing replaces the active timeline and planner requirements. The media inventory and source files are not changed. Continue?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
            self.project = apply_timeline_payload(self.project, payload)
            self._save_active_project()
            self._restore_planner_controls()
            self._refresh_timeline()
            self.timeline_json_status.setText(
                f"Imported {len(TimelineDocument.from_dict(self.project['timeline']).clips)} timeline clips from {Path(filename).name}."
            )
            self.json_import_status.setText(f"Imported {Path(filename).name} successfully.")
            self._refresh_json_workspace_status()
        except (OSError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Import Timeline JSON", str(exc))

    def _export_timeline_json(self) -> None:
        if not self.project or not self.project_root:
            QMessageBox.information(self, "Timeline Planner", "Open a HyperFame project first.")
            return
        try:
            payload = build_timeline_payload(self.project)
            suggested = unique_storage_path(
                f"{safe_storage_name(self.project.get('title') or self.project_root.name)}-timeline.json"
            )
            filename, _ = QFileDialog.getSaveFileName(
                self, "Export HyperFame Timeline JSON", str(suggested),
                "HyperFame Timeline JSON (*.json)"
            )
            if not filename:
                return
            path = write_timeline_json(filename, payload)
            self.timeline_json_status.setText(
                f"Exported {len(payload['timeline']['clips'])} timeline clips to {path.name}."
            )
        except (OSError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Export Timeline JSON", str(exc))

    def _browse_project(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose C Builder project folder")
        if folder:
            self.project_path.setText(folder)

    def _browse_library(self, field: QLineEdit, title: str) -> None:
        folder = QFileDialog.getExistingDirectory(self, f"Choose {title} folder")
        if folder:
            field.setText(folder)

    def _browse_output_folder(self) -> None:
        configured = Path(self.output_folder.text().strip() or "exports").expanduser()
        if not configured.is_absolute() and self.project_root:
            configured = self.project_root / configured
        initial = str(configured if configured.is_dir() else configured.parent)
        folder = QFileDialog.getExistingDirectory(self, "Choose render output folder", initial)
        if folder:
            self.output_folder.setText(folder)

    def _open_project(self) -> None:
        raw = self.project_path.text().strip()
        if not raw:
            QMessageBox.information(self, "C Builder", "Choose a project folder first.")
            return
        root = Path(raw).expanduser().resolve()
        try:
            if (root / PROJECT_FILENAME).is_file():
                loaded_root, document = load_project(root)
                root = loaded_root
            else:
                document = create_project(root, root.name)
            self.project_root, self.project = root, document
            self.narration_sections = []
            self.manifest_path = None
            self.cues = []
            self.cue_table.setRowCount(0)
            self.section_table.setRowCount(0)
            self.narration_combo.setEnabled(True)
            self.manifest_status.setText("No ordered narration manifest loaded.")
            self.project_path.setText(str(root))
            self.project_status.setText(f"Open project: {document.get('title', root.name)}\n{root}")
            self._set_default_folders(root)
            self._restore_preferences()
            self.settings.set("c_builder.last_project", str(root))
            self._scan_media()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "C Builder", str(exc))

    def _set_default_folders(self, root: Path) -> None:
        def choose(*names: str) -> Path:
            for name in names:
                candidate = root / name
                if candidate.is_dir():
                    return candidate
            return root
        self.media_folder.setText(str(choose("Clips", "media")))
        support_candidates = (root / "Supporting clips", root / "Clips" / "Supporting clips")
        support = next((path for path in support_candidates if path.is_dir()), None)
        self.support_folder.setText(str(support) if support else "")
        self.narration_folder.setText(str(choose("Narration", "audio")))
        self.music_folder.setText(str(root / "Music") if (root / "Music").is_dir() else "")
        intro_candidates = (
            root / "intro" / root.name,
            root / "Intro" / root.name,
            root.parent.parent / "intro" / root.name,
            root.parent.parent / "Intro" / root.name,
            root / "intro",
            root / "Intro",
        )
        intro = next((path for path in intro_candidates if path.is_dir()), None)
        self.intro_folder.setText(str(intro) if intro else "")

    def _restore_preferences(self) -> None:
        state = self.project.get("metadata", {}).get("c_builder", {}) if self.project else {}
        self.preferences = CBuilderPreferences.from_dict(state.get("preferences", {}))
        p = self.preferences
        self.project_name.setText(str(self.project.get("title", self.project_root.name) if self.project else ""))
        self.output_folder.setText(str(storage_root()))
        self.video_percent.setValue(p.video_percent)
        self.image_percent.setValue(p.image_percent)
        self.opening_video_percent.setValue(p.opening_video_percent)
        self.ending_video_percent.setValue(p.ending_video_percent)
        self.scene_seconds.setValue(p.scene_seconds)
        intro_index = self.intro_mode.findData(p.intro_mode)
        if intro_index >= 0:
            self.intro_mode.setCurrentIndex(intro_index)
        self.intro_duration.setValue(p.intro_duration)
        self.intro_min_seconds.setValue(p.intro_min_seconds)
        self.intro_max_seconds.setValue(p.intro_max_seconds)
        self.intro_music_volume.setValue(p.intro_music_volume)
        self.image_min_seconds.setValue(p.image_min_seconds)
        self.image_max_seconds.setValue(p.image_max_seconds)
        self.video_min_seconds.setValue(p.video_min_seconds)
        self.video_max_seconds.setValue(p.video_max_seconds)
        self.max_consecutive_video.setValue(p.max_consecutive_video)
        self.max_consecutive_image.setValue(p.max_consecutive_image)
        self.repeat_limit.setValue(p.repeat_limit)
        self.random_seed.setValue(min(p.random_seed, 2147483647))
        self.captions_enabled.setChecked(p.captions_enabled)
        self.font_family.setCurrentText(p.caption_font)
        self.font_size.setValue(p.caption_size)
        self.caption_color.setText(p.caption_color)
        self.caption_outline.setText(p.caption_outline)
        self.caption_position.setCurrentText(p.caption_position)
        weight_index = self.caption_weight.findData(p.caption_weight)
        if weight_index >= 0:
            self.caption_weight.setCurrentIndex(weight_index)
        self.caption_italic.setChecked(p.caption_italic)
        self.caption_align.setCurrentText(p.caption_align)
        self.caption_stroke_width.setValue(p.caption_stroke_width)
        self.caption_shadow.setChecked(p.caption_shadow)
        self.caption_background.setText(p.caption_background)
        self.caption_background_opacity.setValue(p.caption_background_opacity)
        self.caption_background_padding_x.setValue(p.caption_background_padding_x)
        self.caption_background_padding_y.setValue(p.caption_background_padding_y)
        self.caption_background_radius.setValue(p.caption_background_radius)
        self.caption_tracking.setValue(p.caption_tracking)
        self.caption_line_height.setValue(p.caption_line_height)
        self.caption_opacity.setValue(p.caption_opacity)
        self.caption_max_width.setValue(p.caption_max_width)
        animation_index = self.caption_animation.findData(p.caption_animation)
        if animation_index >= 0:
            self.caption_animation.setCurrentIndex(animation_index)
        self.fit_mode.setCurrentText(p.fit_mode)
        self.background_color.setText(p.background_color)
        self.opacity.setValue(p.opacity)
        index = self.transition.findData(p.transition)
        if index >= 0:
            self.transition.setCurrentIndex(index)
        self.music_enabled.setChecked(p.music_enabled)
        self.music_volume.setValue(p.music_volume)
        self.music_supporting_volume.setValue(p.music_supporting_volume)
        self._clear_preview_state()

    def _import_concat_json(self) -> None:
        if not self.project_root or not self.project:
            QMessageBox.information(
                self, "Native Concat Import",
                "Open or create a HyperFame project first. The active project will receive the imported scene composition."
            )
            return
        answer = QMessageBox.question(
            self, "Replace Active Project Scenes",
            "Importing will replace this project's title, media inventory and scene composition. "
            "Referenced media files will not be copied. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "Import native Concat project", str(self.project_root),
            "Native Concat project (concat.json *.json)"
        )
        if not filename:
            return
        try:
            updated, assets = import_concat_document(filename, self.project_root, self.project)
            state = updated.setdefault("metadata", {}).setdefault("c_builder", {})
            for key in (
                "manifest_path", "narration_sections", "supporting_placements",
                "supporting_placements_configured", "narration_cues",
                "narration_cues_configured",
            ):
                state.pop(key, None)
            self.project = updated
            self.narration_sections = []
            self.manifest_path = None
            self.cues = []
            self.cue_table.setRowCount(0)
            self.section_table.setRowCount(0)
            self.narration_combo.setEnabled(True)
            self.manifest_status.setText("Native Concat scenes imported.")
            self._save_active_project()
            self._scan_finished(assets)
            self._refresh_timeline()
            self.project_status.setText(
                f"Imported active native Concat timeline with {len(assets)} media items. "
                "Referenced media files were not copied."
            )
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Native Concat Import", str(exc))

    def _export_concat_json(self) -> None:
        if not self.project_root or not self.project:
            QMessageBox.information(self, "Native Concat Export", "Open a HyperFame project first.")
            return
        bridge = self.project.get("metadata", {}).get("concat_bridge", {})
        suggested = unique_storage_path(
            f"{safe_storage_name(self.project.get('title') or self.project_root.name)}-concat-export.json"
        )
        filename, _ = QFileDialog.getSaveFileName(
            self, "Export native Concat project", str(suggested),
            "Native Concat project (concat.json *.json)"
        )
        if not filename:
            return
        try:
            path = export_concat_document(self.project, filename)
            self.project_status.setText(
                f"Exported native Concat JSON to {path.name}. Media files were not copied."
            )
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Native Concat Export", str(exc))

    def _scan_media(self) -> None:
        if self.scan_worker and self.scan_worker.isRunning():
            self._scan_pending = True
            return
        folders = [
            Path(value).expanduser() for value in (
                self.media_folder.text().strip(),
                self.support_folder.text().strip(),
                self.narration_folder.text().strip(),
                self.music_folder.text().strip(),
                self.intro_folder.text().strip(),
            ) if value
        ]
        folders = list(dict.fromkeys(folder.resolve() for folder in folders if folder.is_dir()))
        if not folders:
            QMessageBox.information(self, "Media Library", "Choose at least one existing media folder.")
            return
        self.scan_button.setEnabled(False)
        self.media_status.setText("Scanning media in the background…")
        generation = self._scan_generation
        self.scan_worker = _ScanWorker(folders, self)
        self.scan_worker.finished_assets.connect(
            lambda assets, token=generation: self._scan_finished(assets, token)
        )
        self.scan_worker.failed.connect(
            lambda message, token=generation: self._scan_failed(message, token)
        )
        self.scan_worker.finished.connect(
            lambda token=generation: self._on_scan_worker_finished(token)
        )
        self.scan_worker.start()

    def _on_scan_worker_finished(self, _generation: int) -> None:
        self.scan_button.setEnabled(True)
        if self._scan_pending:
            self._scan_pending = False
            self._scan_media()

    def _scan_finished(self, assets: list[MediaAsset], generation: int | None = None) -> None:
        if generation is not None and generation != self._scan_generation:
            return
        if self.project:
            existing_by_path = {}
            for row in self.project.get("assets", []):
                if not isinstance(row, dict) or not row.get("asset_id") or not row.get("path"):
                    continue
                try:
                    existing_by_path[str(Path(row["path"]).expanduser().resolve()).casefold()] = str(row["asset_id"])
                except OSError:
                    continue
            for asset in assets:
                try:
                    existing_id = existing_by_path.get(str(Path(asset.path).expanduser().resolve()).casefold())
                except OSError:
                    existing_id = None
                if existing_id:
                    asset.asset_id = existing_id
        self.assets = assets
        self._assets_by_id = {asset.asset_id: asset for asset in assets}
        saved_ids = set()
        saved_rules = {}
        saved_supporting = []
        saved_cues = []
        saved_supporting_configured = False
        saved_cues_configured = False
        if self.project:
            state = self.project.get("metadata", {}).get("c_builder", {})
            saved_ids = set(state.get("selected_asset_ids", []))
            saved_rules = state.get("keyword_rules", {})
            saved_supporting = state.get("supporting_placements", [])
            saved_cues = state.get("narration_cues", [])
            saved_supporting_configured = bool(state.get("supporting_placements_configured", False))
            saved_cues_configured = bool(state.get("narration_cues_configured", False))
            saved_manifest = state.get("manifest_path")
        else:
            saved_manifest = None
        intro_root = Path(self.intro_folder.text()).expanduser().resolve() if self.intro_folder.text().strip() else None
        support_root = Path(self.support_folder.text()).expanduser().resolve() if self.support_folder.text().strip() else None
        available_ids = {
            asset.asset_id for asset in assets
            if asset.media_type in {"video", "image"}
            and not (intro_root and self._path_is_within(Path(asset.path), intro_root))
            and not (support_root and self._path_is_within(Path(asset.path), support_root))
        }
        saved_ids.intersection_update(available_ids)
        use_saved_selection = bool(saved_ids)
        blocker = QSignalBlocker(self.media_table)
        self.media_table.setRowCount(len(assets))
        for row, asset in enumerate(assets):
            is_main_visual = (
                asset.media_type in {"video", "image"}
                and not (intro_root and self._path_is_within(Path(asset.path), intro_root))
                and not (support_root and self._path_is_within(Path(asset.path), support_root))
            )
            use_item = QTableWidgetItem()
            use_item.setFlags(use_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            use_item.setCheckState(
                Qt.CheckState.Checked
                if is_main_visual and (
                    not use_saved_selection or asset.asset_id in saved_ids
                )
                else Qt.CheckState.Unchecked
            )
            use_item.setData(Qt.ItemDataRole.UserRole, asset.asset_id)
            use_item.setToolTip(asset.path)
            self.media_table.setItem(row, 0, use_item)
            values = [
                asset.filename, asset.media_type,
                f"{asset.duration:.2f}s" if asset.duration is not None else "—",
                f"{asset.width} × {asset.height}" if asset.width and asset.height else "—",
                self._format_size(asset.size_bytes), keyword_for_asset(asset),
            ]
            for column, value in enumerate(values, 1):
                cell = QTableWidgetItem(value)
                cell.setToolTip(asset.path)
                self.media_table.setItem(row, column, cell)
        del blocker
        self._filter_media()
        first_visible = next(
            (row for row in range(self.media_table.rowCount()) if not self.media_table.isRowHidden(row)),
            None,
        )
        if first_visible is not None:
            self.media_table.setCurrentCell(first_visible, 1)
        else:
            self._preview_selected_media()
        self._populate_asset_combos()
        self._refresh_keyword_groups(saved_rules)
        self._refresh_supporting_table(saved_supporting)
        if saved_manifest and self.project_root:
            self.narration_sections = []
            self.manifest_path = None
            self.cues = []
            self.cue_table.setRowCount(0)
            self.section_table.setRowCount(0)
            self.narration_combo.setEnabled(True)
            raw_candidate = self.project_root / str(saved_manifest)
            candidate = raw_candidate.resolve()
            try:
                if raw_candidate.is_symlink():
                    raise ValueError("Saved project manifest cannot be a symbolic link.")
                candidate.relative_to(self.project_root.resolve())
                if candidate.is_file():
                    self._load_project_manifest(raw_candidate, persist=False, show_errors=False)
                    if saved_supporting_configured:
                        self._refresh_supporting_table(saved_supporting)
                    if saved_cues_configured:
                        self._restore_saved_cues(saved_cues)
                else:
                    self.narration_sections = []
                    self.manifest_path = None
                    self.narration_combo.setEnabled(True)
                    self.section_table.setRowCount(0)
                    self.manifest_status.setText("Saved narration manifest was not found. Load it again.")
            except (OSError, ValueError):
                self.narration_sections = []
                self.manifest_path = None
                self.narration_combo.setEnabled(True)
                self.section_table.setRowCount(0)
                self.manifest_status.setText("Saved narration manifest path is invalid. Load it again.")
        counts = {kind: sum(1 for asset in assets if asset.media_type == kind) for kind in ("video", "image", "audio")}
        self.media_status.setText(
            f"{len(assets)} files — {counts['video']} video, {counts['image']} image, {counts['audio']} audio."
        )
        if self.project:
            self.project_status.setText(
                f"Project: {self.project.get('title', self.project_root.name)} — {len(assets)} library assets found."
            )
            # Persist the complete scanned inventory so JSON timelines can resolve
            # stable asset IDs even before an asset has been placed on a scene.
            inventory = {
                str(row.get("asset_id")): row
                for row in self.project.get("assets", [])
                if isinstance(row, dict) and row.get("asset_id")
            }
            for asset in assets:
                inventory[asset.asset_id] = asset.to_dict()
            self.project["assets"] = list(inventory.values())
            try:
                self._save_active_project()
            except (OSError, ValueError) as exc:
                self.media_status.setText(f"Inventory scanned but could not be saved: {exc}")
        self._refresh_json_workspace_status()

    def _scan_failed(self, message: str, generation: int | None = None) -> None:
        if generation is not None and generation != self._scan_generation:
            return
        self.media_status.setText("Media scan failed.")
        self._refresh_json_workspace_status()
        QMessageBox.warning(self, "Media Library", message)

    def _filter_media(self, *_args) -> None:
        if not hasattr(self, "media_table"):
            return
        selected_type = self.media_filter.currentData() if hasattr(self, "media_filter") else "all"
        query = self.media_search.text().strip().casefold() if hasattr(self, "media_search") else ""
        narration_root = (
            Path(self.narration_folder.text()).expanduser().resolve()
            if hasattr(self, "narration_folder") and self.narration_folder.text().strip()
            else None
        )
        for row in range(self.media_table.rowCount()):
            item = self.media_table.item(row, 0)
            asset = self._assets_by_id.get(item.data(Qt.ItemDataRole.UserRole)) if item else None
            if asset is None:
                self.media_table.setRowHidden(row, True)
                continue
            path = Path(asset.path)
            if selected_type == "speech":
                matches_type = bool(
                    narration_root and self._path_is_within(path, narration_root)
                ) or any(part.casefold() in {"speech", "voiceover", "narration"} for part in path.parts)
            elif selected_type == "processed":
                matches_type = any(
                    part.casefold() in {"processed", "converted", "transcoded"}
                    for part in path.parts
                )
            else:
                matches_type = selected_type == "all" or asset.media_type == selected_type
            haystack = f"{asset.filename} {asset.path} {asset.media_type}".casefold()
            self.media_table.setRowHidden(row, not (matches_type and (not query or query in haystack)))

    def _preview_selected_media(self) -> None:
        row = self.media_table.currentRow()
        item = self.media_table.item(row, 0) if row >= 0 else None
        asset = self._assets_by_id.get(item.data(Qt.ItemDataRole.UserRole)) if item else None
        self._preview_generation += 1
        generation = self._preview_generation
        if asset is None:
            self._pending_preview = None
            self.media_preview_label.setPixmap(QPixmap())
            self.media_preview_label.setText("Select media to preview")
            self.media_preview_details.setText("Image, video and audio previews appear here.")
            return
        details = [
            asset.filename,
            f"Type: {asset.media_type}",
            f"Size: {self._format_size(asset.size_bytes)}",
            f"Duration: {asset.duration:.2f}s" if asset.duration is not None else "Duration: —",
            f"Resolution: {asset.width} × {asset.height}" if asset.width and asset.height else "Resolution: —",
            asset.path,
        ]
        self.media_preview_label.setPixmap(QPixmap())
        self.media_preview_label.setText("Preparing preview…")
        self.media_preview_details.setText("\n".join(details))
        self._pending_preview = (asset, generation)
        if self._preview_worker is None or not self._preview_worker.isRunning():
            self._start_media_preview(asset, generation)

    def _start_media_preview(self, asset: MediaAsset, generation: int) -> None:
        if not self.project_root:
            self.media_preview_label.setText("Open a project to cache previews.")
            self._pending_preview = None
            return
        self._pending_preview = None
        worker = _MediaPreviewWorker(asset, self.project_root / "thumbnails", generation, self)
        self._preview_worker = worker
        worker.completed_preview.connect(self._on_media_preview_ready)
        worker.finished.connect(lambda current=worker: self._on_media_preview_finished(current))
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_media_preview_ready(self, asset_id: str, preview_path: str, message: str, generation: int) -> None:
        if generation != self._preview_generation:
            return
        if preview_path:
            pixmap = QPixmap(preview_path)
            if not pixmap.isNull():
                self.media_preview_label.setText("")
                self.media_preview_label.setPixmap(
                    pixmap.scaled(
                        self.media_preview_label.size(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                return
        self.media_preview_label.setPixmap(QPixmap())
        self.media_preview_label.setText(message)

    def _on_media_preview_finished(self, worker: _MediaPreviewWorker) -> None:
        if self._preview_worker is worker:
            self._preview_worker = None
        pending = self._pending_preview
        if pending and pending[1] == self._preview_generation:
            self._start_media_preview(*pending)

    def _refresh_keyword_groups(self, saved_rules: dict | None = None) -> None:
        from collections import Counter

        intro_root = Path(self.intro_folder.text()).expanduser().resolve() if self.intro_folder.text().strip() else None
        support_root = Path(self.support_folder.text()).expanduser().resolve() if self.support_folder.text().strip() else None
        visual_assets = [
            asset for asset in self.assets
            if asset.media_type in {"video", "image"}
            and not (intro_root and self._path_is_within(Path(asset.path), intro_root))
            and not (support_root and self._path_is_within(Path(asset.path), support_root))
        ]
        counts = Counter((asset.media_type, keyword_for_asset(asset)) for asset in visual_assets)
        saved_rules = saved_rules or {}
        rows = sorted(counts.items(), key=lambda pair: (pair[0][0], pair[0][1].casefold()))
        self.keyword_table.setRowCount(len(rows))
        for row, ((kind, keyword), count) in enumerate(rows):
            key = f"{kind}:{keyword}"
            rule = saved_rules.get(key, {}) if isinstance(saved_rules, dict) else {}
            enabled = bool(rule.get("enabled", True))
            try:
                weight = max(0, min(100, int(rule.get("weight", 50))))
            except (TypeError, ValueError):
                weight = 50
            check = QTableWidgetItem()
            check.setFlags(check.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            check.setCheckState(Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked)
            check.setData(Qt.ItemDataRole.UserRole, key)
            self.keyword_table.setItem(row, 0, check)
            for column, value in ((1, keyword), (2, kind), (3, count), (4, weight)):
                item = QTableWidgetItem(str(value))
                if column != 4:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.keyword_table.setItem(row, column, item)

    def _selected_keyword_rules(self) -> dict:
        rules = {}
        for row in range(self.keyword_table.rowCount()):
            check = self.keyword_table.item(row, 0)
            weight_item = self.keyword_table.item(row, 4)
            if check is None:
                continue
            key = check.data(Qt.ItemDataRole.UserRole)
            if not key:
                continue
            try:
                weight = int(weight_item.text()) if weight_item else 50
            except ValueError:
                raise ValueError(f"Keyword group {key!r} has an invalid weight.")
            if not 0 <= weight <= 100:
                raise ValueError(f"Keyword group {key!r} weight must be between 0 and 100.")
            rules[str(key)] = {
                "enabled": check.checkState() == Qt.CheckState.Checked,
                "weight": weight,
            }
        return rules

    def _populate_asset_combos(self) -> None:
        selected = {
            "narration": self.narration_combo.currentData() or self.preferences.narration_asset_id,
            "intro": self.intro_combo.currentData() or self.preferences.intro_asset_id,
            "music": self.music_combo.currentData() or self.preferences.music_asset_id,
            "intro_narration": self.intro_narration_combo.currentData() or self.preferences.intro_narration_asset_id,
            "intro_music": self.intro_music_combo.currentData() or self.preferences.intro_music_asset_id,
        }
        intro_root = Path(self.intro_folder.text()).expanduser().resolve() if self.intro_folder.text().strip() else None
        narration_root = Path(self.narration_folder.text()).expanduser().resolve() if self.narration_folder.text().strip() else None
        music_root = Path(self.music_folder.text()).expanduser().resolve() if self.music_folder.text().strip() else None
        definitions = (
            (self.narration_combo, "No narration audio", "audio", narration_root, False),
            (self.intro_combo, "No intro", "video", intro_root, True),
            (self.music_combo, "No background music", "audio", music_root, False),
            (self.intro_narration_combo, "No intro narration", "audio", intro_root, True),
            (self.intro_music_combo, "No intro music", "audio", intro_root, True),
        )
        for combo, label, kind, folder, require_folder in definitions:
            combo.clear()
            combo.addItem(label, "")
            if require_folder and folder is None:
                continue
            for asset in self.assets:
                if asset.media_type != kind:
                    continue
                if folder and not self._path_is_within(Path(asset.path), folder):
                    continue
                if combo in (self.intro_combo, self.intro_narration_combo, self.intro_music_combo) and folder is None:
                    continue
                if combo in (self.narration_combo, self.music_combo) and intro_root and self._path_is_within(Path(asset.path), intro_root):
                    continue
                combo.addItem(asset.filename, asset.asset_id)
            key = (
                "narration" if combo is self.narration_combo else
                "intro" if combo is self.intro_combo else
                "music" if combo is self.music_combo else
                "intro_narration" if combo is self.intro_narration_combo else
                "intro_music"
            )
            index = combo.findData(selected[key])
            combo.setCurrentIndex(max(0, index))
            if index <= 0 and combo in (self.intro_narration_combo, self.intro_music_combo):
                preferred_stem = "intro narration" if combo is self.intro_narration_combo else "intro music"
                for candidate_index in range(1, combo.count()):
                    asset_id = combo.itemData(candidate_index)
                    asset = next((item for item in self.assets if item.asset_id == asset_id), None)
                    if asset and Path(asset.filename).stem.casefold() == preferred_stem:
                        combo.setCurrentIndex(candidate_index)
                        break

    def _refresh_supporting_table(self, saved_placements: list[dict] | None = None) -> None:
        root = Path(self.support_folder.text()).expanduser().resolve() if self.support_folder.text().strip() else None
        assets = [
            asset for asset in self.assets
            if root and asset.media_type in {"video", "image"}
            and self._path_is_within(Path(asset.path), root)
        ]
        saved = {
            str(row.get("asset_id")): row
            for row in (saved_placements or [])
            if isinstance(row, dict) and row.get("asset_id")
        }
        saved_order = {}
        for index, row in enumerate(saved_placements or []):
            if not isinstance(row, dict) or not row.get("asset_id"):
                continue
            try:
                saved_order[str(row["asset_id"])] = int(row.get("order", index))
            except (TypeError, ValueError):
                saved_order[str(row["asset_id"])] = index
        assets.sort(key=lambda asset: (saved_order.get(asset.asset_id, 1_000_000), asset.filename.casefold()))
        self.support_table.setRowCount(len(assets))
        for row, asset in enumerate(assets):
            state = saved.get(asset.asset_id, {})
            use = QTableWidgetItem()
            use.setFlags(use.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            use.setCheckState(
                Qt.CheckState.Checked if state.get("enabled", True) and asset.asset_id in saved
                else Qt.CheckState.Unchecked
            )
            use.setData(Qt.ItemDataRole.UserRole, asset.asset_id)
            self.support_table.setItem(row, 0, use)
            for column, value in ((1, asset.filename), (2, asset.media_type)):
                item = QTableWidgetItem(str(value))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.support_table.setItem(row, column, item)
            values = (
                state.get("anchor_seconds", 0.0),
                state.get("source_start", 0.0),
                state.get("source_end", asset.duration if asset.duration and asset.duration > 0 else self.scene_seconds.value()),
            )
            for column, value in enumerate(values, 3):
                self.support_table.setItem(row, column, QTableWidgetItem(f"{float(value):.3f}"))

    def _selected_supporting_placements(self, narration_duration: float) -> list[dict]:
        selected = []
        assets = {asset.asset_id: asset for asset in self.assets}
        for row in range(self.support_table.rowCount()):
            use = self.support_table.item(row, 0)
            if not use or use.checkState() != Qt.CheckState.Checked:
                continue
            asset_id = str(use.data(Qt.ItemDataRole.UserRole) or "")
            asset = assets.get(asset_id)
            if asset is None:
                raise ValueError("A selected supporting clip is no longer in the media inventory. Rescan libraries.")
            try:
                anchor = float(self.support_table.item(row, 3).text())
                source_start = float(self.support_table.item(row, 4).text())
                source_end = float(self.support_table.item(row, 5).text())
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError(f"Supporting clip {asset.filename} has invalid timing values.") from exc
            if anchor < 0 or anchor > narration_duration + 0.001:
                raise ValueError(f"Supporting clip {asset.filename}: anchor must be within narration duration.")
            if source_start < 0 or source_end <= source_start:
                raise ValueError(f"Supporting clip {asset.filename}: source out must be greater than source in.")
            if asset.media_type == "image" and source_start != 0:
                raise ValueError(f"Supporting image {asset.filename}: source in must be zero.")
            if asset.media_type == "video" and not asset.duration:
                asset.duration = probe_audio_duration(asset.path)
            if asset.media_type == "video" and (asset.duration is None or source_end > asset.duration + 0.001):
                raise ValueError(f"Supporting video {asset.filename}: source range exceeds its known duration.")
            saved_rows = self.project.get("metadata", {}).get("c_builder", {}).get("supporting_placements", []) if self.project else []
            saved = next((item for item in saved_rows if isinstance(item, dict) and item.get("asset_id") == asset_id), {})
            selected.append({
                "asset_id": asset_id,
                "anchor_seconds": anchor,
                "source_start": source_start,
                "source_end": source_end,
                "enabled": True,
                "order": int(saved.get("order", row)),
                "section_id": saved.get("section_id", ""),
            })
        return selected

    def _add_selected_media(self) -> None:
        if not self.project or not self.project_root:
            QMessageBox.information(self, "Scenes", "Open a HyperFame project first.")
            return
        row = self.media_table.currentRow()
        item = self.media_table.item(row, 0) if row >= 0 else None
        asset_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        asset = next((candidate for candidate in self.assets if candidate.asset_id == asset_id), None)
        if asset is None:
            QMessageBox.information(self, "Media Library", "Select a scanned media asset first.")
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            track = next((candidate for candidate in timeline.tracks if candidate.kind == asset.media_type), None)
            if track is None:
                track = add_track(timeline, f"{asset.media_type.title()} 1", kind=asset.media_type)
            duration = asset.duration if asset.duration and asset.duration > 0 else self.scene_seconds.value()
            clip = TimelineClip(
                asset_id=asset.asset_id, track_id=track.track_id,
                start=timeline.duration, duration=duration, kind=asset.media_type,
                label=asset.filename, properties={"c_builder_manual": True},
            )
            add_clip(timeline, clip)
            self.project["timeline"] = timeline.to_dict()
            project_assets = self.project.setdefault("assets", [])
            known = {entry.get("asset_id") for entry in project_assets if isinstance(entry, dict)}
            if asset.asset_id not in known:
                project_assets.append(asset.to_dict())
            self._save_active_project()
            self._refresh_timeline()
            self._select_scene_by_id(clip.clip_id)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Scenes", str(exc))

    @staticmethod
    def _path_is_within(path: Path, folder: Path) -> bool:
        try:
            path.resolve().relative_to(folder.resolve())
            return True
        except (OSError, ValueError):
            return False

    def _selected_visual_assets(self) -> list[MediaAsset]:
        selected_ids = set()
        for row in range(self.media_table.rowCount()):
            item = self.media_table.item(row, 0)
            if item and item.checkState() == Qt.CheckState.Checked:
                selected_ids.add(item.data(Qt.ItemDataRole.UserRole))
        intro_root = Path(self.intro_folder.text()).expanduser().resolve() if self.intro_folder.text().strip() else None
        support_root = Path(self.support_folder.text()).expanduser().resolve() if self.support_folder.text().strip() else None
        return [
            asset for asset in self.assets
            if asset.asset_id in selected_ids
            and asset.media_type in {"video", "image"}
            and not (intro_root and self._path_is_within(Path(asset.path), intro_root))
            and not (support_root and self._path_is_within(Path(asset.path), support_root))
        ]

    def _load_project_manifest_dialog(self) -> None:
        if not self.project_root:
            QMessageBox.information(self, "C Builder", "Open a project before loading its section manifest.")
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "Load ordered narration manifest", str(self.project_root),
            "C Builder project manifest (*.json)"
        )
        if filename:
            self._load_project_manifest(Path(filename), persist=True, show_errors=True)

    def _load_project_manifest(
        self,
        path: Path,
        *,
        persist: bool,
        show_errors: bool,
    ) -> None:
        if not self.project_root or not self.project:
            return
        try:
            result = load_project_manifest(
                path, self.project_root, self.assets,
                scene_seconds=self.scene_seconds.value(),
            )
            self.narration_sections = result["sections"]
            self.manifest_path = result["manifest_path"]
            self.cues = result["cues"]
            self.cue_table.setRowCount(0)
            self._refresh_cues()
            section_text = [
                str(section.get("text", "")).strip()
                for section in self.narration_sections if section.get("text")
            ]
            self.script_edit.setPlainText(
                "\n\n".join(section_text)
                if section_text else "\n\n".join(cue.text for cue in self.cues if cue.text)
            )
            self.section_table.setRowCount(len(self.narration_sections))
            for row, section in enumerate(self.narration_sections):
                values = (
                    section["section_id"], section["filename"],
                    f"{section['duration_seconds']:.3f}",
                    f"{section['offset_seconds']:.3f}",
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.section_table.setItem(row, column, item)
            self.narration_combo.setCurrentIndex(0)
            self.narration_combo.setEnabled(False)
            self._refresh_supporting_table(result["supporting_placements"])
            self.manifest_status.setText(
                f"Loaded {len(self.narration_sections)} ordered narration sections "
                f"({result['narration_duration']:.2f}s) and "
                f"{len(result['supporting_placements'])} supporting placements."
            )
            if persist:
                state = self.project.setdefault("metadata", {}).setdefault("c_builder", {})
                state["manifest_path"] = result["manifest_path"]
                state["narration_sections"] = self.narration_sections
                state["supporting_placements"] = result["supporting_placements"]
                state["supporting_placements_configured"] = False
                state["narration_cues"] = [
                    {"index": cue.index, "start": cue.start, "end": cue.end, "text": cue.text}
                    for cue in self.cues
                ]
                state["narration_cues_configured"] = False
                self._save_active_project()
        except (OSError, ValueError) as exc:
            self.manifest_status.setText(f"Manifest load failed: {exc}")
            if show_errors:
                QMessageBox.warning(self, "C Builder Manifest", str(exc))

    def _restore_saved_cues(self, rows: list[dict]) -> None:
        cues = []
        for index, row in enumerate(rows or [], 1):
            if not isinstance(row, dict):
                continue
            try:
                cue = TranscriptCue(
                    int(row.get("index", index)),
                    float(row.get("start", 0.0)),
                    float(row.get("end", 0.0)),
                    str(row.get("text", "")),
                )
            except (TypeError, ValueError):
                continue
            if cue.start < 0 or cue.end <= cue.start:
                continue
            cues.append(cue)
        self.cues = cues
        self._refresh_cues()
        cue_text = "\n\n".join(cue.text for cue in cues if cue.text)
        if not cue_text:
            cue_text = "\n\n".join(
                str(section.get("text", "")).strip()
                for section in self.narration_sections if section.get("text")
            )
        self.script_edit.setPlainText(cue_text)

    def _clear_project_manifest(self) -> None:
        self.narration_sections = []
        self.manifest_path = None
        self.cues = []
        self.cue_table.setRowCount(0)
        self.section_table.setRowCount(0)
        self.script_edit.clear()
        self.narration_combo.setEnabled(True)
        self.manifest_status.setText("Ordered narration sections cleared.")
        self._refresh_supporting_table([])
        if self.project and self.project_root:
            state = self.project.setdefault("metadata", {}).setdefault("c_builder", {})
            for key in (
                "manifest_path", "narration_sections", "supporting_placements",
                "supporting_placements_configured", "narration_cues",
                "narration_cues_configured",
            ):
                state.pop(key, None)
            self._save_active_project()

    def _import_transcript(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Import narration transcript", "", "Transcript (*.srt *.vtt *.webvtt *.json)"
        )
        if not filename:
            return
        try:
            self.cues = parse_transcript_file(filename)
            self.script_edit.setPlainText("\n\n".join(cue.text for cue in self.cues))
            self._refresh_cues()
            self.cue_status.setText(f"Imported {len(self.cues)} timestamped cues from {Path(filename).name}.")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Narration", str(exc))

    def _script_to_cues(self) -> None:
        try:
            self.cues = script_to_cues(self.script_edit.toPlainText())
            if not self.cues:
                raise ValueError("Enter narration text first.")
            self._refresh_cues()
            self.cue_status.setText(f"Created {len(self.cues)} approximate script cues (14 characters/second).")
        except ValueError as exc:
            QMessageBox.information(self, "Narration", str(exc))

    def _refresh_cues(self) -> None:
        self.cue_table.setRowCount(len(self.cues))
        for row, cue in enumerate(self.cues):
            for column, value in enumerate((cue.index, f"{cue.start:.3f}", f"{cue.end:.3f}", cue.text)):
                self.cue_table.setItem(row, column, QTableWidgetItem(str(value)))

    def _read_cues_from_table(self):
        from hyperfame.core.transcript import TranscriptCue

        cues = []
        for row in range(self.cue_table.rowCount()):
            try:
                start = float(self.cue_table.item(row, 1).text())
                end = float(self.cue_table.item(row, 2).text())
                text = self.cue_table.item(row, 3).text()
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError(f"Caption row {row + 1} has invalid start/end values.") from exc
            if start < 0 or end <= start:
                raise ValueError(f"Caption row {row + 1} must have a positive time range.")
            if cues and start < cues[-1].start:
                raise ValueError("Caption rows must be ordered by start time.")
            cues.append(TranscriptCue(row + 1, start, end, text))
        self.cues = cues
        return cues

    def _export_srt(self) -> None:
        try:
            cues = self._read_cues_from_table()
            suggested = unique_storage_path(
                f"{safe_storage_name(self.project.get('title') if self.project else 'HyperFame')}-captions.srt"
            )
            filename, _ = QFileDialog.getSaveFileName(
                self, "Export SRT captions", str(suggested), "SubRip subtitles (*.srt)"
            )
            if not filename:
                return
            path = export_srt(cues, filename)
            self.cue_status.setText(f"Exported {len(cues)} editable cues to {path.name}.")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Narration", str(exc))

    def _sync_mix(self, source: str, value: float) -> None:
        target = self.image_percent if source == "video" else self.video_percent
        blocker = QSignalBlocker(target)
        target.setValue(round(100.0 - value, 1))
        del blocker

    def _preferences(self) -> CBuilderPreferences:
        return CBuilderPreferences(
            video_percent=self.video_percent.value(),
            image_percent=self.image_percent.value(),
            opening_video_percent=self.opening_video_percent.value(),
            ending_video_percent=self.ending_video_percent.value(),
            scene_seconds=self.scene_seconds.value(),
            intro_mode=str(self.intro_mode.currentData() or "disabled"),
            intro_duration=self.intro_duration.value(),
            intro_min_seconds=self.intro_min_seconds.value(),
            intro_max_seconds=self.intro_max_seconds.value(),
            intro_asset_id=str(self.intro_combo.currentData() or ""),
            intro_narration_asset_id=str(self.intro_narration_combo.currentData() or ""),
            intro_music_asset_id=str(self.intro_music_combo.currentData() or ""),
            intro_music_volume=self.intro_music_volume.value(),
            narration_asset_id="" if self.narration_sections else str(self.narration_combo.currentData() or ""),
            music_asset_id=str(self.music_combo.currentData() or ""),
            music_enabled=self.music_enabled.isChecked(),
            music_volume=self.music_volume.value(),
            music_supporting_volume=self.music_supporting_volume.value(),
            image_min_seconds=self.image_min_seconds.value(),
            image_max_seconds=self.image_max_seconds.value(),
            video_min_seconds=self.video_min_seconds.value(),
            video_max_seconds=self.video_max_seconds.value(),
            max_consecutive_video=self.max_consecutive_video.value(),
            max_consecutive_image=self.max_consecutive_image.value(),
            repeat_limit=self.repeat_limit.value(),
            random_seed=self.random_seed.value(),
            output_folder=str(storage_root()),
            captions_enabled=self.captions_enabled.isChecked(),
            caption_font=self.font_family.currentText().strip() or "Arial",
            caption_size=self.font_size.value(),
            caption_color=self.caption_color.text().strip(),
            caption_outline=self.caption_outline.text().strip(),
            caption_position=self.caption_position.currentText(),
            caption_weight=int(self.caption_weight.currentData() or 700),
            caption_italic=self.caption_italic.isChecked(),
            caption_align=self.caption_align.currentText(),
            caption_stroke_width=self.caption_stroke_width.value(),
            caption_shadow=self.caption_shadow.isChecked(),
            caption_background=self.caption_background.text().strip(),
            caption_background_opacity=self.caption_background_opacity.value(),
            caption_background_padding_x=self.caption_background_padding_x.value(),
            caption_background_padding_y=self.caption_background_padding_y.value(),
            caption_background_radius=self.caption_background_radius.value(),
            caption_tracking=self.caption_tracking.value(),
            caption_line_height=self.caption_line_height.value(),
            caption_opacity=self.caption_opacity.value(),
            caption_max_width=self.caption_max_width.value(),
            caption_animation=str(self.caption_animation.currentData() or "none"),
            fit_mode=self.fit_mode.currentText(),
            background_color=self.background_color.text().strip(),
            transition=str(self.transition.currentData() or "cut"),
            opacity=self.opacity.value(),
        ).validate()

    def _collect_production_inputs(self) -> dict:
        if not self.project or not self.project_root:
            raise ValueError("Open a HyperFame project first.")
        selected = self._selected_visual_assets()
        if not selected:
            raise ValueError("Select at least one image or video in Media Library.")
        preferences = self._preferences()
        duration_ids = (
            preferences.narration_asset_id,
            preferences.intro_asset_id if preferences.intro_mode == "automatic" else "",
            preferences.intro_narration_asset_id if preferences.intro_mode == "automatic" else "",
            preferences.intro_music_asset_id if preferences.intro_mode == "automatic" else "",
            preferences.music_asset_id if preferences.music_enabled else "",
        )
        for asset_id in duration_ids:
            asset = next((item for item in self.assets if item.asset_id == asset_id), None)
            if asset is not None and not asset.duration:
                asset.duration = probe_audio_duration(asset.path)
        narration = next(
            (asset for asset in self.assets if asset.asset_id == preferences.narration_asset_id),
            None,
        )
        cues = self._read_cues_from_table() if self.cue_table.rowCount() else list(self.cues)
        if not cues and narration:
            duration = narration.duration or probe_audio_duration(narration.path)
            if duration:
                narration.duration = duration
                cues = duration_cues(duration, preferences.scene_seconds)
        if not cues:
            raise ValueError(
                "Import a transcript, create cues from a script, or select narration audio with FFprobe duration."
            )
        narration_duration = (
            max((
                float(section["offset_seconds"]) + float(section["duration_seconds"])
                for section in self.narration_sections
            ), default=0.0)
            if self.narration_sections
            else max(
                narration.duration if narration and narration.duration else 0.0,
                max((cue.end for cue in cues), default=0.0),
            )
        )
        supporting_placements = self._selected_supporting_placements(narration_duration)
        keyword_rules = self._selected_keyword_rules()
        readiness = validate_production_readiness(
            self.project_root,
            self.project,
            self.assets,
            cues,
            preferences,
            keyword_rules=keyword_rules,
            has_narration_sections=bool(self.narration_sections),
        )
        if not readiness["ready"]:
            raise ValueError("\n".join(readiness["errors"]))
        return {
            "selected": selected,
            "preferences": preferences,
            "cues": cues,
            "narration_duration": narration_duration,
            "supporting_placements": supporting_placements,
            "keyword_rules": keyword_rules,
            "readiness": readiness,
        }

    def _production_fingerprint(self, inputs: dict) -> str:
        payload = {
            "preferences": inputs["preferences"].to_dict(),
            "selected_asset_ids": [asset.asset_id for asset in inputs["selected"]],
            "assets": [
                (asset.asset_id, asset.path, asset.media_type, asset.duration)
                for asset in self.assets
            ],
            "cues": [
                {"index": cue.index, "start": cue.start, "end": cue.end, "text": cue.text}
                for cue in inputs["cues"]
            ],
            "keyword_rules": inputs["keyword_rules"],
            "supporting_placements": inputs["supporting_placements"],
            "narration_sections": self.narration_sections,
            "timeline": self.project.get("timeline", {}) if self.project else {},
            "project_name": self.project_name.text().strip(),
            "project_root": str(self.project_root or ""),
        }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _build_preview(self, *, reroll: bool = False) -> None:
        if reroll:
            self.random_seed.setValue((self.random_seed.value() + 1) % 2147483648)
        inputs = self._collect_production_inputs()
        signature = self._production_fingerprint(inputs)
        working_project = deepcopy(self.project)
        project_name = self.project_name.text().strip()
        working_project["title"] = project_name or working_project.get("title") or self.project_root.name
        state = working_project.setdefault("metadata", {}).setdefault("c_builder", {})
        state["selected_asset_ids"] = [asset.asset_id for asset in inputs["selected"]]
        state["keyword_rules"] = inputs["keyword_rules"]
        state["supporting_placements"] = inputs["supporting_placements"]
        state["supporting_placements_configured"] = True
        state["narration_cues"] = [
            {"index": cue.index, "start": cue.start, "end": cue.end, "text": cue.text}
            for cue in inputs["cues"]
        ]
        state["narration_cues_configured"] = True
        state["narration_sections"] = deepcopy(self.narration_sections)
        plan, timeline = build_timeline(
            self.project_root,
            working_project,
            self.assets,
            inputs["cues"],
            inputs["preferences"],
            keyword_rules=inputs["keyword_rules"],
            supporting_placements=inputs["supporting_placements"],
            narration_sections=self.narration_sections or None,
            persist=False,
        )
        readiness = validate_production_readiness(
            self.project_root,
            working_project,
            self.assets,
            inputs["cues"],
            inputs["preferences"],
            keyword_rules=inputs["keyword_rules"],
            plan=plan,
            has_narration_sections=bool(self.narration_sections),
        )
        if not readiness["ready"]:
            raise ValueError("\n".join(readiness["errors"]))
        state["plan_summary"]["readiness"] = readiness
        self.preview_plan = plan
        self.preview_timeline = timeline
        self.preview_project = working_project
        self.preview_signature = signature
        self.preview_base_timeline = json.dumps(
            self.project.get("timeline", {}), sort_keys=True, default=str
        )
        self.preview_intro_duration = float(
            state.get("plan_summary", {}).get("intro_duration", 0.0)
        )
        self.preview_preferences = inputs["preferences"]
        self.preview_intro_button.setEnabled(self.preview_intro_duration > 0)
        self.preview_video_button.setEnabled(timeline.duration > self.preview_intro_duration)
        self.apply_plan_button.setEnabled(True)
        warnings = readiness["warnings"]
        self.readiness_status.setText(
            "Ready to apply." + ((" Warnings: " + " ".join(warnings)) if warnings else " No preflight warnings.")
        )
        filled = sum(1 for item in plan if item.get("asset_id"))
        self.plan_status.setText(
            f"Preview ready: {filled}/{len(plan)} visual slots filled, "
            f"{len(inputs['supporting_placements'])} supporting inserts, "
            f"{len(timeline.clips)} native clips, {timeline.duration:.2f}s. "
            "No project files or source media have been changed."
        )

    def _preview_plan(self) -> None:
        try:
            self._build_preview()
            if self.preview_timeline:
                self._show_plan_preview("Preview Plan")
        except (OSError, ValueError, TypeError) as exc:
            self._clear_preview_state()
            self.readiness_status.setText(f"Not ready: {exc}")
            QMessageBox.warning(self, "C Builder Production Preview", str(exc))

    def _preview_intro(self) -> None:
        if not self.preview_timeline:
            QMessageBox.information(self, "C Builder", "Preview a plan first.")
            return
        if self.preview_intro_duration <= 0:
            QMessageBox.information(self, "C Builder", "The current plan has no intro.")
            return
        self._show_plan_preview("Preview Intro", 0.0, self.preview_intro_duration)

    def _preview_video(self) -> None:
        if not self.preview_timeline:
            QMessageBox.information(self, "C Builder", "Preview a plan first.")
            return
        self._show_plan_preview(
            "Preview Video", self.preview_intro_duration, self.preview_timeline.duration
        )

    def _reroll_plan(self) -> None:
        try:
            self._build_preview(reroll=True)
            if self.preview_timeline:
                self._show_plan_preview("Rerolled Plan")
        except (OSError, ValueError, TypeError) as exc:
            self._clear_preview_state()
            self.readiness_status.setText(f"Not ready: {exc}")
            QMessageBox.warning(self, "C Builder Reroll", str(exc))

    def _show_plan_preview(self, title: str, start: float = 0.0, end: float | None = None) -> None:
        if not self.preview_timeline or not self.preview_project:
            return
        end = self.preview_timeline.duration if end is None else end
        if browser_preview_module.WEBENGINE_AVAILABLE:
            server = PreviewServer()
            try:
                url = server.start(
                    self.project_root,
                    self.preview_project,
                    start_seconds=start,
                    end_seconds=end,
                    force_native=True,
                )
                dialog = QDialog(self)
                dialog.setWindowTitle(title)
                dialog.resize(1120, 720)
                layout = QVBoxLayout(dialog)
                status = QLabel(
                    "Read-only native browser preview · media stays in its original folders. "
                    "Advanced effects may differ from the final render."
                )
                status.setWordWrap(True)
                layout.addWidget(status)
                view = browser_preview_module.QWebEngineView(dialog)
                page = browser_preview_module._RestrictedPreviewPage(server, view)
                view.setPage(page)
                settings = view.settings()
                settings.setAttribute(
                    browser_preview_module.QWebEngineSettings.WebAttribute.JavascriptEnabled, True
                )
                settings.setAttribute(
                    browser_preview_module.QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False
                )
                settings.setAttribute(
                    browser_preview_module.QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False
                )
                settings.setAttribute(
                    browser_preview_module.QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False
                )
                layout.addWidget(view, 1)
                close = QPushButton("Close")
                close.clicked.connect(dialog.accept)
                layout.addWidget(close)
                view.load(QUrl(url))
                dialog.finished.connect(lambda _result: server.stop())
                dialog.exec()
            except Exception as exc:
                QMessageBox.warning(self, "C Builder Browser Preview", str(exc))
            finally:
                server.stop()
            return
        self._show_sequence_table_preview(title, start, end)

    def _show_sequence_table_preview(
        self, title: str, start: float = 0.0, end: float | None = None
    ) -> None:
        if not self.preview_timeline:
            return
        end = self.preview_timeline.duration if end is None else end
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(980, 560)
        layout = QVBoxLayout(dialog)
        note = QLabel(
            "Read-only sequence preview. It shows the native timeline plan, timing, roles and selected sources."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        table = QTableWidget(0, 6)
        table.setHorizontalHeaderLabels(["Start (s)", "Duration (s)", "Type", "Role", "Source", "Label"])
        table.horizontalHeader().setStretchLastSection(True)
        table.setSortingEnabled(False)
        asset_names = {asset.asset_id: asset.filename for asset in self.assets}
        for row in self.preview_project.get("assets", []) if self.preview_project else []:
            if isinstance(row, dict) and row.get("asset_id"):
                asset_names.setdefault(
                    str(row["asset_id"]),
                    str(row.get("filename") or row.get("path") or row["asset_id"]),
                )
        clips = sorted(self.preview_timeline.clips, key=lambda clip: (clip.start, clip.track_id))
        visible = [clip for clip in clips if clip.end > start and clip.start < end]
        table.setRowCount(len(visible))
        for row, clip in enumerate(visible):
            role = str(clip.properties.get("role", ""))
            values = (
                f"{max(clip.start, start) - start:.3f}",
                f"{min(clip.end, end) - max(clip.start, start):.3f}",
                clip.kind,
                role,
                asset_names.get(clip.asset_id, clip.asset_id),
                clip.label,
            )
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(str(value)))
        layout.addWidget(table, 1)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def _apply_preview(self) -> None:
        if not self.preview_project or not self.preview_signature or not self.preview_preferences:
            QMessageBox.information(self, "C Builder", "Preview a production plan before applying it.")
            return
        try:
            inputs = self._collect_production_inputs()
            if self._production_fingerprint(inputs) != self.preview_signature:
                raise ValueError("Planning settings, media or project changed after preview. Preview the plan again.")
            current_timeline = json.dumps(
                self.project.get("timeline", {}), sort_keys=True, default=str
            )
            if current_timeline != self.preview_base_timeline:
                raise ValueError("The native timeline changed after preview. Preview the plan again.")
            answer = QMessageBox.question(
                self,
                "Apply C Builder Plan",
                "Apply this preview to the HyperFame native timeline and save the project? "
                "Existing non-C-Builder clips will be preserved.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            previous_project = self.project
            self.project = self.preview_project
            self.project["title"] = self.project_name.text().strip() or self.project.get("title", "Untitled Project")
            self.project.setdefault("metadata", {}).setdefault("c_builder", {})["preferences"] = (
                self.preview_preferences.to_dict()
            )
            self.project["metadata"]["c_builder"]["output_folder"] = (
                str(storage_root())
            )
            try:
                self._save_active_project()
            except Exception:
                self.project = previous_project
                raise
            self.preferences = self.preview_preferences
            self.cues = inputs["cues"]
            self._refresh_cues()
            self._refresh_timeline()
            filled = sum(1 for item in (self.preview_plan or []) if item.get("asset_id"))
            total = len(self.preview_plan or [])
            self.plan_status.setText(
                f"Applied to native timeline: {filled}/{total} visual slots filled. "
                "The project has been saved; source media remains in its original folders."
            )
            self.readiness_status.setText("Applied successfully.")
            self.workspace_tabs.setCurrentWidget(self.json_workspace)
            self._clear_preview_state()
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Apply C Builder Plan", str(exc))

    def _clear_preview_state(self) -> None:
        self.preview_plan = None
        self.preview_timeline = None
        self.preview_project = None
        self.preview_signature = None
        self.preview_base_timeline = None
        self.preview_intro_duration = 0.0
        self.preview_preferences = None
        if hasattr(self, "preview_intro_button"):
            self.preview_intro_button.setEnabled(False)
        if hasattr(self, "preview_video_button"):
            self.preview_video_button.setEnabled(False)
        if hasattr(self, "apply_plan_button"):
            self.apply_plan_button.setEnabled(False)

    def _generate_timeline(self) -> None:
        """Compatibility entry point; generation now starts with a safe preview."""
        self._preview_plan()

    def _apply_style(self) -> None:
        if not self.project or not self.project_root:
            QMessageBox.information(self, "C Builder", "Open a project first.")
            return
        try:
            preferences = self._preferences()
            self._ensure_caption_font_installed(preferences.caption_font)
            if self.project_context is not None:
                self.project = self.project_context.document
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            style = {
                "font": preferences.caption_font,
                "fontFamily": preferences.caption_font,
                "size": preferences.caption_size,
                "fontSizePx": preferences.caption_size,
                "fontWeight": preferences.caption_weight,
                "italic": preferences.caption_italic,
                "color": preferences.caption_color,
                "outline": preferences.caption_outline,
                "outlineColor": preferences.caption_outline,
                "strokeColor": preferences.caption_outline,
                "strokeWidth": preferences.caption_stroke_width / 1080.0,
                "outlineWidth": preferences.caption_stroke_width,
                "position": preferences.caption_position,
                "align": preferences.caption_align,
                "shadow": preferences.caption_shadow,
                "background": preferences.caption_background,
                "backgroundOpacity": preferences.caption_background_opacity,
                "backgroundPaddingX": preferences.caption_background_padding_x,
                "backgroundPaddingY": preferences.caption_background_padding_y,
                "backgroundRadius": preferences.caption_background_radius,
                "tracking": preferences.caption_tracking,
                "lineHeight": preferences.caption_line_height,
                "opacity": preferences.caption_opacity,
                "maxWidth": preferences.caption_max_width,
            }
            for clip in timeline.clips:
                properties = clip.properties if isinstance(clip.properties, dict) else {}
                is_c_builder_clip = bool(
                    properties.get("c_builder_generated") or properties.get("c_builder_manual")
                )
                if not is_c_builder_clip:
                    continue
                if clip.kind == "text" or properties.get("role") in {"caption", "typography", "title"}:
                    properties["style"] = deepcopy(style)
                    native_text = properties.get("text")
                    if isinstance(native_text, dict):
                        native_text = deepcopy(native_text)
                        native_text.update({
                            key: value for key, value in style.items()
                            if key not in {"font", "size", "outline"}
                        })
                        properties["text"] = native_text
                    if preferences.caption_animation != "none":
                        self._apply_caption_animation(properties, float(clip.duration), preferences.caption_animation)
                    clip.properties = properties
                elif properties.get("role") == "visual":
                    clip.properties.update({
                        "fit_mode": preferences.fit_mode,
                        "background_color": preferences.background_color,
                        "opacity": preferences.opacity,
                        "transition": preferences.transition,
                    })
                    clip.opacity = preferences.opacity
            self.project["timeline"] = timeline.to_dict()
            self.project["title"] = self.project_name.text().strip() or self.project.get("title", "Untitled Project")
            state = self.project.setdefault("metadata", {}).setdefault("c_builder", {})
            state["preferences"] = preferences.to_dict()
            state["output_folder"] = str(storage_root())
            self._save_active_project()
            self.preferences = preferences
            self._refresh_timeline()
            self.plan_status.setText("C Builder style settings saved to project composition metadata.")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Typography & Scenes", str(exc))

    def _ensure_caption_font_installed(self, family: str) -> None:
        """Copy a selected bundled or user font into the active project once."""
        if self.project_context is None or not family:
            return
        creative = self.project.get("metadata", {}).get("creative_assets", {}) if self.project else {}
        installed = creative.get("fonts", {}) if isinstance(creative, dict) else {}
        if isinstance(installed, dict) and family in installed:
            return
        from hyperfame.modules.creative_assets.catalog import build_catalogue
        from hyperfame.modules.creative_assets.service import (
            add_font_to_project, add_user_font_to_project, list_user_fonts,
        )
        try:
            catalogue = build_catalogue()
        except Exception:
            # The project can still be styled with system fonts when the optional
            # upstream asset submodule is not initialized on this machine.
            return
        bundled = {item["family"] for item in catalogue.get("fonts", [])}
        if family in bundled:
            add_font_to_project(self.project_context, family)
            return
        user_font = next(
            (item for item in list_user_fonts() if item.get("family") == family), None
        )
        if user_font is not None:
            add_user_font_to_project(self.project_context, user_font["id"])

    @staticmethod
    def _apply_caption_animation(properties: dict, duration: float, animation: str) -> None:
        """Apply a small, editable entrance/exit animation using native keyframes."""
        affected = {
            "fade-in": {"opacity"},
            "fade-out": {"opacity"},
            "fade-in-out": {"opacity"},
            "pop-in": {"opacity", "scale_x", "scale_y"},
            "slide-up": {"opacity", "position_y"},
        }.get(animation, set())
        if not affected:
            return
        key_name = "keys" if isinstance(properties.get("keys"), list) else "keyframes"
        current = properties.get(key_name, [])
        existing = normalize_keyframes(current) if isinstance(current, list) else []
        merged = [row for row in existing if row["property"] not in affected]
        span = max(0.05, min(0.35, max(0.05, duration) * 0.25))
        end = max(span, duration)
        if animation == "fade-in":
            merged.extend([
                {"time": 0.0, "property": "opacity", "value": 0.0, "interpolation": "ease-out"},
                {"time": min(span, end), "property": "opacity", "value": 1.0, "interpolation": "linear"},
            ])
        elif animation == "fade-out":
            merged.extend([
                {"time": max(0.0, end - span), "property": "opacity", "value": 1.0, "interpolation": "linear"},
                {"time": end, "property": "opacity", "value": 0.0, "interpolation": "ease-in"},
            ])
        elif animation == "fade-in-out":
            merged.extend([
                {"time": 0.0, "property": "opacity", "value": 0.0, "interpolation": "ease-out"},
                {"time": min(span, end / 2), "property": "opacity", "value": 1.0, "interpolation": "linear"},
                {"time": max(min(span, end / 2), end - span), "property": "opacity", "value": 1.0, "interpolation": "linear"},
                {"time": end, "property": "opacity", "value": 0.0, "interpolation": "ease-in"},
            ])
        elif animation == "pop-in":
            merged.extend([
                {"time": 0.0, "property": "opacity", "value": 0.0, "interpolation": "ease-out"},
                {"time": min(span, end), "property": "opacity", "value": 1.0, "interpolation": "linear"},
                {"time": 0.0, "property": "scale_x", "value": 0.82, "interpolation": "ease-out"},
                {"time": min(span, end), "property": "scale_x", "value": 1.0, "interpolation": "linear"},
                {"time": 0.0, "property": "scale_y", "value": 0.82, "interpolation": "ease-out"},
                {"time": min(span, end), "property": "scale_y", "value": 1.0, "interpolation": "linear"},
            ])
        elif animation == "slide-up":
            merged.extend([
                {"time": 0.0, "property": "opacity", "value": 0.0, "interpolation": "ease-out"},
                {"time": min(span, end), "property": "opacity", "value": 1.0, "interpolation": "linear"},
                {"time": 0.0, "property": "position_y", "value": 0.08, "interpolation": "ease-out"},
                {"time": min(span, end), "property": "position_y", "value": 0.0, "interpolation": "linear"},
            ])
        normalized = normalize_keyframes(merged)
        properties[key_name] = normalized
        if key_name == "keys" and "keyframes" in properties:
            properties["keyframes"] = normalized
        elif key_name == "keyframes" and "keys" in properties:
            properties["keys"] = normalized

    def _refresh_timeline(self) -> None:
        if not self.project:
            self.keyframe_table.setRowCount(0)
            self.scene_cards.clear()
            return
        selected_id = self._selected_clip_id()
        timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
        asset_names = {
            item.get("asset_id"): item.get("filename") or item.get("path") or item.get("asset_id")
            for item in self.project.get("assets", []) if isinstance(item, dict)
        }
        ordered = sorted(timeline.clips, key=lambda item: (item.start, item.track_id, item.clip_id))
        self.timeline_table.setRowCount(len(ordered))
        selected_row = -1
        for row, clip in enumerate(ordered):
            values = [
                str(row + 1),
                str(asset_names.get(clip.asset_id, clip.asset_id)),
                clip.kind,
                f"{clip.duration:.2f}s",
                clip.label or str((clip.properties or {}).get("role", "")),
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, clip.clip_id)
                self.timeline_table.setItem(row, column, cell)
            if selected_id and clip.clip_id == selected_id:
                selected_row = row

        card_blocker = QSignalBlocker(self.scene_cards)
        self.scene_cards.clear()
        selected_card = -1
        visual_index = 0
        for clip in ordered:
            if clip.kind not in {"video", "image"}:
                continue
            visual_index += 1
            asset_name = str(asset_names.get(clip.asset_id, clip.asset_id))
            title = str((clip.properties or {}).get("scene_title") or clip.label or asset_name)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, clip.clip_id)
            item.setSizeHint(QSize(240, 98))
            self.scene_cards.addItem(item)
            card = QFrame(self.scene_cards)
            card.setObjectName("SceneCard")
            card.setStyleSheet(
                "QFrame#SceneCard { background: #ffffff; border: 1px solid #d7dce3; border-radius: 9px; }"
                "QLabel#SceneTitle { color: #202123; font-weight: 700; }"
                "QLabel#SceneMeta { color: #6b7280; font-size: 9pt; }"
            )
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(10, 8, 10, 8)
            card_layout.setSpacing(4)
            title_label = QLabel(f"{visual_index:02d} · {title}")
            title_label.setObjectName("SceneTitle")
            title_label.setWordWrap(True)
            media_label = QLabel(asset_name)
            media_label.setObjectName("SceneMeta")
            media_label.setWordWrap(True)
            timing_label = QLabel(
                f"{clip.start:.2f}s → {clip.end:.2f}s  ·  {clip.duration:.2f}s  ·  {clip.kind.title()}"
            )
            timing_label.setObjectName("SceneMeta")
            card_layout.addWidget(title_label)
            card_layout.addWidget(media_label)
            card_layout.addWidget(timing_label)
            self.scene_cards.setItemWidget(item, card)
            if selected_id and clip.clip_id == selected_id:
                selected_card = self.scene_cards.count() - 1

        self.clip_track.clear()
        for track in timeline.tracks:
            self.clip_track.addItem(track.name, track.track_id)
        self.timeline_status.setText(
            f"{visual_index} visual scenes · {len(timeline.clips)} total clips · {timeline.duration:.2f}s composition"
        )
        self.scene_cards.setCurrentRow(selected_card)
        del card_blocker
        if selected_row >= 0:
            self.timeline_table.selectRow(selected_row)
        else:
            self.timeline_table.clearSelection()
        self._load_clip_inspector()
        self._refresh_json_editor()
        self._refresh_json_workspace_status()

    def _load_clip_inspector(self) -> None:
        if not self.project:
            self._refresh_keyframes(None)
            return
        clip_id = self._selected_clip_id()
        if not clip_id:
            self._refresh_keyframes(None)
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            clip = next(item for item in timeline.clips if item.clip_id == clip_id)
        except (ValueError, StopIteration):
            self._refresh_keyframes(None)
            return
        index = self.clip_track.findData(clip.track_id)
        if index >= 0:
            self.clip_track.setCurrentIndex(index)
        self.clip_duration.setValue(max(0.1, clip.duration))
        self.clip_start.setValue(max(0.0, clip.start))
        self.split_time.setValue(clip.start + clip.duration / 2)
        self.clip_source_in.setValue(clip.source_in)
        self.clip_speed.setValue(clip.playback_rate)
        self.clip_volume.setValue(clip.volume)
        self.clip_opacity.setValue(clip.opacity)
        self._refresh_keyframes(clip)
    def _apply_clip_properties(self) -> None:
        track_id = self.clip_track.currentData()
        source_in = self.clip_source_in.value()
        speed = self.clip_speed.value()
        volume = self.clip_volume.value()
        opacity = self.clip_opacity.value()
        duration = self.clip_duration.value()
        start = self.clip_start.value()

        def apply(timeline, ident):
            clip = find_clip(timeline, ident)
            if track_id:
                clip.track_id = str(track_id)
            clip.start = start
            clip.duration = duration
            clip.source_in = source_in
            clip.playback_rate = speed
            clip.volume = volume
            clip.opacity = opacity

        self._edit_clip(apply)

    def _move_scene_up(self) -> None:
        self._move_scene(-1)

    def _move_scene_down(self) -> None:
        self._move_scene(1)

    def _move_scene(self, direction: int) -> None:
        if not self.project or not self.project_root:
            QMessageBox.information(self, "Scenes", "Open a HyperFame project first.")
            return
        clip_id = self._selected_clip_id()
        if not clip_id:
            QMessageBox.information(self, "Scenes", "Select a scene first.")
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            selected = next(clip for clip in timeline.clips if clip.clip_id == clip_id)
            starts = sorted({round(clip.start, 6) for clip in timeline.clips})
            current = round(selected.start, 6)
            index = starts.index(current)
            target_index = index + direction
            if target_index < 0 or target_index >= len(starts):
                return
            target = starts[target_index]
            selected_group = [clip for clip in timeline.clips if abs(clip.start - current) < 0.000001]
            target_group = [clip for clip in timeline.clips if abs(clip.start - target) < 0.000001]
            for clip in selected_group:
                clip.start = target
            for clip in target_group:
                clip.start = current
            timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
            timeline.validate()
            self.project["timeline"] = timeline.to_dict()
            self._save_active_project()
            self._refresh_timeline()
            self._select_scene_by_id(clip_id)
        except (StopIteration, ValueError) as exc:
            QMessageBox.warning(self, "Scenes", str(exc))
    def _refresh_keyframes(self, clip=None) -> None:
        if clip is None and self.project:
            clip_id = self._selected_clip_id()
            if clip_id:
                try:
                    timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
                    clip = next(item for item in timeline.clips if item.clip_id == clip_id)
                except (ValueError, StopIteration):
                    clip = None
        if clip is None:
            self.keyframe_table.setRowCount(0)
            self.keyframe_status.setText("Select a scene to edit its keyframes.")
            return
        try:
            frames = normalize_keyframes((clip.properties or {}).get("keyframes", []))
        except ValueError as exc:
            frames = []
            self.keyframe_status.setText(f"Invalid keyframe data: {exc}")
        self.motion_time.setMaximum(max(0.0, clip.duration))
        self.motion_time.setValue(min(self.motion_time.value(), max(0.0, clip.duration)))
        self.keyframe_table.setRowCount(len(frames))
        for row, frame in enumerate(frames):
            values = [f"{frame['time']:.3f}s", frame["property"], f"{frame['value']:.4f}", frame["interpolation"]]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, row)
                self.keyframe_table.setItem(row, column, item)
        self.keyframe_status.setText(f"{clip.label or clip.clip_id} · {len(frames)} keyframes")

    def _select_scene_by_id(self, clip_id: str) -> None:
        for row in range(self.timeline_table.rowCount()):
            item = self.timeline_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == clip_id:
                self.timeline_table.selectRow(row)
                for card_row in range(self.scene_cards.count()):
                    card = self.scene_cards.item(card_row)
                    if card and card.data(Qt.ItemDataRole.UserRole) == clip_id:
                        blocker = QSignalBlocker(self.scene_cards)
                        self.scene_cards.setCurrentRow(card_row)
                        del blocker
                        break
                if hasattr(self, "editor_table"):
                    for editor_row in range(self.editor_table.rowCount()):
                        editor_item = self.editor_table.item(editor_row, 0)
                        if editor_item and editor_item.data(Qt.ItemDataRole.UserRole) == clip_id:
                            editor_blocker = QSignalBlocker(self.editor_table)
                            self.editor_table.selectRow(editor_row)
                            self.editor_table.setCurrentCell(editor_row, 0)
                            del editor_blocker
                            break
                self._load_clip_inspector()
                return

    def _add_keyframe(self) -> None:
        clip_id = self._selected_clip_id()
        if not self.project or not self.project_root or not clip_id:
            QMessageBox.information(self, "Keyframes", "Select a scene in the Scenes tab first.")
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            clip = next(item for item in timeline.clips if item.clip_id == clip_id)
            properties = dict(clip.properties or {})
            frames = normalize_keyframes(properties.get("keyframes", []))
            property_name = self.motion_property.currentText()
            key_time = min(max(0.0, self.motion_time.value()), max(0.0, clip.duration))
            frame = {
                "time": round(key_time, 6),
                "property": property_name,
                "value": float(self.motion_value.value()),
                "interpolation": self.motion_interpolation.currentText(),
            }
            existing = next((
                index for index, item in enumerate(frames)
                if item["property"] == property_name and abs(item["time"] - key_time) < 0.0005
            ), None)
            if existing is None:
                frames.append(frame)
            else:
                frames[existing] = frame
            properties["keyframes"] = normalize_keyframes(frames)
            clip.properties = properties
            self.project["timeline"] = timeline.to_dict()
            self._save_active_project()
            self._refresh_timeline()
            self._select_scene_by_id(clip_id)
        except (StopIteration, ValueError) as exc:
            QMessageBox.warning(self, "Keyframes", str(exc))

    def _delete_keyframe(self) -> None:
        clip_id = self._selected_clip_id()
        row = self.keyframe_table.currentRow()
        if not self.project or not self.project_root or not clip_id or row < 0:
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            clip = next(item for item in timeline.clips if item.clip_id == clip_id)
            properties = dict(clip.properties or {})
            frames = normalize_keyframes(properties.get("keyframes", []))
            if row >= len(frames):
                return
            frames.pop(row)
            properties["keyframes"] = frames
            clip.properties = properties
            self.project["timeline"] = timeline.to_dict()
            self._save_active_project()
            self._refresh_timeline()
            self._select_scene_by_id(clip_id)
        except (StopIteration, ValueError) as exc:
            QMessageBox.warning(self, "Keyframes", str(exc))
    def _selected_clip_id(self) -> str | None:
        row = self.timeline_table.currentRow()
        item = self.timeline_table.item(row, 0) if row >= 0 else None
        value = item.data(Qt.ItemDataRole.UserRole) if item else None
        return str(value) if value else None

    def _edit_clip(self, operation) -> None:
        if not self.project or not self.project_root:
            return
        clip_id = self._selected_clip_id()
        if not clip_id:
            QMessageBox.information(self, "Scenes", "Select a scene first.")
            return
        try:
            timeline = TimelineDocument.from_dict(self.project.get("timeline", {}))
            operation(timeline, clip_id)
            timeline.duration = max((clip.end for clip in timeline.clips), default=0.0)
            timeline.validate()
            self.project["timeline"] = timeline.to_dict()
            self._save_active_project()
            self._refresh_timeline()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Scenes", str(exc))

    def _remove_clip(self) -> None:
        self._edit_clip(lambda timeline, ident: remove_clip(timeline, ident))

    def _save_project(self) -> None:
        if not self.project or not self.project_root:
            QMessageBox.information(self, "C Builder", "Open a project first.")
            return
        try:
            preferences = self._preferences()
            self.project["title"] = self.project_name.text().strip() or self.project.get("title", "Untitled Project")
            state = self.project.setdefault("metadata", {}).setdefault("c_builder", {})
            state["preferences"] = preferences.to_dict()
            state["output_folder"] = str(storage_root())
            self._save_active_project()
            self.plan_status.setText("Project name, planning settings and output folder saved.")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "C Builder", str(exc))

    @staticmethod
    def _format_size(value: int) -> str:
        if value < 1024:
            return f"{value} B"
        if value < 1024 * 1024:
            return f"{value / 1024:.1f} KB"
        return f"{value / (1024 * 1024):.1f} MB"
