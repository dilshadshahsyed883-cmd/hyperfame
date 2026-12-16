"""Embedded Chromium preview panel for native and official HyperFrames previews."""

from __future__ import annotations

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget
)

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
        self._view = None
        self._page = None
        self._active_mode = "unavailable"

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
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_preview)
        header.addWidget(self.refresh_button)
        layout.addLayout(header)

        if WEBENGINE_AVAILABLE:
            self._view = QWebEngineView(self)
            self._page = _RestrictedPreviewPage(self.server, self._view)
            self._view.setPage(self._page)
            settings = self._view.settings()
            settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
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
        self.project_context.projectChanged.connect(self._on_project_changed)
        self.project_context.projectUpdated.connect(self._on_project_changed)
        if self.hyperframes_workspace is not None:
            self.hyperframes_workspace.previewReady.connect(self._on_hyperframes_preview_ready)
            self.hyperframes_workspace.previewError.connect(self._on_hyperframes_preview_error)
            self.hyperframes_workspace.previewAvailabilityChanged.connect(self.refresh_preview)
        if self.project_context.is_open:
            self._on_project_changed(self.project_context.root, self.project_context.document)

    @staticmethod
    def _clock(value: float) -> str:
        seconds = max(0, int(value or 0))
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def _on_project_changed(self, root, document) -> None:
        if not root or not document:
            if self.hyperframes_workspace is not None:
                self.hyperframes_workspace.stop_embedded_preview()
            self.server.stop()
            self._active_mode = "unavailable"
            if self._page is not None:
                self._page.set_allowed_url(None)
            if self._view is not None:
                self._view.setHtml(
                    "<html><body style='background:#f7f7f8;color:#202123;font:16px Segoe UI;padding:32px'>"
                    "<h2>No active project</h2><p>Open a project to preview its scenes and media.</p></body></html>"
                )
            self.status.setText("No project selected")
            self._duration = 0.0
            self.seek_slider.setValue(0)
            self.time_label.setText("00:00 / 00:00")
            self._set_native_controls_enabled(False)
            return
        self.refresh_preview()

    def _set_native_controls_enabled(self, enabled: bool) -> None:
        self.play_button.setEnabled(enabled)
        self.seek_slider.setEnabled(enabled)
        self.time_label.setText("00:00 / 00:00" if enabled else "Use the player controls in HyperFrames Studio")

    def refresh_preview(self) -> None:
        if self._view is None:
            return
        if not self.project_context.is_open:
            self.status.setText("No project selected")
            return

        if self.hyperframes_workspace is not None and self.hyperframes_workspace.can_preview():
            self.server.stop()
            self._active_mode = "hyperframes"
            self._set_native_controls_enabled(False)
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
            self.hyperframes_workspace.stop_embedded_preview()
        self._load_native_preview()

    def _load_native_preview(self) -> None:
        if self._view is None or not self.project_context.is_open:
            return
        try:
            url = self.server.start(self.project_context.root, self.project_context.document)
            self._active_mode = self.server.mode
            self._set_native_controls_enabled(True)
            self._page.set_allowed_url(None)
            self._view.load(QUrl(url))
            mode = {
                "rendered-output": "FFmpeg rendered output",
                "native": "Native scene composition",
            }.get(self.server.mode, "Project preview")
            self.status.setText(f"{mode} · starting")
        except Exception as exc:
            self._active_mode = "unavailable"
            self.status.setText(f"Preview error: {exc}")
            self._view.setHtml(
                "<html><body style='background:#f7f7f8;color:#202123;font:16px Segoe UI;padding:32px'>"
                "<h2>Preview unavailable</h2><p>The project preview could not be started.</p></body></html>"
            )

    def _on_hyperframes_preview_ready(self, url: str) -> None:
        if self._view is None or not self.project_context.is_open:
            return
        if (
            self.hyperframes_workspace is None
            or self.hyperframes_workspace.current_project_root != self.project_context.root
            or not self.hyperframes_workspace.can_preview()
        ):
            return
        parsed = QUrl(url)
        if parsed.scheme() != "http" or parsed.host() != "127.0.0.1" or parsed.port() <= 0:
            self._on_hyperframes_preview_error("HyperFrames returned an unsafe preview URL.")
            return
        self.server.stop()
        self._active_mode = "hyperframes"
        self._set_native_controls_enabled(False)
        self._page.set_allowed_url(url)
        self._view.load(parsed)
        self.status.setText("Official HyperFrames Studio · starting")

    def _on_hyperframes_preview_error(self, message: str) -> None:
        if self._active_mode != "hyperframes" or not self.project_context.is_open:
            return
        self.status.setText(f"HyperFrames preview unavailable: {message} · using native preview")
        self.hyperframes_workspace.stop_embedded_preview()
        self._load_native_preview()

    def _on_load_finished(self, ok: bool) -> None:
        if not ok:
            self.status.setText("Preview failed to load")
            return
        if self._active_mode == "hyperframes":
            self.status.setText("Official HyperFrames Studio · ready")
            return
        self.status.setText("Preview ready")
        self._run_js(
            "(() => { const s = window.hyperfamePreview?.state?.(); "
            "if (s) return s.duration; const v=document.querySelector('video'); "
            "return v && Number.isFinite(v.duration) ? v.duration : 0; })()",
            self._set_duration,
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
            "(() => { const p=window.hyperfamePreview; if(p)return p.state(); "
            "const v=document.querySelector('video'); return v?{current:v.currentTime||0,"
            "duration:Number.isFinite(v.duration)?v.duration:0,playing:!v.paused}:null; })()",
            self._update_playback,
        )

    def _update_playback(self, state) -> None:
        if not isinstance(state, dict):
            return
        try:
            current = max(0.0, float(state.get("current", 0)))
            duration = max(0.0, float(state.get("duration", 0)))
        except (TypeError, ValueError):
            return
        self._duration = duration
        self.seek_slider.blockSignals(True)
        self.seek_slider.setValue(round(current / duration * 1000) if duration else 0)
        self.seek_slider.blockSignals(False)
        self.time_label.setText(f"{self._clock(current)} / {self._clock(duration)}")
        self.play_button.setText("Pause" if state.get("playing") else "Play")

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
