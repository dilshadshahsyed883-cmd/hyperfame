"""Embedded Chromium preview panel for native and official HyperFrames previews."""

from __future__ import annotations

import copy
import json
import os
import shutil
import uuid
from pathlib import Path

from PySide6.QtCore import QProcess, QTimer, QUrl, Qt
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSlider,
    QVBoxLayout, QWidget
)

from hyperfame.core.media_library import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, MediaAsset, _probe
from hyperfame.core.timeline import TimelineDocument
from hyperfame.preview.server import PreviewServer

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
    WEBENGINE_AVAILABLE = True
except ImportError:  # The base application remains launchable without WebEngine.
    QWebEnginePage = object  # type: ignore[assignment,misc]
    QWebEngineSettings = None
    QWebEngineView = None
    WEBENGINE_AVAILABLE = False


if WEBENGINE_AVAILABLE:
    class _RestrictedPreviewPage(QWebEnginePage):
        """Allow only this session's preview server or one official loopback origin."""

        def __init__(self, server: PreviewServer, parent=None) -> None:
            super().__init__(parent)
            self.server = server
            self.allowed_origin: tuple[str, str, int] | None = None

        def set_allowed_url(self, value: str | None) -> None:
            if not value:
                self.allowed_origin = None
                return
            url = QUrl(value)
            self.allowed_origin = (url.scheme(), url.host(), url.port())

        def acceptNavigationRequest(self, url, _kind, _is_main_frame):
            if url.scheme() == "about":
                return True
            if (
                url.scheme() == "http"
                and url.host() == "127.0.0.1"
                and url.port() == self.server.port
                and url.path().startswith(self.server.token_prefix)
            ):
                return True
            return bool(
                self.allowed_origin
                and (url.scheme(), url.host(), url.port()) == self.allowed_origin
                and url.host() == "127.0.0.1"
            )


class BrowserPreviewPanel(QWidget):
    """Preview the active project using a local scene player or official HyperFrames Studio."""

    def __init__(self, project_context, hyperframes_workspace=None, parent=None) -> None:
        super().__init__(parent)
        self.project_context = project_context
        self.hyperframes_workspace = hyperframes_workspace
        self.server = PreviewServer()
        self._duration = 0.0
        self._current_time = 0.0
        self._resume_time = 0.0
        self._current_clip: dict | None = None
        self._view = None
        self._page = None
        self._active_mode = "unavailable"
        self._project_root: Path | None = None
        self._refresh_scheduled = False
        self._fallback_message = ""
        self._ready_status = ""
        self._open_chrome_when_ready = False
        self._chrome_opened_for_session = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("Browser Preview")
        title.setStyleSheet("font-size: 17px; font-weight: 700;")
        header.addWidget(title)
        header.addStretch(1)
        self.status = QLabel("No project selected")
        self.status.setObjectName("Muted")
        header.addWidget(self.status)
        self.open_chrome_button = QPushButton("Open in Chrome")
        self.open_chrome_button.setToolTip("Open this active HyperFrames Studio preview in Google Chrome")
        self.open_chrome_button.setEnabled(False)
        self.open_chrome_button.clicked.connect(self.open_in_chrome)
        header.addWidget(self.open_chrome_button)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_preview)
        header.addWidget(self.refresh_button)
        layout.addLayout(header)

        # One playhead-driven clip strip: the active visual clip is selected
        # automatically by the preview, so no separate clip browser is needed.
        clip_bar = QHBoxLayout()
        clip_bar.setSpacing(10)
        self.clip_title = QLabel("No clip at playhead")
        self.clip_title.setStyleSheet("font-weight: 700;")
        self.clip_media = QLabel("Move the playhead over a visual clip")
        self.clip_media.setObjectName("Muted")
        self.clip_media.setMinimumWidth(120)
        self.replace_media_button = QPushButton("Replace Media")
        self.replace_media_button.setEnabled(False)
        self.replace_media_button.clicked.connect(self.replace_current_clip_media)
        clip_bar.addWidget(self.clip_title)
        clip_bar.addWidget(self.clip_media, 1)
        clip_bar.addWidget(self.replace_media_button)
        layout.addLayout(clip_bar)

        if WEBENGINE_AVAILABLE:
            self._view = QWebEngineView(self)
            self._page = _RestrictedPreviewPage(self.server, self._view)
            self._view.setPage(self._page)
            settings = self._view.settings()
            settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
            # Playback is controlled by Qt's player buttons. runJavaScript is not
            # a Chromium user gesture, so autoplay policy otherwise rejects the
            # audio/video play() calls made by the native preview controller.
            playback_gesture = getattr(
                QWebEngineSettings.WebAttribute, "PlaybackRequiresUserGesture", None
            )
            if playback_gesture is not None:
                settings.setAttribute(playback_gesture, False)
            settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
            if hasattr(QWebEngineSettings.WebAttribute, "FullScreenSupportEnabled"):
                settings.setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)
            if hasattr(self._page, "fullScreenRequested"):
                self._page.fullScreenRequested.connect(self._handle_fullscreen_request)
            self._view.loadStarted.connect(lambda: self.status.setText("Loading preview…"))
            self._view.loadFinished.connect(self._on_load_finished)
            layout.addWidget(self._view, 1)
        else:
            unavailable = QLabel(
                "Qt WebEngine is not available in this Python environment. "
                "Install a PySide6 build that includes QtWebEngine to enable the embedded preview."
            )
            unavailable.setWordWrap(True)
            unavailable.setAlignment(Qt.AlignmentFlag.AlignCenter)
            unavailable.setMinimumHeight(360)
            layout.addWidget(unavailable, 1)

        controls = QHBoxLayout()
        self.play_button = QPushButton("Play")
        self.play_button.clicked.connect(self.toggle_playback)
        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.sliderMoved.connect(self.seek)
        self.time_label = QLabel("00:00 / 00:00")
        self.time_label.setMinimumWidth(150)
        self.fullscreen_button = QPushButton("Fullscreen")
        self.fullscreen_button.clicked.connect(self.toggle_fullscreen)
        controls.addWidget(self.play_button)
        controls.addWidget(self.seek_slider, 1)
        controls.addWidget(self.time_label)
        controls.addWidget(self.fullscreen_button)
        layout.addLayout(controls)

        self._poller = QTimer(self)
        self._poller.setInterval(300)
        self._poller.timeout.connect(self._poll_playback)
        self._poller.start()
        self._set_native_controls_enabled(False)
        self.project_context.projectChanged.connect(self._schedule_preview_refresh)
        self.project_context.projectUpdated.connect(self._schedule_preview_refresh)
        if self.hyperframes_workspace is not None:
            self.hyperframes_workspace.previewReady.connect(self._on_hyperframes_preview_ready)
            self.hyperframes_workspace.previewError.connect(self._on_hyperframes_preview_error)
            self.hyperframes_workspace.previewAvailabilityChanged.connect(self._schedule_preview_refresh)
        self._update_open_chrome_enabled()
        if self.project_context.is_open:
            self._on_project_changed(self.project_context.root, self.project_context.document)

    def _update_open_chrome_enabled(self) -> None:
        available = bool(
            self.project_context.is_open
            and self.hyperframes_workspace is not None
            and self.hyperframes_workspace.can_preview()
        )
        self.open_chrome_button.setEnabled(available)
        if not available:
            self._open_chrome_when_ready = False
            self._chrome_opened_for_session = False

    @staticmethod
    def _find_chrome_executable() -> str | None:
        candidates: list[Path] = []
        if os.name == "nt":
            for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
                base = os.environ.get(variable)
                if base:
                    candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
            names = ("chrome.exe", "chrome")
        else:
            candidates.extend((
                Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                Path("/usr/bin/google-chrome"),
                Path("/usr/bin/google-chrome-stable"),
            ))
            names = ("google-chrome", "google-chrome-stable")
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
        for name in names:
            located = shutil.which(name)
            if located:
                return located
        return None

    def open_in_chrome(self) -> None:
        """Open the active official HyperFrames Studio URL in Google Chrome."""
        self._update_open_chrome_enabled()
        if not self.open_chrome_button.isEnabled() or self.hyperframes_workspace is None:
            QMessageBox.information(
                self, "HyperFrames Preview",
                "Enable HyperFrames and sync the active project before opening its Studio preview.",
            )
            return
        self._open_chrome_when_ready = True
        if not self.hyperframes_workspace.start_embedded_preview():
            self._open_chrome_when_ready = False
            QMessageBox.warning(
                self, "HyperFrames Preview",
                "The official HyperFrames preview could not be started. Check the HyperFrames Engine status and try again.",
            )

    def _launch_chrome(self, value: str) -> bool:
        url = QUrl(value)
        if url.scheme() != "http" or url.host() != "127.0.0.1" or url.port() <= 0:
            QMessageBox.warning(self, "Open in Chrome", "HyperFrames returned an invalid local preview URL.")
            return False
        executable = self._find_chrome_executable()
        if not executable:
            QMessageBox.warning(
                self, "Google Chrome not found",
                "Google Chrome could not be found. Install Chrome or add chrome.exe to PATH, then try again.",
            )
            return False
        try:
            result = QProcess.startDetached(executable, [url.toString()])
            started = result[0] if isinstance(result, tuple) else bool(result)
        except (OSError, RuntimeError, TypeError):
            started = False
        if not started:
            QMessageBox.warning(self, "Open in Chrome", "Google Chrome could not be launched.")
            return False
        self._chrome_opened_for_session = True
        self.status.setText("Official HyperFrames Studio · opened in Chrome")
        return True

    @staticmethod
    def _clock(value: float) -> str:
        seconds = max(0, int(value or 0))
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def _schedule_preview_refresh(self, *_args) -> None:
        """Coalesce projectUpdated and HyperFrames availability notifications."""
        if self._refresh_scheduled:
            return
        self._refresh_scheduled = True
        QTimer.singleShot(0, self._flush_scheduled_refresh)

    def _flush_scheduled_refresh(self) -> None:
        self._refresh_scheduled = False
        self._on_project_changed(self.project_context.root, self.project_context.document)

    def _on_project_changed(self, root, document) -> None:
        self._update_open_chrome_enabled()
        next_root = Path(root).resolve() if root else None
        if next_root != self._project_root:
            self._project_root = next_root
            self._current_time = 0.0
            self._resume_time = 0.0
            self._duration = 0.0
            self.play_button.setText("Play")
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(0)
            self.seek_slider.blockSignals(False)
            self.time_label.setText("00:00 / 00:00")
            self._fallback_message = ""
            self._ready_status = ""
        if not root or not document:
            if self.hyperframes_workspace is not None:
                self.hyperframes_workspace.stop_embedded_preview()
            self.server.stop()
            self._active_mode = "unavailable"
            self._project_root = None
            self._fallback_message = ""
            if self._page is not None:
                self._page.set_allowed_url(None)
            if self._view is not None:
                self._view.setHtml(
                    "<html><body style='background:#f7f7f8;color:#202123;font:16px Segoe UI;padding:32px'>"
                    "<h2>No active project</h2><p>Open a project to preview its scenes and media.</p></body></html>"
                )
            self.status.setText("No project selected")
            self._duration = 0.0
            self._current_time = 0.0
            self._resume_time = 0.0
            self._set_selected_clip(None)
            self.seek_slider.setValue(0)
            self.time_label.setText("00:00 / 00:00")
            self._set_native_controls_enabled(False)
            return
        self._set_selected_clip(None)
        self.refresh_preview()

    def _set_native_controls_enabled(self, enabled: bool) -> None:
        self.play_button.setEnabled(enabled and self._view is not None)
        self.seek_slider.setEnabled(enabled and self._view is not None)
        if enabled:
            self.time_label.setText(f"{self._clock(self._current_time)} / {self._clock(self._duration)}")
        elif self._active_mode == "hyperframes":
            self.time_label.setText("Use the official HyperFrames player controls")
        else:
            self.time_label.setText("Preview controls unavailable")
        if not enabled:
            self.replace_media_button.setEnabled(False)

    @staticmethod
    def _clip_for_playhead(document: dict | None, current_time: float) -> dict | None:
        """Resolve the topmost visible visual clip, including image/video overlays."""
        if not isinstance(document, dict):
            return None
        try:
            timeline = TimelineDocument.from_dict(document.get("timeline", {}))
        except (TypeError, ValueError, KeyError):
            return None
        tracks = {track.track_id: track for track in timeline.tracks}
        assets = {
            str(item.get("asset_id")): item
            for item in document.get("assets", [])
            if isinstance(item, dict) and item.get("asset_id")
        }
        visual_clips = []
        for clip in timeline.clips:
            asset = assets.get(clip.asset_id, {})
            kind = clip.kind
            if kind in {"overlay", "layer"}:
                media_type = str(asset.get("media_type") or "")
                kind = media_type if media_type in {"video", "image"} else (
                    "text" if clip.properties.get("text") or clip.properties.get("content") else kind
                )
            if kind in {"video", "image"}:
                visual_clips.append((clip, kind))
        visual_clips.sort(key=lambda pair: (
            pair[0].start, tracks[pair[0].track_id].order, pair[0].clip_id
        ))
        clip_numbers = {clip.clip_id: index + 1 for index, (clip, _kind) in enumerate(visual_clips)}
        try:
            playhead = max(0.0, float(current_time))
        except (TypeError, ValueError):
            return None
        active = [
            (clip, kind) for clip, kind in visual_clips
            if tracks[clip.track_id].visible and clip.start <= playhead < clip.end
        ]
        if not active:
            return None
        clip, kind = max(active, key=lambda pair: (
            tracks[pair[0].track_id].order, pair[0].start, pair[0].clip_id
        ))
        asset = assets.get(clip.asset_id, {})
        return {
            "id": clip.clip_id,
            "assetId": clip.asset_id,
            "number": clip_numbers.get(clip.clip_id),
            "label": clip.label or f"Clip {clip_numbers.get(clip.clip_id, '')}",
            "assetName": str(asset.get("filename") or asset.get("name") or clip.label or "Media"),
            "kind": kind,
        }

    def _set_selected_clip(self, clip: dict | None) -> None:
        self._current_clip = clip if isinstance(clip, dict) else None
        if not self._current_clip:
            self.clip_title.setText("No clip at playhead")
            self.clip_media.setText("Move the playhead over a visual clip")
            self.replace_media_button.setEnabled(False)
            return
        number = self._current_clip.get("number")
        label = str(self._current_clip.get("label") or "Clip")
        self.clip_title.setText(f"Clip {int(number):02d}" if isinstance(number, (int, float)) else label)
        self.clip_media.setText(str(self._current_clip.get("assetName") or "Media"))
        self.replace_media_button.setEnabled(
            self._active_mode == "native"
            and self.project_context.is_open
            and self._current_clip.get("kind") in {"video", "image"}
        )

    def replace_current_clip_media(self) -> None:
        """Replace only the visual asset referenced by the clip under the preview playhead."""
        selected = self._current_clip
        if not selected or not self.project_context.is_open or self.project_context.root is None:
            return
        if self._active_mode != "native":
            QMessageBox.information(
                self, "Replace Media",
                "Clip replacement is available in HyperFame's native preview. Disable the optional HyperFrames preview to use it.",
            )
            return

        source_name, _ = QFileDialog.getOpenFileName(
            self,
            "Replace current clip media",
            "",
            "Visual media (*.mp4 *.mov *.mkv *.webm *.avi *.m4v *.wmv *.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff *.gif)",
        )
        if not source_name:
            return
        selected_source = Path(source_name).expanduser()
        if selected_source.is_symlink():
            QMessageBox.warning(self, "Replace Media", "Choose the media file itself, not a symbolic link.")
            return
        source = selected_source.resolve()
        extension = source.suffix.lower()
        if extension in VIDEO_EXTENSIONS:
            media_type = "video"
        elif extension in IMAGE_EXTENSIONS:
            media_type = "image"
        else:
            QMessageBox.warning(self, "Replace Media", "Choose a supported image or video file.")
            return

        document = copy.deepcopy(self.project_context.document)
        timeline = document.get("timeline", {})
        clips = timeline.get("clips", []) if isinstance(timeline, dict) else []
        target_clip = next(
            (clip for clip in clips if isinstance(clip, dict) and clip.get("clip_id") == selected.get("id")),
            None,
        )
        if target_clip is None:
            QMessageBox.warning(self, "Replace Media", "The selected clip no longer exists. Refresh the preview and try again.")
            return

        project_root = Path(self.project_context.root)
        media_folder = project_root / "media"
        try:
            if not source.is_file() or source.is_symlink():
                raise OSError("The selected media file is not a regular file.")
            media_folder.mkdir(parents=True, exist_ok=True)
            asset_id = str(uuid.uuid4())
            safe_name = f"{asset_id[:8]}_{source.name}"
            destination = media_folder / safe_name
            shutil.copy2(source, destination)
            relative_path = destination.relative_to(project_root).as_posix()
            probe = _probe(source, shutil.which("ffprobe")) if media_type == "video" else {}
            streams = probe.get("streams", []) if isinstance(probe, dict) else []
            video_stream = next((item for item in streams if item.get("codec_type") == "video"), {})
            has_audio = any(item.get("codec_type") == "audio" for item in streams)
            format_data = probe.get("format", {}) if isinstance(probe, dict) else {}
            try:
                media_duration = float(format_data["duration"]) if format_data.get("duration") else None
            except (TypeError, ValueError):
                media_duration = None
            asset = MediaAsset(
                asset_id=asset_id,
                path=str(destination),
                relative_path=relative_path,
                filename=source.name,
                media_type=media_type,
                extension=extension,
                size_bytes=destination.stat().st_size,
                duration=media_duration,
                width=int(video_stream["width"]) if video_stream.get("width") else None,
                height=int(video_stream["height"]) if video_stream.get("height") else None,
                has_audio=has_audio,
                has_video=(media_type == "video"),
            )
            document.setdefault("assets", []).append(asset.to_dict())
            target_clip["asset_id"] = asset_id
            target_clip["kind"] = media_type
            self._resume_time = self._current_time
            self.project_context.replace_document_undoable(
                document,
                label="Replace Clip Media",
            )
            self.status.setText(f"Replaced media for Clip {int(selected.get('number') or 0):02d}.")
        except Exception as exc:
            try:
                if "destination" in locals():
                    destination.unlink(missing_ok=True)
            except OSError:
                pass
            QMessageBox.warning(self, "Replace Media", f"Could not replace clip media: {exc}")

    def refresh_preview(self) -> None:
        if self._view is None:
            return
        if self._active_mode == "native":
            self._resume_time = self._current_time
        if not self.project_context.is_open:
            self.status.setText("No project selected")
            return

        can_use_hyperframes = bool(
            self.hyperframes_workspace is not None
            and self.hyperframes_workspace.can_preview()
        )
        if can_use_hyperframes:
            self._fallback_message = ""
            self.server.stop()
            self._active_mode = "hyperframes"
            self._set_native_controls_enabled(False)
            self._set_selected_clip(None)
            self.status.setText("Starting official HyperFrames preview…")
            self._page.set_allowed_url(None)
            self._view.setHtml(
                "<html><body style='background:#f7f7f8;color:#202123;font:16px Segoe UI;padding:32px'>"
                "<h2>Starting official HyperFrames Studio</h2><p>Waiting for the local preview server…</p></body></html>"
            )
            if not self.hyperframes_workspace.start_embedded_preview():
                self._load_native_preview()
            return

        if self.hyperframes_workspace is not None:
            if self.hyperframes_workspace.feature.enabled():
                self._fallback_message = "HyperFrames sync is stale or unavailable; showing native preview until you synchronize again."
            self.hyperframes_workspace.stop_embedded_preview()
        self._load_native_preview()

    def _load_native_preview(self) -> None:
        if self._view is None or not self.project_context.is_open:
            return
        try:
            self._ready_status = ""
            url = self.server.start(self.project_context.root, self.project_context.document)
            self._active_mode = self.server.mode
            self._set_native_controls_enabled(True)
            self._page.set_allowed_url(None)
            self._view.load(QUrl(url))
            mode = {
                "rendered-output": "FFmpeg rendered output",
                "native": "Native scene composition",
            }.get(self.server.mode, "Project preview")
            display_mode = "FFmpeg rendered output" if self.server.mode == "rendered-output" else "Native composition preview"
            self.status.setText(f"{display_mode} · starting")
        except Exception as exc:
            self._active_mode = "unavailable"
            self.status.setText(f"Preview error: {exc}")
            self._view.setHtml(
                "<html><body style='background:#f7f7f8;color:#202123;font:16px Segoe UI;padding:32px'>"
                "<h2>Preview unavailable</h2><p>The project preview could not be started.</p></body></html>"
            )

    def _on_hyperframes_preview_ready(self, url: str) -> None:
        if not self.project_context.is_open:
            return
        if (
            self.hyperframes_workspace is None
            or self.hyperframes_workspace.current_project_root != self.project_context.root
            or not self.hyperframes_workspace.can_preview()
        ):
            return
        parsed = QUrl(url)
        if parsed.scheme() != "http" or parsed.host() != "127.0.0.1" or parsed.port() <= 0:
            self._open_chrome_when_ready = False
            self._on_hyperframes_preview_error("HyperFrames returned an unsafe preview URL.")
            return
        self.server.stop()
        self._active_mode = "hyperframes"
        self._set_native_controls_enabled(False)
        chrome_opened = False
        if self._open_chrome_when_ready:
            self._open_chrome_when_ready = False
            chrome_opened = self._launch_chrome(url)
        if self._view is not None and self._page is not None:
            self._page.set_allowed_url(url)
            self._view.load(parsed)
            suffix = " · Chrome also open" if chrome_opened else ""
            self.status.setText(f"Official HyperFrames Studio · starting{suffix}")
        elif chrome_opened:
            self.status.setText("Official HyperFrames Studio · opened in Chrome")

    def _on_hyperframes_preview_error(self, message: str) -> None:
        if self._open_chrome_when_ready:
            self._open_chrome_when_ready = False
            QMessageBox.warning(self, "HyperFrames Preview", message)
        if self._active_mode != "hyperframes" or not self.project_context.is_open:
            return
        self._fallback_message = f"HyperFrames preview unavailable: {message}"
        self.hyperframes_workspace.stop_embedded_preview()
        self._load_native_preview()

    def _on_load_finished(self, ok: bool) -> None:
        if not ok:
            if self._active_mode == "hyperframes":
                if self._chrome_opened_for_session:
                    self.status.setText("Embedded preview failed · official preview remains open in Chrome")
                    return
                self._on_hyperframes_preview_error("The embedded HyperFrames page failed to load.")
            else:
                self.status.setText("Preview failed to load. Check media paths and the application log.")
                self._set_native_controls_enabled(False)
                self._set_selected_clip(None)
            return
        if self._active_mode == "hyperframes":
            self.status.setText("Official HyperFrames Studio · ready")
            return
        mode = "FFmpeg rendered output" if self._active_mode == "rendered-output" else "Native composition preview"
        suffix = f" · {self._fallback_message}" if self._fallback_message else ""
        self._ready_status = f"{mode} · ready{suffix}"
        self.status.setText(self._ready_status)
        self._fallback_message = ""
        resume_at = max(0.0, self._resume_time)
        self._resume_time = 0.0
        # Serialize the browser state explicitly. Qt WebEngine's conversion of
        # JavaScript objects varies across PySide/Qt versions; a JSON string is
        # stable and prevents the playback poller from silently discarding it.
        self._run_js(
            "(() => { const p=window.hyperfamePreview; if(!p)return ''; "
            f"p.seek({resume_at}); return JSON.stringify(p.state()); }})()",
            self._update_playback,
        )

    def _run_js(self, script: str, callback=None) -> None:
        if self._view is not None:
            self._view.page().runJavaScript(script, callback or (lambda _value: None))

    def _set_duration(self, value) -> None:
        try:
            self._duration = max(0.0, float(value or 0))
        except (TypeError, ValueError):
            self._duration = 0.0
        self.time_label.setText(f"00:00 / {self._clock(self._duration)}")

    def toggle_playback(self) -> None:
        if self._active_mode == "hyperframes":
            return
        self._run_js(
            "(() => { const p=window.hyperfamePreview; if(p){"
            "const s=p.state(); s.playing?p.pause():p.play(); return !s.playing; }"
            "const v=document.querySelector('video'); if(!v)return false;"
            "if(v.paused){v.play();return true;}v.pause();return false; })()",
            lambda playing: self.play_button.setText("Pause" if playing else "Play"),
        )

    def seek(self, position: int) -> None:
        if self._active_mode == "hyperframes":
            return
        seconds = self._duration * max(0, min(1000, int(position))) / 1000
        self._run_js(
            f"(() => {{ const p=window.hyperfamePreview; if(p) p.seek({seconds}); "
            f"else {{ const v=document.querySelector('video'); if(v) v.currentTime={seconds}; }} }})()"
        )

    def _poll_playback(self) -> None:
        if self._view is None or self._active_mode == "hyperframes":
            return
        self._run_js(
            "(() => { const p=window.hyperfamePreview; "
            "if(p)return JSON.stringify(p.state()); "
            "const v=document.querySelector('video'); "
            "return v?JSON.stringify({current:v.currentTime||0,"
            "duration:Number.isFinite(v.duration)?v.duration:0,"
            "playing:!v.paused,selectedClip:null}):''; })()",
            self._update_playback,
        )

    def _update_playback(self, state) -> None:
        # QWebEngine may return JavaScript objects as QVariantMap, QJSValue, or
        # strings depending on the Qt/PySide build. The preview now requests
        # JSON explicitly, but accept the other representations defensively.
        if isinstance(state, str):
            try:
                state = json.loads(state)
            except (TypeError, ValueError):
                return
        elif not isinstance(state, dict):
            try:
                state = state.toVariant() if hasattr(state, "toVariant") else state
            except Exception:
                return
            if isinstance(state, str):
                try:
                    state = json.loads(state)
                except (TypeError, ValueError):
                    return
        if not isinstance(state, dict):
            return
        media_errors = state.get("mediaErrors", [])
        if isinstance(media_errors, list) and media_errors:
            self.status.setText("Playback issue · " + " · ".join(str(item) for item in media_errors[:3]))
        elif self._ready_status and self._active_mode == "native":
            self.status.setText(self._ready_status)
        try:
            current = max(0.0, float(state.get("current", 0)))
            duration = max(0.0, float(state.get("duration", 0)))
        except (TypeError, ValueError):
            return
        self._duration = duration
        self._current_time = current
        selected = self._clip_for_playhead(self.project_context.document, current) if self._active_mode == "native" else None
        self._set_selected_clip(selected)
        self.seek_slider.blockSignals(True)
        self.seek_slider.setValue(round(current / duration * 1000) if duration else 0)
        self.seek_slider.blockSignals(False)
        self.time_label.setText(f"{self._clock(current)} / {self._clock(duration)}")
        self.play_button.setText("Pause" if state.get("playing") else "Play")

    def _handle_fullscreen_request(self, request) -> None:
        request.accept()
        if self._view is None:
            return
        if request.toggleOn():
            self._view.showFullScreen()
        else:
            self._view.showNormal()

    def toggle_fullscreen(self) -> None:
        self._run_js(
            "(() => { const e=document.querySelector('#stage')||document.documentElement; "
            "if(document.fullscreenElement) document.exitFullscreen(); else e.requestFullscreen?.(); })()"
        )

    def closeEvent(self, event) -> None:
        self._poller.stop()
        self.server.stop()
        if self.hyperframes_workspace is not None:
            self.hyperframes_workspace.stop_embedded_preview()
        super().closeEvent(event)
