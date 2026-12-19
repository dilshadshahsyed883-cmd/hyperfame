"""Embedded Clip Reviewer adapted from the supplied Folder/Segment Review app.

Uses the native B-roll backend and project output rather than a standalone window.
"""
from pathlib import Path
from collections import deque
import threading
import subprocess
import tempfile

from PySide6.QtCore import QSettings, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from hyperfame.ui.review_video_surface import ReviewVideoSurface
from hyperfame.core.media_tools import hidden_subprocess_options
from hyperfame.core.diagnostic_logs import event as diagnostic_event
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QLineEdit,
    QFileDialog, QSlider, QMessageBox, QTabWidget, QSpinBox,
)
from hyperfame.modules.b_roll_extractor.engine import (
    FolderQueue, SegmentCursor, SEGMENT_EXTENSIONS, keep_file, recycle_file,
    sanitize_keyword, extract_segment, find_ffmpeg,
)

VIDEO_FILTER = 'Video files (*.mp4 *.mkv *.mov *.webm *.avi *.m4v *.mpg *.mpeg *.ts *.mts *.m2ts *.flv)'


class _SegmentWorker(QThread):
    saved = Signal(str)
    failed = Signal(str)
    background_only = True  # Keep the shared job monitor from expanding the preview layout.

    def __init__(self, source, output, keyword, start, duration, ffmpeg, parent):
        super().__init__(parent)
        self.args = (source, output, keyword, start, duration, ffmpeg)
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            result = extract_segment(*self.args, cancel_event=self.cancel_event)
            self.saved.emit(str(result))
        except Exception as exc:
            self.failed.emit(str(exc))


class _PreviewProxyWorker(QThread):
    """Build a compatible temporary preview; exports always use the source video."""
    def __init__(self, ffmpeg, source, target, parent):
        super().__init__(parent)
        self.command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                        "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?",
                        "-vf", "scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-movflags", "+faststart", "-y", str(target)]
        self.target = target
        self.cancel_event = threading.Event()
        self.error = None

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        import time
        process = None
        try:
            process = subprocess.Popen(self.command, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE, **hidden_subprocess_options())
            deadline = time.monotonic() + 600
            while True:
                if self.cancel_event.is_set() or time.monotonic() > deadline:
                    raise RuntimeError("Preview preparation cancelled or timed out.")
                try:
                    _, error = process.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if process.returncode or not self.target.is_file() or not self.target.stat().st_size:
                raise RuntimeError((error or b"Preview conversion failed.").decode("utf-8", "replace")[-1000:])
        except Exception as exc:
            self.error = str(exc)
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.communicate()



class ClipReviewerWorkspace(QWidget):
    exportActiveChanged = Signal(bool)

    def __init__(self, project_context, parent=None):
        super().__init__(parent)
        self.project_context = project_context
        self.settings = QSettings('HyperFame', 'ClipReviewer')

        # Existing folder-review mode state.
        self.queue = None
        self.current = None
        self.busy = False
        self.operation = None
        self.signature = None

        # New segment-review mode state.
        self.segment_source = None
        self.segment_total_ms = 0
        self.segment_start_ms = 0
        self.segment_end_ms = 0
        self.segment_ready = False
        self.segment_window_playing = False
        self.segment_worker = None
        self.segment_export_queue = deque()
        self.segment_exports_saved = 0
        self.segment_exports_failed = 0
        self.segment_export_result = None
        self.segment_export_error_message = None
        self.cursor = None
        self.preview_proxy = None
        self.preview_temp = None
        self.proxy_attempted = False
        self.proxy_resume_ms = 0
        self.segment_frame_received = False
        self.frame_watchdog = QTimer(self)
        self.frame_watchdog.setSingleShot(True)
        self.frame_watchdog.setInterval(5000)
        self.frame_watchdog.timeout.connect(self._segment_no_frame)

        self.tabs = QTabWidget()
        self.folder_page = self._build_folder_page()
        self.segment_page = self._build_segment_page()
        self.tabs.addTab(self.folder_page, 'Folder Review')
        self.tabs.addTab(self.segment_page, 'Segment Review')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs)
        self.tabs.currentChanged.connect(self._tab_changed)
        project_context.projectChanged.connect(self._project_changed)
        project_context.projectUpdated.connect(self._project_changed)
        self._project_changed()

        for key, callback in [('K', lambda: self.decide('keep')), ('D', lambda: self.decide('delete')),
                              ('R', self.restart), ('Space', self.toggle_pause)]:
            shortcut = QShortcut(QKeySequence(key), self.folder_page)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(lambda cb=callback: self.shortcut(cb))

        self.poll = QTimer(self)
        self.poll.setInterval(1000)
        self.poll.timeout.connect(self.scan)
        self.poll.start()
        self.action_timer = QTimer(self)
        self.action_timer.setInterval(300)
        self.action_timer.timeout.connect(self.finish_decision)
        self.enable_actions(False)

    def _project_changed(self, *_args):
        root = self.project_context.root
        self.segment_output_edit.setText(str(Path(root).resolve()) if root else '')
        self._set_segment_controls(self.segment_ready)

    def _tab_changed(self, _index):
        self.player.pause()
        self.segment_player.pause()
        self.segment_window_playing = False
        self.frame_watchdog.stop()
        if self.tabs.currentWidget() == self.folder_page:
            self.scan()
        else:
            self._resume_waiting_preview()

    def showEvent(self, event):
        super().showEvent(event)
        self._resume_waiting_preview()

    def _resume_waiting_preview(self):
        if (not self.isVisible() or self.tabs.currentWidget() != self.segment_page
                or not self.segment_source or self.preview_proxy or self.segment_frame_received):
            return
        if self.segment_ready:
            self.start_segment(self.segment_start_ms)
        elif self.segment_player.source().isLocalFile():
            self.frame_watchdog.start()

    def hideEvent(self, event):
        self.player.pause()
        self.segment_player.pause()
        self.segment_window_playing = False
        self.frame_watchdog.stop()
        super().hideEvent(event)

    # ------------------------------------------------------------------
    # Existing folder-review mode (kept functionally unchanged).
    # ------------------------------------------------------------------
    def _build_folder_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        row = QHBoxLayout()
        self.folder_edit = QLineEdit(str(self.settings.value('folder', '')))
        self.folder_edit.setPlaceholderText('Select your clips folder')
        self.browse = QPushButton('Browse...')
        self.start = QPushButton('Start / Open folder')
        self.browse.clicked.connect(self.choose_folder)
        self.start.clicked.connect(lambda: self.open_folder(self.folder_edit.text()))
        self.folder_edit.returnPressed.connect(lambda: self.open_folder(self.folder_edit.text()))
        row.addWidget(self.folder_edit, 1)
        row.addWidget(self.browse)
        row.addWidget(self.start)
        layout.addLayout(row)
        self.title = QLabel('Choose a folder to begin')
        self.title.setStyleSheet('font-size:18px; font-weight:bold')
        layout.addWidget(self.title)
        self.video = ReviewVideoSurface()
        self.video.setMinimumHeight(180)
        layout.addWidget(self.video, 1)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.sliderMoved.connect(self._folder_seek)
        layout.addWidget(self.seek)
        controls = QHBoxLayout()
        self.keep = QPushButton('KEEP  [K]')
        self.delete = QPushButton('Recycle  [D]')
        self.replay = QPushButton('Replay  [R]')
        self.pause = QPushButton('Pause / Play  [Space]')
        self.keep.setObjectName('PrimaryButton')
        
        for button in (self.keep, self.delete, self.replay, self.pause):
            button.setMinimumHeight(46)
            controls.addWidget(button)
        self.keep.clicked.connect(lambda: self.decide('keep'))
        self.delete.clicked.connect(lambda: self.decide('delete'))
        self.replay.clicked.connect(self.restart)
        self.pause.clicked.connect(self.toggle_pause)
        layout.addLayout(controls)
        self.status = QLabel('Keep moves to Kept. Recycle sends to Recycle Bin. Only this folder is reviewed.')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.8)
        self.player.setAudioOutput(self.audio)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self.player.setVideoSink(self.video.sink)
        self.player.errorOccurred.connect(self.playback_error)
        self.player.durationChanged.connect(lambda value: self.seek.setRange(0, value))
        self.player.positionChanged.connect(self.position_changed)
        return page

    def _folder_seek(self, position):
        self.player.setPosition(position)

    def shortcut(self, callback):
        if self.isVisible() and self.tabs.currentWidget() == self.folder_page and not self.folder_edit.hasFocus():
            callback()

    def enable_actions(self, enabled):
        for button in (self.keep, self.delete, self.replay, self.pause):
            button.setEnabled(enabled)
        self.seek.setEnabled(enabled)

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Select input clips folder', self.folder_edit.text())
        if folder:
            self.open_folder(folder)

    def open_folder(self, folder):
        if self.busy:
            return
        path = Path(folder.strip()).expanduser()
        if not folder.strip() or not path.is_dir():
            QMessageBox.warning(self, 'Folder unavailable', 'Please select an existing folder.')
            return
        self.player.stop()
        self.player.setSource(QUrl())
        self.current = None
        self.queue = FolderQueue(path.resolve())
        self.folder_edit.setText(str(self.queue.folder))
        self.settings.setValue('folder', str(self.queue.folder))
        self.enable_actions(False)
        self.title.setText('Waiting for completed clips...')
        self.scan()

    def scan(self):
        if not self.queue or self.busy or not self.isVisible() or self.tabs.currentWidget() != self.folder_page:
            return
        try:
            files = self.queue.scan()
        except OSError as exc:
            self.status.setText(f'Cannot read folder: {exc}. Waiting for it to return.')
            return
        if self.current:
            if self.current not in files:
                self.player.stop()
                self.player.setSource(QUrl())
                self.current = None
                self.enable_actions(False)
            else:
                return
        if not files:
            self.title.setText('Waiting for new completed clips...')
            self.status.setText('Watching this folder every second. Incomplete files and subfolders are skipped.')
            return
        self.current = files[0]
        try:
            stat = self.current.stat()
        except OSError:
            self.current = None
            return
        self.signature = (stat.st_size, stat.st_mtime_ns)
        self.title.setText(self.current.name)
        self.status.setText(f'{len(files)} ready | Keep -> Kept folder | Recycle -> Recycle Bin')
        self.enable_actions(True)
        self.video.clear()
        self.player.setSource(QUrl.fromLocalFile(str(self.current)))
        self.player.play()

    def decide(self, action):
        if self.busy or not self.current:
            return
        self.busy = True
        self.operation = action
        self.attempts = 0
        self.enable_actions(False)
        self.start.setEnabled(False)
        self.browse.setEnabled(False)
        self.player.stop()
        self.player.setSource(QUrl())
        self.action_timer.start()

    def finish_decision(self):
        self.attempts += 1
        try:
            if self.current.is_symlink():
                raise ValueError("The selected clip is no longer a regular file.")
            stat = self.current.stat()
            if (stat.st_size, stat.st_mtime_ns) != self.signature:
                raise ValueError('This clip changed while you were reviewing it. Review the new version first.')
            if self.operation == 'keep':
                keep_file(self.current)
            else:
                recycle_file(self.current)
        except (PermissionError, OSError) as exc:
            if self.attempts < 12:
                self.status.setText('Waiting for the player or converter to release the file...')
                return
            self.decision_failed(str(exc))
            return
        except Exception as exc:
            self.decision_failed(str(exc))
            return
        self.action_timer.stop()
        self.current = None
        self.busy = False
        self.start.setEnabled(True)
        self.browse.setEnabled(True)
        self.scan()

    def decision_failed(self, message):
        self.action_timer.stop()
        self.busy = False
        self.current = None
        self.start.setEnabled(True)
        self.browse.setEnabled(True)
        QMessageBox.warning(self, 'Clip was not moved or deleted', message)
        self.scan()

    def restart(self):
        if self.current and not self.busy:
            self.player.setPosition(0)
            self.player.play()

    def toggle_pause(self):
        if self.current and not self.busy:
            if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.player.pause()
            else:
                self.player.play()

    def position_changed(self, position):
        if not self.seek.isSliderDown():
            self.seek.setValue(position)

    def playback_error(self, error, message):
        if self.current and not self.busy:
            self.status.setText(f'Playback error: {message}. Keep/Recycle still available.')

    # ------------------------------------------------------------------
    # New segment-review mode.
    # ------------------------------------------------------------------
    def _build_segment_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)

        input_row = QHBoxLayout()
        self.segment_input_edit = QLineEdit(str(self.settings.value('segment_input', '')))
        self.segment_input_edit.setPlaceholderText('Select one video from any location')
        self.segment_browse_video = QPushButton('Browse Video...')
        self.segment_load = QPushButton('Load / Play')
        self.segment_browse_video.clicked.connect(self.choose_segment_video)
        self.segment_load.clicked.connect(lambda: self.open_segment_video(self.segment_input_edit.text()))
        self.segment_input_edit.returnPressed.connect(lambda: self.open_segment_video(self.segment_input_edit.text()))
        input_row.addWidget(QLabel('Input video:'))
        input_row.addWidget(self.segment_input_edit, 1)
        input_row.addWidget(self.segment_browse_video)
        input_row.addWidget(self.segment_load)
        layout.addLayout(input_row)

        output_row = QHBoxLayout()
        self.segment_output_edit = QLineEdit()
        self.segment_output_edit.setReadOnly(True)
        self.segment_output_edit.setPlaceholderText('Open a project first')
        output_row.addWidget(QLabel('Project output:'))
        output_row.addWidget(self.segment_output_edit, 1)
        layout.addLayout(output_row)

        options_row = QHBoxLayout()
        self.keyword_edit = QLineEdit(str(self.settings.value('segment_keyword', 'Keyword')))
        self.keyword_edit.setPlaceholderText('Keyword')
        self.segment_duration = QSpinBox()
        self.segment_duration.setRange(2, 4)
        self.segment_duration.setValue(int(self.settings.value('segment_duration', 3)))
        self.segment_duration.setSuffix(' sec')
        self.segment_duration.valueChanged.connect(self.segment_duration_changed)
        options_row.addWidget(QLabel('Clip name:'))
        options_row.addWidget(self.keyword_edit, 1)
        options_row.addWidget(QLabel('Segment duration:'))
        options_row.addWidget(self.segment_duration)
        layout.addLayout(options_row)

        # Match the standalone reviewer: let Qt render video directly.
        # Do not make playback depend on converting GPU frames to QImage.
        self.segment_video = QVideoWidget()
        self.segment_video.setStyleSheet("background: black;")
        self.segment_video.setMinimumHeight(180)
        layout.addWidget(self.segment_video, 1)
        self.segment_seek = QSlider(Qt.Orientation.Horizontal)
        self.segment_seek.setRange(0, 0)
        self.segment_seek.sliderPressed.connect(self.segment_seek_pressed)
        self.segment_seek.sliderReleased.connect(self.segment_seek_released)
        layout.addWidget(self.segment_seek)

        self.segment_time_label = QLabel('00:00.000 – 00:03.000')
        self.segment_time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.segment_time_label)

        controls = QHBoxLayout()
        self.segment_keep = QPushButton('KEEP')
        self.segment_keep.setObjectName('PrimaryButton')
        self.segment_skip = QPushButton('SKIP')
        self.segment_skip_2 = QPushButton('SKIP 2×')
        self.segment_skip_3 = QPushButton('SKIP 3×')
        self.segment_skip_5 = QPushButton('SKIP 5×')
        self.segment_skip_10 = QPushButton('SKIP 10×')
        self.segment_replay = QPushButton('Replay Segment')
        self.segment_pause = QPushButton('Pause / Play')
        for button in (self.segment_keep, self.segment_skip, self.segment_skip_2,
                       self.segment_skip_3, self.segment_skip_5, self.segment_skip_10,
                       self.segment_replay, self.segment_pause):
            button.setMinimumHeight(44)
            controls.addWidget(button)
        self.segment_keep.clicked.connect(self.keep_segment)
        self.segment_skip.clicked.connect(lambda: self.skip_segment(1))
        self.segment_skip_2.clicked.connect(lambda: self.skip_segment(2))
        self.segment_skip_3.clicked.connect(lambda: self.skip_segment(3))
        self.segment_skip_5.clicked.connect(lambda: self.skip_segment(5))
        self.segment_skip_10.clicked.connect(lambda: self.skip_segment(10))
        self.segment_replay.clicked.connect(lambda: self.start_segment(self.segment_start_ms))
        self.segment_pause.clicked.connect(self.toggle_segment_pause)
        layout.addLayout(controls)

        # Permanent, single-line export feedback; no widgets appear on KEEP.
        self.segment_export_status = QLabel('Exports: 0 saved · 0 pending')
        self.segment_export_status.setFixedHeight(self.segment_export_status.fontMetrics().height() + 4)
        self.segment_export_status.setObjectName('Muted')
        layout.addWidget(self.segment_export_status)
        self.segment_status = QLabel('Select a video. The current segment pauses at its end.')
        self.segment_status.setWordWrap(True)
        layout.addWidget(self.segment_status)

        self.segment_player = QMediaPlayer(self)
        self.segment_audio = QAudioOutput(self)
        self.segment_audio.setVolume(0.8)
        self.segment_player.setAudioOutput(self.segment_audio)
        self.segment_player.setVideoOutput(self.segment_video)
        self.segment_video.videoSink().videoFrameChanged.connect(self._segment_frame)
        self.segment_player.positionChanged.connect(self.segment_position_changed)
        self.segment_player.durationChanged.connect(self.segment_duration_received)
        self.segment_player.mediaStatusChanged.connect(self.segment_media_status_changed)
        self.segment_player.errorOccurred.connect(self.segment_playback_error)
        self._set_segment_controls(False)
        return page

    def choose_segment_video(self):
        selected, _ = QFileDialog.getOpenFileName(
            self, 'Select one video', self.segment_input_edit.text(), VIDEO_FILTER
        )
        if selected:
            self.segment_input_edit.setText(selected)
            self.open_segment_video(selected)

    def _ffmpeg(self):
        return find_ffmpeg() or find_ffmpeg(self.settings.value('ffmpeg_path', ''))

    def _segment_frame(self, frame=None):
        # Native video frames can be valid even when CPU mapping/toImage fails.
        if frame is not None and not frame.isValid():
            return
        if not self.segment_source or self.preview_proxy:
            return
        first = not self.segment_frame_received
        self.segment_frame_received = True
        self.frame_watchdog.stop()
        if first and self.segment_ready:
            self._set_segment_controls(True)
            self.segment_position_changed(self.segment_player.position())

    def _segment_no_frame(self):
        if self.segment_frame_received or not self.segment_source or self.preview_proxy:
            return
        if not self.isVisible() or self.tabs.currentWidget() != self.segment_page:
            return
        self.segment_window_playing = False
        self.segment_player.pause()
        if self.proxy_attempted:
            self.segment_ready = False
            self.segment_status.setText('No video frames could be decoded. Try another video.')
            self._set_segment_controls(False)
            return
        ffmpeg = self._ffmpeg()
        if not ffmpeg:
            self.segment_ready = False
            self.segment_status.setText('Preview unavailable. Run HyperFame Setup to repair media tools.')
            self._set_segment_controls(False)
            return
        self.proxy_attempted = True
        self.proxy_resume_ms = self.segment_start_ms
        self.segment_ready = False
        self.preview_temp = tempfile.TemporaryDirectory(prefix="hyperfame-review-", ignore_cleanup_errors=True)
        target = Path(self.preview_temp.name) / "preview.mp4"
        self.segment_player.stop()
        self.segment_player.setSource(QUrl())
        worker = self.preview_proxy = _PreviewProxyWorker(ffmpeg, self.segment_source, target, self)
        worker.finished.connect(self._proxy_finished)
        self.segment_status.setText('Preparing a compatible video preview…')
        self._set_segment_controls(False)
        worker.start()

    def _proxy_finished(self):
        worker = self.preview_proxy
        self.preview_proxy = None
        if not worker:
            return
        worker.deleteLater()
        if worker.error:
            diagnostic_event("preprocess.b-roll-extractor", "Preview conversion failed: %s", worker.error, level=40)
            self.segment_status.setText('Could not prepare video preview. See Logs for details.')
            self._set_segment_controls(False)
            return
        self.segment_frame_received = False
        self._set_segment_controls(False)
        self.frame_watchdog.start()
        self.segment_player.setSource(QUrl.fromLocalFile(str(worker.target)))

    def _clear_preview(self):
        self.frame_watchdog.stop()
        self.segment_ready = False
        self.segment_window_playing = False
        self.segment_source = None
        self.segment_player.stop()
        self.segment_player.setSource(QUrl())
        if self.preview_temp:
            self.preview_temp.cleanup()
            self.preview_temp = None
        self.proxy_attempted = False
        self.proxy_resume_ms = 0
        self.segment_frame_received = False

    def open_segment_video(self, filename):
        if self._segment_export_running() or self.preview_proxy:
            return
        path = Path(str(filename).strip()).expanduser()
        if not str(filename).strip() or not path.is_file():
            QMessageBox.warning(self, 'Video unavailable', 'Please select an existing video file.')
            return
        if path.is_symlink() or path.suffix.lower() not in SEGMENT_EXTENSIONS:
            QMessageBox.warning(self, 'Unsupported video', 'Please select a supported video file.')
            return
        self._clear_preview()
        self.segment_source = path.resolve()
        self.cursor = None
        self.segment_total_ms = 0
        self.segment_start_ms = 0
        self.segment_end_ms = 0
        self.segment_ready = False
        self.segment_window_playing = False
        self.segment_input_edit.setText(str(self.segment_source))
        self.settings.setValue('segment_input', str(self.segment_source))
        self.settings.setValue('segment_keyword', self.keyword_edit.text())
        self.settings.setValue('segment_duration', self.segment_duration.value())
        self.segment_seek.setValue(0)
        self.segment_seek.setRange(0, 0)
        self.segment_time_label.setText('Loading video...')
        self.segment_status.setText(f'Loading: {self.segment_source.name}')
        self._set_segment_controls(False)
        self.frame_watchdog.start()
        self.segment_player.setSource(QUrl.fromLocalFile(str(self.segment_source)))

    def segment_media_status_changed(self, status):
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            duration = self.segment_player.duration()
            if duration > 0:
                self.segment_duration_received(duration)
                if not self.segment_ready:
                    self.segment_ready = True
                    self.start_segment(self.proxy_resume_ms)

    def segment_duration_received(self, duration):
        if duration <= 0:
            return
        if not self.proxy_attempted or self.segment_total_ms <= 0:
            self.segment_total_ms = duration
        self.segment_seek.setRange(0, self.segment_total_ms)
        if self.segment_source and not self.segment_ready:
            status = self.segment_player.mediaStatus()
            if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
                self.segment_ready = True
                self.start_segment(self.proxy_resume_ms)

    def _set_segment_controls(self, enabled):
        busy = self.preview_proxy is not None
        available = bool(enabled and self.segment_source and self.segment_total_ms > 0
                         and self.segment_start_ms < self.segment_total_ms and not busy)
        for button in (self.segment_keep, self.segment_skip, self.segment_skip_2,
                       self.segment_skip_3, self.segment_skip_5, self.segment_skip_10,
                       self.segment_replay, self.segment_pause):
            button.setEnabled(available)
        self.segment_keep.setEnabled(available and self.segment_frame_received and bool(self.project_context.root)
                                     and not (self.segment_worker and self.segment_worker.cancel_event.is_set()))
        self.segment_seek.setEnabled(bool(self.segment_source and self.segment_total_ms > 0 and not busy))
        for widget in (self.segment_input_edit, self.segment_browse_video, self.segment_load):
            widget.setEnabled(not busy and not self._segment_export_running())
        self.keyword_edit.setEnabled(not busy)
        self.segment_duration.setEnabled(not busy)

    def _segment_export_running(self):
        return self.segment_worker is not None

    def start_segment(self, start_ms, autoplay=True):
        if not self.segment_source or self.segment_total_ms <= 0 or self.preview_proxy:
            return
        if self.cursor is None or self.cursor.duration_ms != self.segment_total_ms or self.cursor.segment_ms != self.segment_duration.value() * 1000:
            self.cursor = SegmentCursor(self.segment_total_ms, self.segment_duration.value() * 1000)
        self.cursor.seek(int(start_ms))
        self.segment_start_ms, self.segment_end_ms = self.cursor.replay()
        self.segment_window_playing = bool(autoplay and self.isVisible() and self.tabs.currentWidget() == self.segment_page and not self.cursor.finished)
        self.segment_time_label.setText(
            f'{self._format_time(self.segment_start_ms)} – {self._format_time(self.segment_end_ms)}'
        )
        self.frame_watchdog.stop()
        self.segment_frame_received = False
        self.segment_player.setPosition(self.segment_start_ms)
        if self.segment_window_playing:
            if not self.segment_frame_received:
                self.frame_watchdog.start()
            self.segment_player.play()
            self.segment_status.setText('Previewing current segment. It will pause at the segment end.')
        else:
            self.segment_player.pause()
            self.segment_status.setText('Segment ready. Press Replay Segment or Play to preview it.')
        self._set_segment_controls(self.segment_start_ms < self.segment_total_ms)

    def segment_position_changed(self, position):
        if not self.segment_seek.isSliderDown():
            self.segment_seek.setValue(position)
        if self.segment_window_playing and position >= self.segment_end_ms:
            # Never pause an audio-only clock before the first decoded frame.
            # The watchdog can recover a genuinely unsupported source.
            if not self.segment_frame_received:
                self.segment_status.setText('Waiting for decoded video frames…')
                return
            self.segment_window_playing = False
            self.segment_player.pause()
            self.segment_status.setText('Segment preview complete. Choose KEEP or SKIP.')

    def segment_seek_pressed(self):
        self.frame_watchdog.stop()
        self.segment_player.pause()
        self.segment_window_playing = False

    def segment_seek_released(self):
        self.start_segment(self.segment_seek.value())

    def segment_duration_changed(self, value):
        self.settings.setValue('segment_duration', value)
        if self.segment_source and self.segment_total_ms > 0 and not self.preview_proxy:
            self.start_segment(self.segment_start_ms)

    def skip_segment(self, multiplier=1):
        if not self.segment_source or self.preview_proxy or self.segment_total_ms <= 0:
            return
        if self.cursor is None:
            return
        next_start = self.cursor.skip(multiplier)
        if next_start >= self.segment_total_ms:
            self.start_segment(self.segment_total_ms, autoplay=False)
            self.segment_status.setText('End of video reached. Move the seek bar to review another section.')
            return
        self.start_segment(next_start)

    def keep_segment(self):
        if not self.segment_source or self.preview_proxy or not self.segment_frame_received or not self.project_context.root:
            return
        if self.segment_worker and self.segment_worker.cancel_event.is_set():
            return
        output_dir = Path(self.project_context.root).resolve()
        if not output_dir.is_dir():
            self.segment_status.setText('Open an existing project first.')
            return
        ffmpeg = self._ffmpeg()
        if not ffmpeg:
            self.segment_status.setText('Media tools unavailable. Run HyperFame Setup to repair them.')
            return
        duration_ms = self.segment_end_ms - self.segment_start_ms
        if duration_ms <= 0:
            return
        keyword = sanitize_keyword(self.keyword_edit.text())
        self.keyword_edit.setText(keyword)
        self.settings.setValue('segment_keyword', keyword)
        self.settings.setValue('segment_duration', self.segment_duration.value())
        # Snapshot the source, range, destination and keyword before advancing.
        self.segment_export_queue.append((self.segment_source, output_dir, keyword,
                                          self.segment_start_ms, duration_ms, ffmpeg))
        next_start = self.segment_end_ms
        if not self.segment_worker:
            self.segment_exports_saved = self.segment_exports_failed = 0
            self.tabs.setTabEnabled(0, False)
            self.exportActiveChanged.emit(True)
            self._start_next_export()
        self._update_export_status()
        self.start_segment(next_start)
        if next_start >= self.segment_total_ms:
            self.segment_status.setText('End of video reached. Move the seek bar to review another section.')

    def _update_export_status(self, message=None):
        pending = len(self.segment_export_queue) + int(self.segment_worker is not None)
        summary = f'Exports: {self.segment_exports_saved} saved · {pending} pending'
        if self.segment_exports_failed:
            summary += f' · {self.segment_exports_failed} failed (see Logs)'
        if message:
            summary += f' · {message}'
        self.segment_export_status.setText(summary)

    def _start_next_export(self):
        if self.segment_worker or not self.segment_export_queue:
            return
        self.segment_export_result = self.segment_export_error_message = None
        worker = _SegmentWorker(*self.segment_export_queue.popleft(), self)
        self.segment_worker = worker
        worker.saved.connect(self._segment_saved)
        worker.failed.connect(self._segment_failed)
        worker.finished.connect(self._segment_finished)
        worker.start()

    def cancel_export(self):
        if self.segment_worker:
            self.segment_worker.cancel()
            self._update_export_status('Cancelling…')
            self._set_segment_controls(self.segment_ready)

    def _segment_saved(self, result):
        self.segment_export_result = result

    def _segment_failed(self, error):
        self.segment_export_error_message = error

    def _segment_finished(self):
        worker = self.segment_worker
        if not worker:
            return
        cancelled = worker.cancel_event.is_set()
        if self.segment_export_result:
            self.segment_exports_saved += 1
        elif not cancelled:
            self.segment_exports_failed += 1
            diagnostic_event('preprocess.b-roll-extractor', 'Segment export failed (%s, %s ms): %s',
                             worker.args[0], worker.args[3],
                             self.segment_export_error_message or 'Worker ended without a result', level=40)
        self.segment_worker = None
        worker.deleteLater()
        if cancelled:
            self.segment_export_queue.clear()
        if self.segment_export_queue:
            self._start_next_export()
        else:
            self.tabs.setTabEnabled(0, True)
            self.exportActiveChanged.emit(False)
        self._update_export_status('Cancelled remaining exports' if cancelled else None)
        # Do not seek, pause or replace the current preview when an export finishes.
        self._set_segment_controls(self.segment_ready)

    def toggle_segment_pause(self):
        if not self.segment_source or self.preview_proxy or self.segment_start_ms >= self.segment_total_ms:
            return
        if self.segment_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.segment_player.pause()
            self.segment_window_playing = False
            self.frame_watchdog.stop()
            self.segment_status.setText('Paused. Press Play to continue the current segment.')
        else:
            position = self.segment_player.position()
            if position >= self.segment_end_ms:
                self.segment_player.setPosition(self.segment_start_ms)
            self.segment_window_playing = True
            if not self.segment_frame_received:
                self.frame_watchdog.start()
            self.segment_player.play()
            self.segment_status.setText('Previewing current segment.')

    def segment_playback_error(self, error, message):
        if self.segment_source:
            self.segment_window_playing = False
            diagnostic_event('preprocess.b-roll-extractor', 'Playback error: %s', message, level=40)
            self.segment_status.setText('Video decoding failed; attempting compatible preview…')
            if not self.preview_proxy:
                self.segment_frame_received = False
                self.frame_watchdog.start()

    @staticmethod
    def _format_time(milliseconds):
        milliseconds = max(0, int(milliseconds))
        seconds, millis = divmod(milliseconds, 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f'{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}'
        return f'{minutes:02d}:{seconds:02d}.{millis:03d}'

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
            self.status.setText('Finishing your selection; close again in a moment.')
            return
        if self._segment_export_running():
            event.ignore()
            self.segment_status.setText('A segment is exporting. Close again after the export finishes.')
            return
        self.poll.stop()
        self.action_timer.stop()
        self.player.stop()
        self.player.setSource(QUrl())
        if self.preview_proxy:
            self.preview_proxy.cancel_event.set()
            if not self.preview_proxy.wait(3000):
                event.ignore()
                return
            self.preview_proxy = None
        self._clear_preview()
        event.accept()

