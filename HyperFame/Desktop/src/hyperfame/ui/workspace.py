"""Shared, local-only editing workspace used by C Builder and Timeline Editor."""

from __future__ import annotations

from PySide6.QtCore import QMimeData, QPoint, Qt, Signal
from PySide6.QtGui import QDrag, QMouseEvent
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QProgressBar, QPushButton, QScrollArea,
    QSlider, QSplitter, QVBoxLayout, QWidget
)

from hyperfame.ui.components import ActionButton, Panel, SectionHeading, muted


class ClipChip(QPushButton):
    def __init__(self, clip_id: str, title: str, duration: str, color: str) -> None:
        super().__init__(f"▰  {title}   {duration}")
        self.clip_id = clip_id
        self._drag_origin: QPoint | None = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setMinimumWidth(150)
        self.setMaximumWidth(245)
        self.setMinimumHeight(38)
        self.setToolTip("Drag this clip to another track")
        self.setStyleSheet(
            f"QPushButton {{ background: {color}; border: 1px solid #bfdbfe; "
            "border-radius: 6px; color: #1f2937; text-align: left; padding: 7px 9px; }"
            "QPushButton:hover { border-color: #2f6fda; }"
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (
            self._drag_origin is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (event.position().toPoint() - self._drag_origin).manhattanLength() > 8
        ):
            drag = QDrag(self)
            mime = QMimeData()
            mime.setText(self.clip_id)
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.MoveAction)
            self._drag_origin = None
            return
        super().mouseMoveEvent(event)


class TrackLane(QFrame):
    clip_dropped = Signal(str, str)

    def __init__(self, track_name: str) -> None:
        super().__init__()
        self.track_name = track_name
        self.setAcceptDrops(True)
        self.setMinimumHeight(49)
        self.setStyleSheet(
            "QFrame { background: #f8fafc; border: 1px dashed #d1d5db; border-radius: 7px; }"
        )
        self.lane_layout = QHBoxLayout(self)
        self.lane_layout.setContentsMargins(8, 5, 8, 5)
        self.lane_layout.setSpacing(8)
        self.lane_layout.addStretch(1)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasText():
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasText():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        clip_id = event.mimeData().text().strip()
        if clip_id:
            self.clip_dropped.emit(clip_id, self.track_name)
            event.acceptProposedAction()


class SharedWorkspace(QWidget):
    """A responsive media / preview / inspector / multi-track editing surface."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clip_records = {
            "clip-01": {"name": "Mountain aerial", "duration": "00:18", "track": "Video 1", "color": "#dbeafe"},
            "clip-02": {"name": "City night", "duration": "00:12", "track": "Video 1", "color": "#e0f2fe"},
            "clip-03": {"name": "Ocean drone", "duration": "00:24", "track": "Video 2", "color": "#dbeafe"},
            "clip-04": {"name": "Narration take", "duration": "01:42", "track": "Narration", "color": "#dcfce7"},
            "clip-05": {"name": "Ambient score", "duration": "02:00", "track": "Music", "color": "#f3e8ff"},
            "clip-06": {"name": "Opening title", "duration": "00:06", "track": "Titles", "color": "#fef3c7"},
        }
        self.track_names = ["Video 1", "Video 2", "Narration", "Music", "Titles"]
        self.selected_asset = "mountain_aerial_04.mp4"
        self.selected_clip = "clip-01"
        self.playing = False
        self.zoom = 100

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        upper = QSplitter(Qt.Orientation.Horizontal)
        upper.setChildrenCollapsible(False)
        upper.addWidget(self._media_panel())
        upper.addWidget(self._preview_panel())
        upper.addWidget(self._properties_panel())
        upper.setStretchFactor(0, 2)
        upper.setStretchFactor(1, 5)
        upper.setStretchFactor(2, 2)
        upper.setSizes([235, 620, 260])
        root.addWidget(upper, 5)

        root.addWidget(self._timeline_panel(), 4)

    def _media_panel(self) -> QWidget:
        panel = Panel()
        panel.setMinimumWidth(185)
        panel.layout_box.addWidget(SectionHeading("Media", "Project assets"))
        search = QLineEdit()
        search.setPlaceholderText("Search assets…")
        panel.layout_box.addWidget(search)
        filters = QComboBox()
        filters.addItems(["All media", "Video", "Images", "Audio"])
        panel.layout_box.addWidget(filters)
        self.asset_list = QListWidget()
        self.asset_list.setSpacing(3)
        assets = [
            ("◫  mountain_aerial_04.mp4", "Video"),
            ("▧  city_night_wide.jpg", "Image"),
            ("♫  narration_take_02.wav", "Audio"),
            ("◫  ocean_drone_12.mp4", "Video"),
            ("▧  archive_portrait_01.png", "Image"),
            ("♫  ambient_score.wav", "Audio"),
            ("◫  studio_broll_06.mp4", "Video"),
        ]
        for name, kind in assets:
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, kind)
            self.asset_list.addItem(item)
        self.asset_list.setCurrentRow(0)
        self.asset_list.currentItemChanged.connect(self._asset_changed)
        search.textChanged.connect(self._filter_assets)
        filters.currentTextChanged.connect(self._filter_assets)
        panel.layout_box.addWidget(self.asset_list, 1)
        panel.layout_box.addWidget(muted("7 assets · 3.8 GB"))
        add = ActionButton("+ Add to timeline", "primary")
        add.clicked.connect(self._add_asset_clip)
        panel.layout_box.addWidget(add)
        return panel

    def _preview_panel(self) -> QWidget:
        panel = Panel()
        panel.layout_box.addWidget(SectionHeading("Preview", "Program monitor · 16:9"))
        self.preview_canvas = QFrame()
        self.preview_canvas.setMinimumHeight(210)
        self.preview_canvas.setStyleSheet(
            "background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #18243b,stop:0.55 #29224b,stop:1 #101725); "
            "border: 1px solid #3d4264; border-radius: 10px;"
        )
        canvas_layout = QVBoxLayout(self.preview_canvas)
        canvas_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_heading = QLabel("THE LAST RENDER")
        self.preview_heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_heading.setStyleSheet(
            "font-size: 19pt; font-weight: 800; letter-spacing: 3px; color: #f4f0ff; background: transparent;"
        )
        self.preview_subtitle = QLabel("A CINEMATIC DOCUMENTARY")
        self.preview_subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_subtitle.setStyleSheet(
            "font-size: 8pt; letter-spacing: 2px; color: #b9aaf3; background: transparent;"
        )
        canvas_layout.addWidget(self.preview_heading)
        canvas_layout.addWidget(self.preview_subtitle)
        panel.layout_box.addWidget(self.preview_canvas, 1)

        controls = QHBoxLayout()
        self.timecode = QLabel("00:00:12:08")
        self.timecode.setStyleSheet("font-family: Consolas; font-weight: 700; color: #bfdbfe;")
        controls.addWidget(self.timecode)
        controls.addStretch(1)
        previous = ActionButton("◀|", "ghost")
        self.play_button = ActionButton("▶", "primary")
        next_frame = ActionButton("|▶", "ghost")
        fullscreen = ActionButton("⛶", "ghost")
        fullscreen.setToolTip("Open fullscreen preview")
        previous.clicked.connect(lambda: self._set_timecode(0))
        next_frame.clicked.connect(lambda: self._set_timecode(42))
        self.play_button.clicked.connect(self._toggle_play)
        fullscreen.clicked.connect(self._open_fullscreen_preview)
        controls.addWidget(previous)
        controls.addWidget(self.play_button)
        controls.addWidget(next_frame)
        controls.addWidget(fullscreen)
        panel.layout_box.addLayout(controls)
        self.scrubber = QSlider(Qt.Orientation.Horizontal)
        self.scrubber.setRange(0, 240)
        self.scrubber.setValue(48)
        self.scrubber.valueChanged.connect(self._set_timecode)
        panel.layout_box.addWidget(self.scrubber)
        ratio = QHBoxLayout()
        ratio.addWidget(muted("Aspect ratio"))
        ratio.addStretch(1)
        aspect = _small_combo(["16:9", "9:16", "1:1", "4:5"])
        aspect.currentTextChanged.connect(lambda value: self._status(f"Preview aspect ratio set to {value} · local display"))
        ratio.addWidget(aspect)
        panel.layout_box.addLayout(ratio)
        return panel

    def _open_fullscreen_preview(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("HyperFame · Fullscreen Preview")
        dialog.setStyleSheet("QDialog { background: #ffffff; }")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 24, 24, 24)
        canvas = QFrame()
        canvas.setStyleSheet(
            "background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #18243b,stop:0.55 #29224b,stop:1 #101725); "
            "border: 1px solid #3d4264; border-radius: 12px;"
        )
        canvas_layout = QVBoxLayout(canvas)
        canvas_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel(self.preview_heading.text())
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 34pt; font-weight: 800; letter-spacing: 4px; color: #f4f0ff; background: transparent;")
        subtitle = QLabel(self.preview_subtitle.text())
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setStyleSheet("font-size: 12pt; letter-spacing: 3px; color: #b9aaf3; background: transparent;")
        canvas_layout.addWidget(title)
        canvas_layout.addWidget(subtitle)
        layout.addWidget(canvas, 1)
        close = ActionButton("Exit fullscreen  ·  Esc", "ghost")
        close.clicked.connect(dialog.close)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.fullscreen_dialog = dialog
        dialog.showFullScreen()

    def _properties_panel(self) -> QWidget:
        panel = Panel()
        panel.setMinimumWidth(205)
        panel.layout_box.addWidget(SectionHeading("Properties", "Selected clip"))
        self.selected_label = QLabel("Mountain aerial")
        self.selected_label.setStyleSheet("font-weight: 700; color: #bfdbfe;")
        panel.layout_box.addWidget(self.selected_label)
        panel.layout_box.addWidget(muted("Transform"))
        for name, value, low, high, step in [
            ("Position X", 0, -5000, 5000, 1),
            ("Position Y", 0, -5000, 5000, 1),
            ("Scale", 100, 1, 500, 1),
            ("Rotation", 0, -360, 360, 1),
        ]:
            spin = QDoubleSpinBox()
            spin.setRange(low, high)
            spin.setSingleStep(step)
            spin.setValue(value)
            panel.layout_box.addWidget(_property_field(name, spin))
        panel.layout_box.addWidget(muted("Opacity"))
        opacity = QSlider(Qt.Orientation.Horizontal)
        opacity.setRange(0, 100)
        opacity.setValue(100)
        panel.layout_box.addWidget(opacity)
        panel.layout_box.addWidget(muted("Blend mode"))
        panel.layout_box.addWidget(_small_combo(["Normal", "Screen", "Multiply", "Overlay"]))
        panel.layout_box.addWidget(muted("Effect stack"))
        panel.layout_box.addWidget(_small_combo(["No effect", "Soft glow", "Film grain", "Blur"]))
        panel.layout_box.addStretch(1)
        return panel

    def _timeline_panel(self) -> QWidget:
        panel = Panel()
        header = QHBoxLayout()
        header.addWidget(SectionHeading("Timeline", "Drag clips between tracks · select a clip to inspect properties"))
        header.addStretch(1)
        add_track = ActionButton("+ Track", "ghost")
        add_track.clicked.connect(self._add_track)
        split = ActionButton("Split", "ghost")
        split.clicked.connect(lambda: self._status("Split is a local editing placeholder."))
        header.addWidget(split)
        header.addWidget(add_track)
        panel.layout_box.addLayout(header)

        toolbar = QHBoxLayout()
        toolbar.addWidget(muted("00:00:00:00"))
        toolbar.addStretch(1)
        toolbar.addWidget(muted("Zoom"))
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(25, 200)
        self.zoom_slider.setValue(100)
        self.zoom_slider.setFixedWidth(115)
        self.zoom_slider.valueChanged.connect(self._zoom_changed)
        self.zoom_label = QLabel("100%")
        self.zoom_label.setMinimumWidth(40)
        toolbar.addWidget(self.zoom_slider)
        toolbar.addWidget(self.zoom_label)
        panel.layout_box.addLayout(toolbar)

        self.timeline_scroll = QScrollArea()
        self.timeline_scroll.setWidgetResizable(True)
        self.timeline_scroll.setMinimumHeight(205)
        self.timeline_scroll.setStyleSheet("QScrollArea { border: 0; background: transparent; }")
        self.track_host = QWidget()
        self.track_layout = QVBoxLayout(self.track_host)
        self.track_layout.setContentsMargins(0, 0, 0, 0)
        self.track_layout.setSpacing(6)
        self.timeline_scroll.setWidget(self.track_host)
        panel.layout_box.addWidget(self.timeline_scroll, 1)
        self.track_lanes: dict[str, TrackLane] = {}
        self._rebuild_tracks()

        footer = QHBoxLayout()
        self.workspace_status = muted("Ready · sample project · no media or render processes are active")
        footer.addWidget(self.workspace_status, 1)
        footer.addWidget(muted("V1  ·  A1  ·  T1"))
        panel.layout_box.addLayout(footer)
        return panel

    def _rebuild_tracks(self) -> None:
        while self.track_layout.count():
            item = self.track_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.track_lanes = {}
        for track_name in self.track_names:
            row = QHBoxLayout()
            row.setSpacing(8)
            label = QLabel(track_name)
            label.setFixedWidth(88)
            label.setStyleSheet("font-size: 8pt; font-weight: 650; color: #6b7280;")
            lane = TrackLane(track_name)
            lane.clip_dropped.connect(self._move_clip_to_track)
            self.track_lanes[track_name] = lane
            for clip_id, record in self.clip_records.items():
                if record["track"] == track_name:
                    chip = ClipChip(clip_id, record["name"], record["duration"], record["color"])
                    chip.clicked.connect(lambda checked=False, cid=clip_id: self._select_clip(cid))
                    lane.lane_layout.insertWidget(max(0, lane.lane_layout.count() - 1), chip)
            row.addWidget(label)
            row.addWidget(lane, 1)
            self.track_layout.addLayout(row)

    def _asset_changed(self, current, _previous) -> None:
        if current is None:
            return
        self.selected_asset = current.text().split("  ", 1)[-1]
        self.workspace_status.setText(f"Selected asset: {self.selected_asset}")

    def _filter_assets(self, _value: str) -> None:
        search = self.findChild(QLineEdit).text().casefold()
        combo = self.findChild(QComboBox)
        filter_kind = combo.currentText() if combo else "All media"
        for index in range(self.asset_list.count()):
            item = self.asset_list.item(index)
            kind = item.data(Qt.ItemDataRole.UserRole)
            matches_search = search in item.text().casefold()
            matches_kind = filter_kind == "All media" or filter_kind.rstrip("s") == kind
            item.setHidden(not (matches_search and matches_kind))

    def _add_asset_clip(self) -> None:
        kind = "Audio" if self.selected_asset.endswith((".wav", ".mp3")) else "Image" if self.selected_asset.endswith((".jpg", ".png")) else "Video"
        track = "Music" if kind == "Audio" else "Video 1"
        clip_id = f"clip-{len(self.clip_records) + 1:02}"
        self.clip_records[clip_id] = {
            "name": self.selected_asset.rsplit(".", 1)[0][:18],
            "duration": "00:14",
            "track": track,
            "color": "#dbeafe" if kind == "Video" else "#dcfce7" if kind == "Audio" else "#fce7f3",
        }
        self._rebuild_tracks()
        self._status(f"Added {self.selected_asset} to {track} · local preview only")

    def _select_clip(self, clip_id: str) -> None:
        self.selected_clip = clip_id
        record = self.clip_records[clip_id]
        self.selected_label.setText(record["name"])
        self._status(f"Selected clip: {record['name']}")

    def _move_clip_to_track(self, clip_id: str, track_name: str) -> None:
        if clip_id not in self.clip_records or track_name not in self.track_names:
            return
        self.clip_records[clip_id]["track"] = track_name
        self._rebuild_tracks()
        self._select_clip(clip_id)
        self._status(f"Moved {self.clip_records[clip_id]['name']} to {track_name} · local only")

    def _add_track(self) -> None:
        video_tracks = [name for name in self.track_names if name.startswith("Video")]
        next_track = f"Video {len(video_tracks) + 1}"
        self.track_names.insert(max(0, len(video_tracks)), next_track)
        self._rebuild_tracks()
        self._status(f"Added {next_track} · local workspace only")

    def _toggle_play(self) -> None:
        self.playing = not self.playing
        self.play_button.setText("Ⅱ" if self.playing else "▶")
        self._status("Preview playback state toggled locally · no video engine attached")

    def _set_timecode(self, value: int) -> None:
        seconds = value // 10
        frames = value % 10
        self.timecode.setText(f"00:00:{seconds:02}:{frames:02}")

    def _zoom_changed(self, value: int) -> None:
        self.zoom = value
        self.zoom_label.setText(f"{value}%")

    def _status(self, message: str) -> None:
        self.workspace_status.setText(message)


def _small_combo(items: list[str]) -> QComboBox:
    combo = QComboBox()
    combo.addItems(items)
    return combo


def _property_field(name: str, widget: QWidget) -> QWidget:
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    label = QLabel(name)
    label.setObjectName("Muted")
    label.setMinimumWidth(76)
    layout.addWidget(label)
    layout.addWidget(widget, 1)
    return row
