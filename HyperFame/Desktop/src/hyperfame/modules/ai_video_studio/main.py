from hyperfame.core.diagnostic_logs import event as diagnostic_event
import sys
import threading
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from PySide6.QtCore import Qt, QSize, QObject, QThread, Signal, Slot, QUrl, QProcess, QProcessEnvironment, QTimer
from PySide6.QtGui import QFont, QAction
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFrame, QLabel, QPushButton,
    QVBoxLayout, QHBoxLayout, QGridLayout, QStackedWidget, QLineEdit,
    QTextEdit, QFileDialog, QComboBox, QProgressBar, QTableWidget,
    QTableWidgetItem, QHeaderView, QListWidget, QListWidgetItem,
    QMessageBox, QSplitter, QScrollArea, QDialog, QDialogButtonBox, QFormLayout, QCheckBox
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget

APP_DIR = Path(__file__).resolve().parent

from hyperfame.core.storage import safe_storage_name, storage_root, unique_storage_path
from .services.secure_settings import load_groq_key, save_groq_key, load_settings, save_settings

STYLE = """
QMainWindow, QWidget { background: #101318; color: #E8ECF2; font-family: 'Segoe UI'; font-size: 10pt; }
QLabel { background: transparent; }
QFrame#Sidebar { background: #151A21; border-right: 1px solid #29313C; }
QFrame#Topbar { background: #151A21; border-bottom: 1px solid #29313C; }
QFrame#Panel { background: #171D26; border: 1px solid #293442; border-radius: 12px; }
QLabel#Muted { color: #8995A5; }
QLabel#PageTitle { font-size: 21pt; font-weight: 700; color: #F4F7FB; }
QLabel#SectionTitle { font-size: 12pt; font-weight: 650; color: #F4F7FB; }
QPushButton { background: #222B37; color: #E8ECF2; border: 1px solid #344253; border-radius: 8px; padding: 9px 13px; }
QPushButton:hover { background: #2B3746; border-color: #55708F; }
QPushButton#Primary { background: #3478F6; border: 1px solid #3478F6; color: white; font-weight: 650; }
QPushButton#Primary:hover { background: #4B89FF; }
QPushButton#Nav { text-align: left; padding: 12px 14px; background: transparent; border: 0; color: #AAB5C3; }
QPushButton#Nav:checked { background: #24344A; color: #FFFFFF; border-left: 3px solid #4388FF; }
QLineEdit, QTextEdit, QComboBox { background: #10151C; color: #E8ECF2; border: 1px solid #344253; border-radius: 8px; padding: 9px; selection-background-color: #3478F6; }
QTextEdit { padding: 10px; }
QComboBox QAbstractItemView { background: #171D26; color: #E8ECF2; selection-background-color: #3478F6; }
QProgressBar { background: #252E3A; border: 0; border-radius: 5px; height: 9px; text-align: center; }
QProgressBar::chunk { background: #3478F6; border-radius: 5px; }
QTableWidget { background: #111720; border: 1px solid #293442; border-radius: 8px; gridline-color: #293442; }
QHeaderView::section { background: #202936; color: #AEBAC8; padding: 8px; border: 0; }
QListWidget { background: #111720; border: 1px solid #293442; border-radius: 8px; padding: 5px; }
"""

def label(text, object_name=None):
    w = QLabel(text)
    if object_name:
        w.setObjectName(object_name)
    return w

def panel(title=None):
    f = QFrame()
    f.setObjectName("Panel")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(10)
    if title:
        lay.addWidget(label(title, "SectionTitle"))
    return f, lay

class RenderWorker(QObject):
    progress = Signal(dict)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, project_folder, burn_subtitles=False, output_file=None):
        super().__init__()
        self.project_folder = project_folder
        self.burn_subtitles = burn_subtitles
        self.output_file = output_file
        self.cancel_event = threading.Event()
        self.is_native = (Path(project_folder).expanduser() / "hyperfame.project.json").is_file()

    def cancel(self):
        self.cancel_event.set()

    @Slot()
    def run(self):
        try:
            project_root = Path(self.project_folder).expanduser().resolve()
            native_project_file = project_root / "hyperfame.project.json"
            if native_project_file.is_file():
                from .engines.native_renderer import render_native_project
                result = render_native_project(
                    project_root,
                    output_file=self.output_file,
                    progress=lambda event: self.progress.emit(event),
                    cancel_event=self.cancel_event,
                )
            else:
                from .engines.video_renderer import render_project_video
                result = render_project_video(
                    project_root,
                    output_file=self.output_file,
                    burn_subtitles=self.burn_subtitles,
                    progress=lambda event: self.progress.emit(event),
                )
            # Resolve and validate the output on the worker thread. The GUI
            # receives only verified metadata, never a file-system task.
            output_value = result.get("output_file") or self.output_file
            if not output_value:
                raise RuntimeError("FFmpeg did not return an output file.")
            output = Path(output_value).expanduser().resolve()
            if not output.is_file() or output.stat().st_size <= 0:
                raise RuntimeError("FFmpeg reported success, but the exported MP4 is missing or empty.")
            result = dict(result, output_file=str(output), size_bytes=output.stat().st_size)
            self.finished.emit(result)
        except Exception as exc:
            # The controller always allocates a unique output file. Cleanup
            # belongs here, not in a GUI completion/error callback.
            if self.output_file:
                try:
                    Path(self.output_file).unlink(missing_ok=True)
                except OSError:
                    pass
            self.failed.emit(str(exc))



class PipelineWorker(QObject):
    progress = Signal(dict)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, project_folder, api_key, parallel_workers=3, clip_selection_percentage=60):
        super().__init__()
        self.project_folder = project_folder
        self.api_key = api_key
        self.parallel_workers = parallel_workers
        self.clip_selection_percentage = clip_selection_percentage
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            import json
            from .services.pipeline import run_media_pipeline
            project = Path(self.project_folder)
            config = json.loads((project / "project.json").read_text(encoding="utf-8"))
            preview_output = project / "Exports" / ".pipeline_preview_pending.mp4"
            result = run_media_pipeline(
                project, config.get("youtube_links", []),
                render_output_file=str(preview_output),
                project_name=config.get("project_name") or project.name,
                script=config.get("script", ""), voice=config.get("voice", ""),
                groq_api_key=self.api_key, parallel_workers=self.parallel_workers,
                clip_selection_percentage=self.clip_selection_percentage,
                progress=lambda event: self.progress.emit(event),
                cancel_event=self.cancel_event,
            )
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class TranscriptRecoveryWorker(QObject):
    progress = Signal(dict)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, project_folder, api_key, model, language="en"):
        super().__init__()
        self.project_folder = str(project_folder)
        self.api_key = str(api_key)
        self.model = str(model)
        self.language = str(language)
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            from .services.section_narration import transcribe_sectioned_narration
            result = transcribe_sectioned_narration(
                self.project_folder,
                api_key=self.api_key,
                model=self.model,
                language=self.language,
                progress=lambda event: self.progress.emit(event),
                cancel_event=self.cancel_event,
            )
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    # Emitted only by GUI-thread slots. The host subscribes before the worker
    # starts, so a fast render cannot miss registration or a terminal event.
    renderJobStarted = Signal(str, str, bool)
    renderJobProgress = Signal(dict)
    renderJobSucceeded = Signal(dict)
    renderJobFailed = Signal(str)

    def __init__(self):
        super().__init__()
        self.settings_data = load_settings()
        self.mcp_settings = self.settings_data.get("powershell_mcp", {})
        if not isinstance(self.mcp_settings, dict):
            self.mcp_settings = {}
        self.mcp_tunnel_process = QProcess(self)
        self.mcp_tunnel_process.setProcessChannelMode(QProcess.MergedChannels)
        self.mcp_tunnel_process.readyReadStandardOutput.connect(self._read_mcp_tunnel_output)
        self.mcp_tunnel_process.started.connect(self._on_mcp_tunnel_started)
        self.mcp_tunnel_process.finished.connect(self._on_mcp_tunnel_finished)
        self.mcp_tunnel_process.errorOccurred.connect(self._on_mcp_tunnel_error)
        self.mcp_doctor_process = QProcess(self)
        self.mcp_doctor_process.setProcessChannelMode(QProcess.MergedChannels)
        self.mcp_doctor_process.readyReadStandardOutput.connect(self._read_mcp_doctor_output)
        self.mcp_doctor_process.started.connect(self._on_mcp_doctor_started)
        self.mcp_doctor_process.finished.connect(self._on_mcp_doctor_finished)
        self.mcp_doctor_process.errorOccurred.connect(self._on_mcp_doctor_error)
        self.setWindowTitle("HyperFame Studio · AI Video + Windows Automation")
        self.resize(1440, 900)
        self.setMinimumSize(1120, 720)
        root = QWidget()
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.setCentralWidget(root)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(235)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(14, 20, 14, 18)
        sl.setSpacing(8)
        brand = QHBoxLayout()
        mark = QLabel("✦")
        mark.setStyleSheet("background:#3478F6;color:white;border-radius:9px;padding:8px;font-size:17pt;font-weight:700;")
        brand.addWidget(mark)
        btxt = QVBoxLayout()
        btxt.addWidget(QLabel("HYPERFAME STUDIO"))
        btxt.addWidget(label("VIDEO + WINDOWS AUTOMATION", "Muted"))
        brand.addLayout(btxt)
        brand.addStretch()
        sl.addLayout(brand)
        sl.addSpacing(28)
        sl.addWidget(label("WORKSPACE", "Muted"))
        self.nav_buttons = []
        self.stack = QStackedWidget()
        pages = [
            ("▦   Overview", self.make_overview()),
            ("＋   New Project", self.make_project()),
            ("▤   Pipeline", self.make_pipeline()),
            ("▥   Timeline", self.make_timeline()),
            ("⚙   Settings", self.make_settings()),
            ("⌘   Windows MCP", self.make_windows_mcp()),
        ]
        for i, (name, page) in enumerate(pages):
            btn = QPushButton(name)
            btn.setObjectName("Nav")
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked=False, ix=i: self.navigate(ix))
            sl.addWidget(btn)
            self.nav_buttons.append(btn)
            self.stack.addWidget(page)
        sl.addStretch()
        sl.addWidget(label("VERSION 0.2.0 · PYTHON + MCP", "Muted"))
        outer.addWidget(sidebar)

        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        top = QFrame()
        top.setObjectName("Topbar")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(24, 12, 24, 12)
        tl.addWidget(label("HyperFame  /  Video Production + Windows MCP", "Muted"))
        tl.addStretch()
        tl.addWidget(label("●  LOCAL DESKTOP APP"))
        cl.addWidget(top)
        cl.addWidget(self.stack)
        outer.addWidget(content, 1)
        self.update_project_folder_from_name()
        self.navigate(0)

    def navigate(self, index):
        self.stack.setCurrentIndex(index)
        for i, b in enumerate(self.nav_buttons):
            b.setChecked(i == index)

    def page_shell(self, title, subtitle):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(28, 25, 28, 28)
        lay.setSpacing(18)
        lay.addWidget(label(title, "PageTitle"))
        lay.addWidget(label(subtitle, "Muted"))
        return page, lay

    def make_overview(self):
        page, lay = self.page_shell("Production Overview", "Manage the active project and the original AI Video Studio production workflow.")
        row = QHBoxLayout()
        project_panel, project_layout = panel("Active HyperFame project")
        self.overview_project_label = label("No active project selected.", "Muted")
        self.overview_project_label.setWordWrap(True)
        project_layout.addWidget(self.overview_project_label)
        queue_panel, queue_layout = panel("Production queue")
        self.overview_queue_label = label("0 jobs queued.", "Muted")
        queue_layout.addWidget(self.overview_queue_label)
        row.addWidget(project_panel, 2)
        row.addWidget(queue_panel, 1)
        lay.addLayout(row)
        quick_panel, quick_layout = panel("Production workflow")
        quick_layout.addWidget(label("Project setup, narration, media preparation, production queue and FFmpeg export use the active HyperFame project.", "Muted"))
        start = QPushButton("Open Project Setup")
        start.setObjectName("Primary")
        start.clicked.connect(lambda: self.navigate(1))
        quick_layout.addWidget(start, alignment=Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(quick_panel)
        architecture, architecture_layout = panel("Available production components")
        for text in ("Shared project assets and metadata", "Narration and script preparation", "FFmpeg media assembly and export", "Optional HyperFrames and remote GPU Worker in Render & Export"):
            architecture_layout.addWidget(label("•  " + text))
        lay.addWidget(architecture)
        lay.addStretch()
        return page
    def make_project(self):
        page, lay = self.page_shell("Create New Project", "Set up the source material and preferences for a new video.")
        split = QSplitter(Qt.Horizontal)
        left = QWidget(); ll = QVBoxLayout(left); ll.setContentsMargins(0,0,8,0); ll.setSpacing(12)
        p, pl = panel("Project details")
        self.project_name = QLineEdit("Untitled Video Project")
        self.folder = QLineEdit()
        self.folder.setPlaceholderText("Automatically created inside Zip and Project Folder")
        self.folder.setReadOnly(False)
        browse = QPushButton("Browse")
        browse.clicked.connect(self.choose_folder)
        folderrow = QHBoxLayout()
        folderrow.addWidget(self.folder, 1)
        folderrow.addWidget(browse)
        pl.addWidget(label("Project name", "Muted")); pl.addWidget(self.project_name)
        pl.addWidget(label("Project folder · HyperFame shared storage", "Muted")); pl.addLayout(folderrow)
        self.project_folder_status = label("A matching folder will be reused; otherwise a new folder will be created.", "Muted")
        pl.addWidget(self.project_folder_status)
        self.project_name.textChanged.connect(self.update_project_folder_from_name)
        pl.addWidget(label("Video script", "Muted"))
        self.script = QTextEdit(); self.script.setPlaceholderText("Paste your complete video script here...")
        self.script.setMinimumHeight(170); pl.addWidget(self.script)
        pl.addWidget(label("YouTube source links", "Muted"))
        self.links = QTextEdit(); self.links.setPlaceholderText("Paste one YouTube URL per line...")
        self.links.setMaximumHeight(105); pl.addWidget(self.links)
        ll.addWidget(p)
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(8,0,0,0); rl.setSpacing(12)
        p2, p2l = panel("Voice & output")
        self.voice = QComboBox(); self.voice.addItems(["Select an Edge TTS voice", "en-US-GuyNeural", "en-US-JennyNeural", "en-GB-RyanNeural", "en-GB-SoniaNeural"])
        self.ratio = QComboBox(); self.ratio.addItems(["16:9 — YouTube landscape", "9:16 — Shorts / vertical", "1:1 — Square"])
        self.quality = QComboBox(); self.quality.addItems(["1080p — Full HD", "1440p — QHD", "2160p — 4K"])
        for title, widget in [("Voice selection", self.voice), ("Aspect ratio", self.ratio), ("Output resolution", self.quality)]:
            p2l.addWidget(label(title, "Muted")); p2l.addWidget(widget)
        rl.addWidget(p2)
        p3, p3l = panel("First-run behavior")
        p3l.addWidget(label("Production engines are integrated. Save the project setup before running the pipeline.", "Muted"))
        p3l.addWidget(label("• No API keys required\n• No media is modified\n• No rendering is started\n• Project settings stay local", "Muted"))
        rl.addWidget(p3); rl.addStretch()
        split.addWidget(left); split.addWidget(right); split.setSizes([720, 380])
        lay.addWidget(split, 1)
        actions = QHBoxLayout()
        actions.addStretch()
        capcut = QPushButton("Open Draft in CapCut")
        capcut.clicked.connect(self.open_capcut_draft)
        save = QPushButton("＋  Add to Queue"); save.setObjectName("Primary"); save.setToolTip("Save this project setup and add it to the Job Queue."); save.clicked.connect(self.save_project)
        actions.addWidget(capcut)
        actions.addWidget(save)
        lay.addLayout(actions)
        return page

    def project_path_from_name(self):
        name = re.sub(r'[<>:"/\\|?*]+', "_", self.project_name.text().strip()).strip(" .") or "Untitled Video Project"
        storage = storage_root()
        # Windows folder matching is case-insensitive; normalize explicitly on every OS.
        target = name.casefold()
        for child in storage.iterdir():
            if child.is_dir() and child.name.casefold() == target:
                return child
        return storage / name

    def update_project_folder_from_name(self, *_args):
        path = self.project_path_from_name()
        self.folder.setText(str(path))
        self.project_folder_status.setText("Existing matching folder found and will be reused." if path.exists() else "No matching folder found; it will be created when you add the project to the queue.")

    def open_capcut_draft(self):
        project = Path(self.folder.text().strip()).expanduser()
        if not project.is_dir() or not (project / "project.json").is_file():
            QMessageBox.information(self, "Save project first", "Click Add to Queue to save the project before creating its CapCut draft.")
            return
        try:
            draft = project / "CapCut_Draft"
            assets = draft / "Assets"
            assets.mkdir(parents=True, exist_ok=True)
            video_ext = {".mp4", ".mov", ".mkv", ".webm"}
            image_ext = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
            media = []
            image_root = project / "Ratio_Studio_Images"
            if not image_root.is_dir() or not any(image_root.rglob("*")):
                image_root = project / "Scanned_Images"
            for root in (image_root, project / "media_clips"):
                if root.is_dir():
                    media.extend(f for f in root.rglob("*") if f.is_file() and f.suffix.lower() in video_ext | image_ext)
            narration_dir = project / "Narration"
            audio = next((f for f in narration_dir.rglob("*") if f.is_file() and f.suffix.lower() in {".mp3", ".wav", ".m4a"}), None) if narration_dir.is_dir() else None
            materials, segments = [], []
            cursor = 0.0
            for idx, src in enumerate(media):
                dest = assets / f"{idx+1:04d}_{src.name}"
                if not dest.exists() or dest.stat().st_mtime < src.stat().st_mtime:
                    shutil.copy2(src, dest)
                is_video = dest.suffix.lower() in video_ext
                duration = 3.0 if is_video else 3.0
                materials.append({"id": f"material_{idx+1}", "type": "video" if is_video else "photo", "path": str(dest.resolve()), "duration": duration})
                segments.append({"id": f"segment_{idx+1}", "material_id": f"material_{idx+1}", "target_timerange": {"start": int(cursor*1000000), "duration": int(duration*1000000)}})
                cursor += duration
            audio_materials, audio_segments = [], []
            if audio:
                audio_dest = assets / audio.name
                if not audio_dest.exists() or audio_dest.stat().st_mtime < audio.stat().st_mtime:
                    shutil.copy2(audio, audio_dest)
                audio_materials.append({"id": "narration_1", "type": "audio", "path": str(audio_dest.resolve())})
                audio_segments.append({"id": "audio_segment_1", "material_id": "narration_1", "target_timerange": {"start": 0, "duration": int(max(cursor, 1)*1000000)}})
            content = {"draft_version": "1.0", "draft_name": project.name, "canvas_config": {"width": 1920, "height": 1080, "ratio": "original"}, "materials": {"videos": [m for m in materials if m["type"] == "video"], "photos": [m for m in materials if m["type"] == "photo"], "audios": audio_materials}, "tracks": [{"type": "video", "segments": segments}, {"type": "audio", "segments": audio_segments}]}
            (draft / "draft_content.json").write_text(json.dumps(content, indent=2), encoding="utf-8")
            (draft / "draft_meta_info.json").write_text(json.dumps({"draft_name": project.name, "draft_fold_path": str(draft.resolve()), "draft_materials": len(materials)+len(audio_materials)}, indent=2), encoding="utf-8")
            local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
            program_files = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
            candidates = [local / "CapCut/Apps/CapCut.exe", local / "Programs/CapCut/CapCut.exe",
                          program_files / "CapCut/Apps/CapCut.exe", program_files / "CapCut/CapCut.exe"]
            candidates.extend((local / "CapCut/Apps").glob("*/CapCut.exe") if (local / "CapCut/Apps").is_dir() else [])
            exe = next((candidate for candidate in candidates if candidate.is_file()), None)
            if exe:
                subprocess.Popen([str(exe), str(draft)], close_fds=True)
                QMessageBox.information(self, "CapCut draft created", f"Draft assets and timeline were created here:\n{draft}\n\nCapCut was launched. Draft compatibility can vary by CapCut version; if it does not import, open the draft folder in CapCut manually.")
            else:
                QMessageBox.warning(self, "CapCut not found", f"Draft created here:\n{draft}\n\nCapCut was not found in the standard Windows install locations. Install CapCut or open the draft folder manually. Draft format compatibility may vary by version.")
        except Exception as exc:
            QMessageBox.critical(self, "CapCut draft failed", str(exc))

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose project folder")
        if folder:
            self.folder.setText(folder)

    def save_project(self):
        context = getattr(self, "project_context", None)
        if context is not None and not context.is_open:
            QMessageBox.information(
                self, "Open a HyperFame project",
                "Create or open the active HyperFame project before saving AI Video Studio settings.",
            )
            return
        if not self.folder.text().strip():
            self.update_project_folder_from_name()
        if not self.folder.text().strip():
            QMessageBox.information(self, "Project folder required", "Enter a project name so its shared HyperFame storage folder can be created.")
            return
        from pathlib import Path
        import json
        path = Path(self.folder.text()).expanduser()
        if context is not None and context.is_open:
            path = Path(context.root)
        try:
            path.mkdir(parents=True, exist_ok=True)
            data = {
                "project_name": self.project_name.text(),
                "project_folder": str(path),
                "script": self.script.toPlainText(),
                "youtube_links": [x.strip() for x in self.links.toPlainText().splitlines() if x.strip()],
                "voice": self.voice.currentText(),
                "aspect_ratio": self.ratio.currentText(),
                "resolution": self.quality.currentText(),
                "status": "setup_saved"
            }
            (path / "project.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
            if context is not None and context.is_open:
                document = context.document
                metadata = document.setdefault("metadata", {})
                metadata["ai_video_studio"] = {
                    "project_name": data["project_name"],
                    "script": data["script"],
                    "youtube_links": data["youtube_links"],
                    "voice": data["voice"],
                    "aspect_ratio": data["aspect_ratio"],
                    "resolution": data["resolution"],
                }
                context.replace_document(document, persist=True)
            if hasattr(self, "pipeline_project_path"):
                self.pipeline_project_path.setText(str(path.resolve()))
            if hasattr(self, "render_project_path"):
                self.render_project_path.setText(str(path.resolve()))
            added = self.enqueue_project(path, data.get("project_name") or path.name)
            message = "Project saved and added to the queue." if added else "Project saved; it was already in the queue."
            QMessageBox.information(self, "Added to Queue", f"{message}\n\n{path}")
            self.navigate(2)
        except Exception as e:
            QMessageBox.critical(self, "Save failed", str(e))

    def enqueue_project(self, folder, project_name=None):
        resolved = str(Path(folder).resolve())
        if any(Path(job["folder"]).resolve() == Path(resolved) for job in self.queue_jobs):
            return False
        config_path = Path(resolved) / "project.json"
        if not config_path.is_file():
            return False
        if not project_name:
            try:
                project_name = json.loads(config_path.read_text(encoding="utf-8")).get("project_name") or Path(resolved).name
            except Exception:
                project_name = Path(resolved).name
        self.queue_jobs.append({"name": project_name, "folder": resolved, "status": "Queued", "progress": "0%"})
        self.refresh_queue_table()
        return True

    def make_pipeline(self):
        page, lay = self.page_shell("Job Queue", "Manage production jobs. Projects added from New Project appear here automatically.")
        self.queue_jobs = []
        self.queue_table = QTableWidget(0, 4)
        self.queue_table.setHorizontalHeaderLabels(["Project", "Folder", "Status", "Progress"])
        self.queue_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.queue_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.queue_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.queue_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.queue_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.queue_table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.queue_table, 1)

        actions = QHBoxLayout()
        add = QPushButton("＋  Add Project to Queue")
        add.setObjectName("Primary")
        add.clicked.connect(self.add_queue_project)
        remove = QPushButton("Remove Selected")
        remove.clicked.connect(self.remove_queue_project)
        self.queue_start_button = QPushButton("Start Queue")
        self.queue_start_button.setObjectName("Primary")
        self.queue_start_button.clicked.connect(self.start_queue)
        view = QPushButton("View Pipeline  ↗")
        view.clicked.connect(self.open_pipeline_dialog)
        self.retry_transcripts_button = QPushButton("Retry Failed Transcripts")
        self.retry_transcripts_button.setToolTip(
            "Re-transcribe only missing or failed narration sections; existing audio and valid transcripts are kept."
        )
        self.retry_transcripts_button.clicked.connect(self.retry_failed_transcripts)
        self.cancel_transcript_retry_button = QPushButton("Cancel Retry")
        self.cancel_transcript_retry_button.setEnabled(False)
        self.cancel_transcript_retry_button.clicked.connect(self.cancel_transcript_recovery)
        actions.addWidget(add)
        actions.addWidget(remove)
        actions.addWidget(self.retry_transcripts_button)
        actions.addWidget(self.cancel_transcript_retry_button)
        actions.addStretch()
        actions.addWidget(self.queue_start_button)
        actions.addWidget(view)
        lay.addLayout(actions)

        self.queue_summary = label("0 jobs · Add a saved project folder to begin.", "Muted")
        lay.addWidget(self.queue_summary)
        self.transcript_recovery_status = label("Transcript recovery idle.", "Muted")
        lay.addWidget(self.transcript_recovery_status)
        self.transcript_recovery_progress = QProgressBar()
        self.transcript_recovery_progress.setRange(0, 100)
        self.transcript_recovery_progress.setValue(0)
        lay.addWidget(self.transcript_recovery_progress)

        # The detailed production pipeline lives in a separate modal window.
        self.pipeline_dialog = QDialog(self)
        self.pipeline_dialog.setWindowTitle("Production Pipeline")
        self.pipeline_dialog.resize(850, 760)
        dlg_layout = QVBoxLayout(self.pipeline_dialog)
        dlg_layout.setContentsMargins(22, 20, 22, 20)
        dlg_layout.setSpacing(12)
        dlg_layout.addWidget(label("Production Pipeline", "PageTitle"))
        self.pipeline_project_path = QLineEdit()
        self.pipeline_project_path.setReadOnly(True)
        self.pipeline_project_path.setPlaceholderText("No active project")
        dlg_layout.addWidget(self.pipeline_project_path)
        controls = QHBoxLayout()
        self.pipeline_start_button = QPushButton("Start Production Pipeline")
        self.pipeline_start_button.setObjectName("Primary")
        self.pipeline_start_button.clicked.connect(self.start_pipeline)
        self.pipeline_cancel_button = QPushButton("Cancel")
        self.pipeline_cancel_button.setEnabled(False)
        self.pipeline_cancel_button.clicked.connect(self.cancel_pipeline)
        controls.addWidget(self.pipeline_start_button)
        controls.addWidget(self.pipeline_cancel_button)
        self.pipeline_overall_status = label("Ready · Select a queued project", "Muted")
        controls.addWidget(self.pipeline_overall_status, 1)
        dlg_layout.addLayout(controls)
        self.pipeline_progress = QProgressBar()
        self.pipeline_progress.setRange(0, 100)
        self.pipeline_progress.setValue(0)
        dlg_layout.addWidget(self.pipeline_progress)

        self.pipeline_stage_labels = {}
        stages = [
            ("Project Scanner", "Discover and sequentially rename project images"),
            ("Ratio Studio", "Process renamed images into the selected ratio output"),
            ("Voice Generation", "Generate narration with the selected Edge TTS voice"),
            ("Groq Transcription", "Transcribe narration only · no scene analysis"),
            ("Clip Extraction", "Extract source clips · show the actual failure reason"),
            ("Stage 07 – Random Media Assembly & Rendering", "Random images (2–5s) and video clips (maximum 3s), narration audio, no captions"),
        ]
        for index, (name, desc) in enumerate(stages, 1):
            card, card_layout = panel()
            row = QHBoxLayout()
            number = label(f"{index:02d}")
            number.setStyleSheet("color:#6EA2FF;font-weight:700;font-size:14pt;")
            row.addWidget(number)
            row.addWidget(label(name, "SectionTitle"))
            row.addStretch()
            status = label("Waiting", "Muted")
            row.addWidget(status)
            card_layout.addLayout(row)
            card_layout.addWidget(label(desc, "Muted"))
            dlg_layout.addWidget(card)
            self.pipeline_stage_labels[name] = status
        workers_panel, workers_layout = panel("Worker activity")
        self.pipeline_worker_activity = label(
            "Stages 01–03 prepare manually supplied project images; Stage 04 creates narration; Stage 05 transcribes only; Stage 06 extracts clips; Stage 07 assembles and renders without captions.", "Muted")
        self.pipeline_worker_activity.setWordWrap(True)
        workers_layout.addWidget(self.pipeline_worker_activity)
        dlg_layout.addWidget(workers_panel)
        close = QPushButton("Close")
        close.clicked.connect(self.pipeline_dialog.hide)
        dlg_layout.addWidget(close, alignment=Qt.AlignRight)
        return page

    def retry_failed_transcripts(self):
        thread = getattr(self, "transcript_recovery_thread", None)
        if getattr(self, "transcript_recovery_starting", False) or (thread is not None and thread.isRunning()):
            return
        row = self.queue_table.currentRow() if hasattr(self, "queue_table") else -1
        if 0 <= row < len(getattr(self, "queue_jobs", [])):
            project = Path(self.queue_jobs[row]["folder"]).expanduser().resolve()
        else:
            context = getattr(self, "project_context", None)
            active_root = getattr(context, "root", None) if context is not None else None
            selected_path = self.pipeline_project_path.text().strip() if hasattr(self, "pipeline_project_path") else ""
            project = Path(active_root or selected_path).expanduser().resolve() if (active_root or selected_path) else None
        if project is None or not project.is_dir():
            QMessageBox.information(self, "Project required", "Select a saved HyperFame project first.")
            return
        manifest = project / "Narration" / "narration_sections.json"
        if not manifest.is_file():
            QMessageBox.information(
                self, "Sectioned narration not found",
                "This project has no sectioned narration manifest. Run the production pipeline first."
            )
            return
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            sections = data.get("sections", [])
            if not isinstance(sections, list) or not sections:
                raise ValueError("The narration manifest contains no sections.")
        except Exception as exc:
            QMessageBox.warning(self, "Invalid narration manifest", str(exc))
            return

        api_key = load_groq_key()
        if not api_key:
            self.open_groq_settings()
            api_key = load_groq_key()
        if not api_key:
            return
        try:
            from .engines.groq_transcriber import DEFAULT_GROQ_MODEL
            config_path = project / "project.json"
            config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
            model = str(config.get("transcription_model") or DEFAULT_GROQ_MODEL)
            language = str(config.get("language") or "en")
        except Exception:
            model, language = "whisper-large-v3-turbo", "en"

        self.retry_transcripts_button.setEnabled(False)
        self.cancel_transcript_retry_button.setEnabled(True)
        self.transcript_recovery_progress.setValue(0)
        self.transcript_recovery_status.setText(f"Starting transcript recovery · {project.name}")
        self.transcript_recovery_starting = True
        self.transcript_recovery_thread = QThread(self)
        self.transcript_recovery_worker = TranscriptRecoveryWorker(project, api_key, model, language)
        self.transcript_recovery_worker.moveToThread(self.transcript_recovery_thread)
        self.transcript_recovery_thread.started.connect(self.transcript_recovery_worker.run)
        self.transcript_recovery_worker.progress.connect(self.on_transcript_recovery_progress)
        self.transcript_recovery_worker.finished.connect(self.on_transcript_recovery_finished)
        self.transcript_recovery_worker.failed.connect(self.on_transcript_recovery_failed)
        self.transcript_recovery_worker.finished.connect(self.transcript_recovery_thread.quit)
        self.transcript_recovery_worker.failed.connect(self.transcript_recovery_thread.quit)
        self.transcript_recovery_thread.finished.connect(self.transcript_recovery_worker.deleteLater)
        self.transcript_recovery_thread.finished.connect(self._clear_transcript_recovery_refs)
        self.transcript_recovery_thread.finished.connect(self.transcript_recovery_thread.deleteLater)
        QTimer.singleShot(0, self.transcript_recovery_thread.start)

    def _clear_transcript_recovery_refs(self):
        self.transcript_recovery_starting = False
        self.transcript_recovery_thread = None
        self.transcript_recovery_worker = None

    def cancel_transcript_recovery(self):
        worker = getattr(self, "transcript_recovery_worker", None)
        if worker is not None:
            worker.cancel()
            self.cancel_transcript_retry_button.setEnabled(False)
            self.transcript_recovery_status.setText("Cancellation requested · waiting for the current Groq request to finish.")

    def on_transcript_recovery_progress(self, event):
        if not isinstance(event, dict):
            return
        done, total = event.get("done"), event.get("total")
        if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0:
            self.transcript_recovery_progress.setValue(max(0, min(99, int(done * 100 / total))))
        message = event.get("message") or f"{event.get('stage', 'Transcription')} · {event.get('status', 'processing')}"
        self.transcript_recovery_status.setText(str(message))

    def on_transcript_recovery_finished(self, result):
        summary = result.get("transcription_summary", {}) if isinstance(result, dict) else {}
        completed = int(summary.get("completed", 0))
        total = int(summary.get("total_sections", 0))
        failed = int(summary.get("failed", 0))
        self.transcript_recovery_progress.setValue(100 if not failed else int(completed * 100 / max(1, total)))
        self.transcript_recovery_status.setText(
            f"Transcript recovery finished · {completed}/{total} sections ready · {failed} failed."
        )
        self.retry_transcripts_button.setEnabled(True)
        self.cancel_transcript_retry_button.setEnabled(False)

    def on_transcript_recovery_failed(self, error):
        diagnostic_event("groq", "%s", error, level=40)
        cancelled = "cancel" in str(error).casefold()
        self.transcript_recovery_status.setText(
            "Transcript recovery cancelled." if cancelled else "Transcript recovery failed · " + str(error)
        )
        self.retry_transcripts_button.setEnabled(True)
        self.cancel_transcript_retry_button.setEnabled(False)
        if not cancelled:
            QMessageBox.warning(self, "Transcript recovery failed", str(error))

    def add_queue_project(self):
        folder = QFileDialog.getExistingDirectory(self, "Add saved project to queue")
        if not folder:
            return
        config_path = Path(folder) / "project.json"
        if not config_path.is_file():
            QMessageBox.warning(self, "Invalid project", "The selected folder does not contain project.json.")
            return
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.critical(self, "Invalid project", str(exc))
            return
        if not self.enqueue_project(folder, config.get("project_name") or Path(folder).name):
            QMessageBox.information(self, "Already queued", "This project is already in the queue.")

    def refresh_queue_table(self):
        self.queue_table.setRowCount(len(self.queue_jobs))
        for row, job in enumerate(self.queue_jobs):
            for col, value in enumerate((job["name"], job["folder"], job["status"], job["progress"])):
                self.queue_table.setItem(row, col, QTableWidgetItem(str(value)))
        queued = sum(j["status"] == "Queued" for j in self.queue_jobs)
        running = sum(j["status"] == "Running" for j in self.queue_jobs)
        done = sum(j["status"] == "Completed" for j in self.queue_jobs)
        failed = sum(j["status"] == "Failed" for j in self.queue_jobs)
        self.queue_summary.setText(f"{len(self.queue_jobs)} jobs · {queued} queued · {running} running · {done} completed · {failed} failed")
        if hasattr(self, "overview_queue_label"):
            self.overview_queue_label.setText(
                f"{len(self.queue_jobs)} jobs queued/running · {done} completed · {failed} failed"
            )

    def remove_queue_project(self):
        row = self.queue_table.currentRow()
        if row < 0 or row >= len(self.queue_jobs):
            return
        if self.queue_jobs[row]["status"] == "Running":
            QMessageBox.warning(self, "Job running", "Cancel the active pipeline before removing this job.")
            return
        self.queue_jobs.pop(row)
        self.refresh_queue_table()

    def start_queue(self):
        if getattr(self, "queue_running", False):
            return
        row = self.queue_table.currentRow()
        if row >= 0 and row < len(self.queue_jobs) and self.queue_jobs[row]["status"] == "Queued":
            self.queue_next_index = row
        else:
            self.queue_next_index = next((i for i, j in enumerate(self.queue_jobs) if j["status"] == "Queued"), None)
        if self.queue_next_index is None:
            QMessageBox.information(self, "Queue empty", "There are no queued jobs to run.")
            return
        self.queue_running = True
        self.run_next_queue_job()

    def run_next_queue_job(self):
        if self.queue_next_index is None:
            self.queue_running = False
            self.queue_start_button.setEnabled(True)
            self.refresh_queue_table()
            return
        index = self.queue_next_index
        while index < len(self.queue_jobs) and self.queue_jobs[index]["status"] != "Queued":
            index += 1
        if index >= len(self.queue_jobs):
            self.queue_running = False
            self.queue_start_button.setEnabled(True)
            self.refresh_queue_table()
            return
        self.queue_next_index = index
        self.active_queue_index = index
        job = self.queue_jobs[index]
        job["status"] = "Running"
        self.pipeline_project_path.setText(job["folder"])
        self.refresh_queue_table()
        self.open_pipeline_dialog()
        self.start_pipeline()

    def open_pipeline_dialog(self):
        self.pipeline_dialog.show()
        self.pipeline_dialog.raise_()
        self.pipeline_dialog.activateWindow()

    def choose_pipeline_project(self):
        self.add_queue_project()

    def start_pipeline(self):
        project = self.pipeline_project_path.text().strip()
        if not project or not Path(project).is_dir():
            QMessageBox.warning(self, "Project folder required", "Choose the project folder that contains project.json.")
            return
        config_path = Path(project) / "project.json"
        if not config_path.is_file():
            QMessageBox.warning(self, "Project not saved", "Save Project Setup before starting the pipeline.")
            return
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.critical(self, "Invalid project", str(exc))
            return
        if not str(config.get("script", "")).strip():
            QMessageBox.warning(self, "Script required", "Add a video script and save the project setup first.")
            return
        if not str(config.get("voice", "")).strip() or str(config.get("voice", "")).lower().startswith("select"):
            QMessageBox.warning(self, "Voice required", "Choose an Edge TTS voice and save the project setup first.")
            return
        if not load_groq_key():
            QMessageBox.warning(self, "Groq API key required", "Configure your Groq API key in Settings before running the pipeline.")
            return
        self.pipeline_progress.setValue(0)
        for status in self.pipeline_stage_labels.values():
            status.setText("Waiting")
            status.setStyleSheet("")
        self.pipeline_overall_status.setText("Starting production pipeline...")
        self.current_pipeline_stage = None
        self.pipeline_start_button.setEnabled(False)
        self.pipeline_cancel_button.setEnabled(True)
        self.pipeline_thread = QThread(self)
        self.pipeline_worker = PipelineWorker(
            project, load_groq_key(), int(self.settings_data.get("parallel_workers", 3)),
            int(self.settings_data.get("clip_selection_percentage", 60))
        )
        self.pipeline_worker.moveToThread(self.pipeline_thread)
        self.pipeline_thread.started.connect(self.pipeline_worker.run)
        self.pipeline_worker.progress.connect(self.on_pipeline_progress)
        self.pipeline_worker.finished.connect(self.on_pipeline_finished)
        self.pipeline_worker.failed.connect(self.on_pipeline_failed)
        self.pipeline_worker.finished.connect(self.pipeline_thread.quit)
        self.pipeline_worker.failed.connect(self.pipeline_thread.quit)
        self.pipeline_thread.finished.connect(self.pipeline_worker.deleteLater)
        self.pipeline_thread.finished.connect(self.pipeline_thread.deleteLater)
        self.pipeline_thread.start()

    def cancel_pipeline(self):
        if hasattr(self, "pipeline_worker"):
            self.pipeline_worker.cancel()
            self.pipeline_overall_status.setText("Cancellation requested...")
            self.pipeline_cancel_button.setEnabled(False)

    def on_pipeline_progress(self, event):
        stage = str(event.get("stage", "Pipeline"))
        self.current_pipeline_stage = stage
        status = str(event.get("status", "Running")).replace("_", " ").title()
        label_widget = self.pipeline_stage_labels.get(stage)
        if label_widget:
            label_widget.setText(status)
            label_widget.setStyleSheet("color:#71D6A0;" if status in ("Completed", "Already Downloaded", "Skipped") else "color:#6EA2FF;")
        done, total = event.get("done"), event.get("total")
        if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0:
            self.pipeline_progress.setRange(0, 100)
            self.pipeline_progress.setValue(max(0, min(99, int(done * 100 / total))))
        if stage in ("Clip Extraction", "Media JSON"):
            detail = event.get('error') or event.get('message') or event.get('title') or event.get('status') or 'Processing YouTube clips'
            self.pipeline_worker_activity.setText(f"Clip extraction · {detail}")
        self.pipeline_overall_status.setText(f"{stage} · {status}")
        if hasattr(self, "active_queue_index") and self.active_queue_index < len(self.queue_jobs):
            if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0:
                self.queue_jobs[self.active_queue_index]["progress"] = f"{int(done * 100 / total)}%"
            self.refresh_queue_table()

    def on_pipeline_finished(self, result):
        self.pipeline_start_button.setEnabled(True)
        self.pipeline_cancel_button.setEnabled(False)
        self.pipeline_progress.setRange(0, 100)
        self.pipeline_progress.setValue(100)
        for stage, status in self.pipeline_stage_labels.items():
            if status.text() not in ("Skipped", "Completed", "Already Downloaded"):
                status.setText("Completed")
                status.setStyleSheet("color:#71D6A0;")
        render = result.get("timeline_and_render") or {}
        preview_file = Path(render.get("output_file", ""))
        if not preview_file.is_file():
            self.on_pipeline_failed(f"Preview render was not created: {preview_file}")
            return
        project_root = preview_file.parent.parent
        final_file = unique_storage_path(
            f"{safe_storage_name(project_root.name)}-ffmpeg.mp4"
        )
        self.pipeline_overall_status.setText("Preview ready · waiting for export confirmation")
        clip_report = result.get("clip_extraction") or {}
        failures = clip_report.get("failures") or []
        if failures:
            details = " | ".join(str(item.get("reason") or item) for item in failures[:3])
            self.pipeline_worker_activity.setText("Preview ready; some source clips failed: " + details)
        else:
            self.pipeline_worker_activity.setText("Review the complete video before confirming export. Captions and subtitles are disabled.")

        def completed(accepted, exported_path=None):
            if hasattr(self, "active_queue_index") and self.active_queue_index < len(self.queue_jobs):
                job = self.queue_jobs[self.active_queue_index]
                job["status"] = "Completed" if accepted else "Cancelled"
                job["progress"] = "100%" if accepted else "Preview cancelled"
                self.refresh_queue_table()
                self.queue_next_index = self.active_queue_index + 1
                self.run_next_queue_job()
            elif accepted:
                QMessageBox.information(self, "Production complete", f"Final MP4 exported successfully:\n{exported_path}")
            else:
                self.pipeline_overall_status.setText("Preview closed · export cancelled")

        self.open_export_preview(render, preview_file, final_file, completed)

    def on_pipeline_failed(self, error):
        diagnostic_event("ffmpeg.pipeline", "%s", error, level=40)
        self.pipeline_start_button.setEnabled(True)
        self.pipeline_cancel_button.setEnabled(False)
        failed_label = self.pipeline_stage_labels.get(getattr(self, "current_pipeline_stage", None))
        if failed_label:
            failed_label.setText("Failed / Cancelled")
            failed_label.setStyleSheet("color:#E6B566;")
        self.pipeline_overall_status.setText("Pipeline failed or was cancelled · See error details")
        if hasattr(self, "active_queue_index") and self.active_queue_index < len(self.queue_jobs):
            self.queue_jobs[self.active_queue_index]["status"] = "Failed"
            self.refresh_queue_table()
            self.queue_next_index = self.active_queue_index + 1
            self.run_next_queue_job()
        else:
            QMessageBox.critical(self, "Pipeline failed", error)

    def make_timeline(self):
        # Direct render row: shared project and live status on the left,
        # the existing export action aligned on the right.
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        details = QVBoxLayout()
        details.setSpacing(4)
        self.render_project_path = QLineEdit()
        self.render_project_path.setReadOnly(True)
        self.render_project_path.setMinimumHeight(34)
        self.render_project_path.setPlaceholderText("No active HyperFame project")
        self.render_project_path.setToolTip("Shared active project folder")
        details.addWidget(self.render_project_path)
        self.render_status = label("Ready to export", "Muted")
        self.render_status.setWordWrap(True)
        details.addWidget(self.render_status)
        metrics_row = QHBoxLayout()
        self.render_metrics = label("FPS —  ·  Speed —  ·  Elapsed —  ·  Remaining —", "Muted")
        self.render_metrics.setWordWrap(True)
        metrics_row.addWidget(self.render_metrics, 1)
        self.render_progress = QProgressBar()
        self.render_progress.setRange(0, 100)
        self.render_progress.setValue(0)
        self.render_progress.setMaximumWidth(180)
        metrics_row.addWidget(self.render_progress, 1)
        details.addLayout(metrics_row)
        self.render_output_label = label("Output: Desktop / HyperFame / Zip and Project Folder", "Muted")
        self.render_output_label.setWordWrap(True)
        details.addWidget(self.render_output_label)
        lay.addLayout(details, 1)
        self.render_button = QPushButton("Export Video")
        self.render_button.setObjectName("Primary")
        self.render_button.setFixedWidth(160)
        self.render_button.setMinimumHeight(34)
        self.render_button.clicked.connect(self.start_render)
        lay.addWidget(self.render_button)
        return page

    def choose_render_project(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose project folder", self.render_project_path.text().strip())
        if folder:
            self.render_project_path.setText(folder)

    def start_render(self):
        project = self.render_project_path.text().strip()
        if not project or not Path(project).is_dir():
            QMessageBox.warning(self, "Project folder required", "Choose a valid project folder first.")
            return
        current_thread = getattr(self, "render_thread", None)
        if current_thread is not None and current_thread.isRunning():
            self.render_status.setText("An export is already running.")
            return

        project_root = Path(project).expanduser().resolve()
        final_file = unique_storage_path(
            f"{safe_storage_name(project_root.name)}-ffmpeg.mp4"
        )
        self.render_output_path = str(final_file)
        self.render_button.setEnabled(False)
        self.render_progress.setRange(0, 100)
        self.render_progress.setValue(0)
        self.render_progress.setFormat("%p%")
        self.render_metrics.setText("FPS —  ·  Speed —  ·  Elapsed —  ·  Remaining —")
        self.render_status.setText("Starting FFmpeg export...")
        self.render_output_label.setText("Output: " + str(final_file))

        self.render_thread = QThread(self)
        self.render_worker = RenderWorker(str(project_root), False, str(final_file))
        self.render_worker.moveToThread(self.render_thread)
        self.render_thread.started.connect(self.render_worker.run)
        self.render_worker.progress.connect(self.on_render_progress, Qt.ConnectionType.QueuedConnection)
        self.render_worker.finished.connect(self.on_render_finished, Qt.ConnectionType.QueuedConnection)
        self.render_worker.failed.connect(self.on_render_failed, Qt.ConnectionType.QueuedConnection)
        self.render_worker.finished.connect(self.render_thread.quit)
        self.render_worker.failed.connect(self.render_thread.quit)
        # Delete the worker in its own thread; clear the GUI references only
        # after the thread has stopped so a later export cannot touch a stale QThread.
        self.render_worker.finished.connect(self.render_worker.deleteLater)
        self.render_worker.failed.connect(self.render_worker.deleteLater)
        self.render_thread.finished.connect(self._clear_render_thread_refs)
        self.render_thread.finished.connect(self.render_thread.deleteLater)
        self.renderJobStarted.emit(str(project_root), str(final_file), self.render_worker.is_native)
        self.render_thread.start()

    @Slot()
    def _clear_render_thread_refs(self):
        self.render_worker = None
        self.render_thread = None
        self.render_button.setEnabled(True)

    def _show_nonblocking_notice(self, title, message, icon=QMessageBox.Information):
        # The controller is embedded and hidden inside AIStudioHost. Parent the
        # notice to the visible application window and never run a nested modal
        # event loop from a render-completion signal handler.
        parent = self.parentWidget()
        dialog_parent = parent.window() if parent is not None else self
        dialog = QMessageBox(dialog_parent)
        dialog.setIcon(icon)
        dialog.setWindowTitle(title)
        dialog.setText(message)
        dialog.setStandardButtons(QMessageBox.StandardButton.Ok)
        dialog.setWindowModality(Qt.WindowModality.NonModal)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialogs = getattr(self, "_nonblocking_notice_dialogs", None)
        if dialogs is None:
            dialogs = []
            self._nonblocking_notice_dialogs = dialogs
        dialogs.append(dialog)
        dialog.finished.connect(
            lambda _result, current=dialog: self._release_nonblocking_notice(current)
        )
        dialog.show()

    def _release_nonblocking_notice(self, dialog):
        dialogs = getattr(self, "_nonblocking_notice_dialogs", [])
        self._nonblocking_notice_dialogs = [item for item in dialogs if item is not dialog]

    @Slot(dict)
    def on_render_progress(self, event):
        self.renderJobProgress.emit(event)
        stage = str(event.get("stage", "Rendering"))
        self.render_status.setText(stage)
        done, total = event.get("done"), event.get("total")
        if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0:
            percent = max(0.0, min(99.0, float(done) * 100.0 / float(total)))
            self.render_progress.setRange(0, 1000)
            self.render_progress.setValue(max(0, min(1000, int(round(percent * 10)))))
            self.render_progress.setFormat(f"{percent:.1f}%")
        fps = event.get("fps")
        speed = event.get("speed") or "—"
        frame = event.get("frame")
        elapsed = event.get("elapsed_seconds")
        remaining = event.get("remaining_seconds")
        def clock(value):
            if not isinstance(value, (int, float)) or value < 0:
                return "—"
            seconds = int(value)
            hours, remainder = divmod(seconds, 3600)
            minutes, seconds = divmod(remainder, 60)
            return f"{hours:d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"
        fps_text = f"{float(fps):.1f}" if isinstance(fps, (int, float)) and fps > 0 else "—"
        frame_text = f"  ·  Frame {int(frame):,}" if isinstance(frame, (int, float)) else ""
        self.render_metrics.setText(
            f"FPS {fps_text}  ·  Speed {speed}  ·  Elapsed {clock(elapsed)}  ·  "
            f"Remaining {clock(remaining) if remaining is not None else 'Estimating…'}{frame_text}"
        )

    @Slot(dict)
    def on_render_finished(self, result):
        # No project reload, media scan, filesystem I/O or modal dialog here.
        # RenderWorker has already verified the MP4 and returned its metadata.
        self.renderJobSucceeded.emit(result)
        self.render_progress.setRange(0, 100)
        self.render_progress.setValue(100)
        self.render_progress.setFormat("%p%")
        self.render_output_path = result["output_file"]
        self.render_output_label.setText("Output: " + self.render_output_path)
        self.render_status.setText("Export completed")
        if not getattr(self, "_render_queue_managed", False):
            duration = float(result.get("duration_seconds") or 0)
            resolution = str(result.get("resolution") or "Unknown")
            size_mb = int(result.get("size_bytes") or 0) / (1024 * 1024)
            self._show_nonblocking_notice(
                "Video exported",
                f"Final MP4 saved:\n{self.render_output_path}\n\n"
                f"Duration: {duration:.1f} seconds\n"
                f"Resolution: {resolution}\n"
                f"File size: {size_mb:.1f} MB",
                QMessageBox.Icon.Information,
            )

    def open_export_preview(self, result, preview_file, final_file, completion=None):
        preview_file = Path(preview_file)
        final_file = Path(final_file)
        dialog = QDialog(self)
        dialog.setWindowTitle("Preview before export")
        dialog.resize(980, 640)
        layout = QVBoxLayout(dialog)
        video = QVideoWidget()
        video.setMinimumSize(850, 470)
        layout.addWidget(video, 1)
        controls = QHBoxLayout()
        player = QMediaPlayer(dialog)
        audio = QAudioOutput(dialog)
        player.setAudioOutput(audio)
        player.setVideoOutput(video)
        player.setSource(QUrl.fromLocalFile(str(preview_file.resolve())))
        play = QPushButton("Play")
        play.clicked.connect(lambda: player.play() if player.playbackState() != QMediaPlayer.PlayingState else player.pause())
        controls.addWidget(play)
        player.playbackStateChanged.connect(lambda state: play.setText("Pause" if state == QMediaPlayer.PlayingState else "Play"))
        controls.addStretch()
        cancel = QPushButton("Close · Don't Export")
        confirm = QPushButton("Confirm & Export MP4")
        confirm.setObjectName("Primary")
        controls.addWidget(cancel); controls.addWidget(confirm)
        layout.addLayout(controls)
        info = label("Review the complete video. The final MP4 is saved only after you confirm.", "Muted")
        layout.addWidget(info)
        player.errorOccurred.connect(lambda _error, message: info.setText("Preview playback error: " + str(message)))

        outcome = {"accepted": False, "path": None}
        def discard():
            player.stop()
            dialog.reject()
        def accept_export():
            try:
                player.stop()
                final_file.parent.mkdir(parents=True, exist_ok=True)
                if final_file.exists():
                    raise FileExistsError(f"Refusing to overwrite existing export: {final_file}")
                preview_file.replace(final_file)
                manifest = preview_file.parent / "render_manifest.json"
                if manifest.is_file():
                    data = json.loads(manifest.read_text(encoding="utf-8"))
                    data["output_file"] = str(final_file)
                    manifest.write_text(json.dumps(data, indent=2), encoding="utf-8")
                result["output_file"] = str(final_file)
                outcome["accepted"] = True
                outcome["path"] = str(final_file)
                dialog.accept()
            except Exception as exc:
                QMessageBox.critical(dialog, "Export failed", str(exc))
        cancel.clicked.connect(discard)
        confirm.clicked.connect(accept_export)
        def cleanup_preview(code):
            player.stop()
            if code != QDialog.Accepted:
                try: preview_file.unlink(missing_ok=True)
                except Exception: pass
            if completion:
                completion(outcome["accepted"], outcome["path"])
        dialog.finished.connect(cleanup_preview)
        self.render_status.setText("Preview ready · waiting for export confirmation") if hasattr(self, "render_status") else None
        dialog.exec()

    @Slot(str)
    def on_render_failed(self, error):
        self.renderJobFailed.emit(str(error))
        diagnostic_event("ffmpeg", "%s", error, level=40)
        self.render_progress.setRange(0, 100)
        self.render_progress.setValue(0)
        self.render_progress.setFormat("%p%")
        if "cancel" in str(error).casefold():
            self.render_status.setText("Render cancelled")
            self.render_metrics.setText("FPS —  ·  Speed —  ·  Elapsed —  ·  Remaining —")
            return
        self.render_status.setText("Export failed")
        if not getattr(self, "_render_queue_managed", False):
            self._show_nonblocking_notice(
                "Render failed", error, QMessageBox.Icon.Critical
            )

    def cancel_render(self):
        worker = getattr(self, "render_worker", None)
        if worker is not None and getattr(worker, "is_native", False):
            worker.cancel()

    def refresh_engine_status(self):
        from .services.diagnostics import get_engine_diagnostics
        workers = int(self.worker_count.currentData()) if hasattr(self, "worker_count") else int(self.settings_data.get("parallel_workers", 3))
        diagnostics = get_engine_diagnostics(load_groq_key(), workers)
        for item in diagnostics:
            status_label = self.engine_status_labels.get(item["name"])
            detail_label = self.engine_detail_labels.get(item["name"])
            if status_label:
                status_label.setText(("●  " if item["ok"] else "○  ") + item["status"])
                status_label.setStyleSheet("color:#71D6A0;" if item["ok"] else "color:#E6B566;")
            if detail_label:
                detail_label.setText(item["detail"])
                detail_label.setToolTip(item["detail"])

    def save_worker_setting(self, value):
        self.settings_data["parallel_workers"] = int(value)
        save_settings(self.settings_data)
        self.refresh_engine_status()

    def save_clip_selection_setting(self, value):
        self.settings_data["clip_selection_percentage"] = int(value)
        save_settings(self.settings_data)

    def save_groq_key_from_settings(self):
        value = self.groq_api_key_input.text().strip()
        if not value:
            QMessageBox.warning(self, "API key required", "Enter your Groq API key before saving.")
            return
        try:
            save_groq_key(value)
            self.refresh_engine_status()
            QMessageBox.information(self, "Saved", "Groq API key was encrypted and saved successfully.")
        except Exception as exc:
            QMessageBox.critical(self, "Could not save key", str(exc))

    def remove_groq_key_from_settings(self):
        answer = QMessageBox.question(
            self, "Remove Groq key",
            "Remove the saved Groq API key from this computer?",
        )
        if answer == QMessageBox.Yes:
            try:
                save_groq_key("")
                self.groq_api_key_input.clear()
                self.refresh_engine_status()
                QMessageBox.information(self, "Removed", "Saved Groq API key removed.")
            except Exception as exc:
                QMessageBox.critical(self, "Could not remove key", str(exc))

    def make_settings(self):
        page, lay = self.page_shell("Settings", "Application preferences and live engine checks.")

        # Compact application information: retain the original card-based layout.
        app_panel, app_layout = panel("Application")
        info_row = QHBoxLayout()
        info_left = QVBoxLayout()
        info_left.setSpacing(3)
        info_left.addWidget(label("Application mode", "Muted"))
        info_left.addWidget(label("Local desktop application · production engines integrated"))
        info_right = QVBoxLayout()
        info_right.setSpacing(3)
        info_right.addWidget(label("Project configuration", "Muted"))
        info_right.addWidget(label("Saved as project.json inside each project folder"))
        info_row.addLayout(info_left, 1)
        info_row.addLayout(info_right, 1)
        app_layout.addLayout(info_row)
        lay.addWidget(app_panel)

        status_panel, status_layout = panel("Engine integration status")
        self.engine_status_labels = {}
        self.engine_detail_labels = {}
        engine_names = [
            "Project Scanner", "Ratio Studio", "Edge TTS", "Groq API",
            "Parallel Workers", "JSON Timeline Builder", "FFmpeg Renderer"
        ]
        for index, name in enumerate(engine_names):
            row_widget = QWidget()
            row_widget.setStyleSheet("background: transparent;")
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(0, 2, 0, 2)
            row.setSpacing(12)
            name_label = label(name, "SectionTitle")
            name_label.setMinimumWidth(185)
            name_label.setMaximumWidth(205)
            detail = label("Checking...", "Muted")
            detail.setWordWrap(False)
            status = label("Checking...", "Muted")
            status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            status.setMinimumWidth(185)
            row.addWidget(name_label)
            row.addWidget(detail, 1)
            row.addWidget(status)
            status_layout.addWidget(row_widget)
            self.engine_status_labels[name] = status
            self.engine_detail_labels[name] = detail

        # Worker controls stay inside the status card instead of creating a tall extra card.
        controls = QHBoxLayout()
        controls.setContentsMargins(0, 6, 0, 0)
        controls.addWidget(label("Clip workers", "Muted"))
        self.worker_count = QComboBox()
        for count in range(1, 7):
            self.worker_count.addItem(f"{count} worker" + ("" if count == 1 else "s"), count)
        saved_workers = max(1, min(6, int(self.settings_data.get("parallel_workers", 3))))
        self.worker_count.setCurrentIndex(saved_workers - 1)
        self.worker_count.currentIndexChanged.connect(lambda _index: self.save_worker_setting(self.worker_count.currentData()))
        self.worker_count.setMaximumWidth(125)
        controls.addWidget(self.worker_count)
        controls.addWidget(label("Clip selection", "Muted"))
        self.clip_selection_percentage = QComboBox()
        for percentage in range(10, 101, 5):
            self.clip_selection_percentage.addItem(f"{percentage}%", percentage)
        saved_percentage = max(10, min(100, int(self.settings_data.get("clip_selection_percentage", 60))))
        self.clip_selection_percentage.setCurrentIndex((saved_percentage - 10) // 5)
        self.clip_selection_percentage.currentIndexChanged.connect(
            lambda _index: self.save_clip_selection_setting(self.clip_selection_percentage.currentData())
        )
        self.clip_selection_percentage.setMaximumWidth(100)
        controls.addWidget(self.clip_selection_percentage)
        controls.addWidget(label("Auto clip count from script length; percentage controls target coverage.", "Muted"), 1)
        refresh = QPushButton("Refresh checks")
        refresh.clicked.connect(self.refresh_engine_status)
        controls.addWidget(refresh)
        status_layout.addLayout(controls)
        status_layout.addWidget(label("Groq key storage uses Windows DPAPI. A saved key is not connection-tested until an API request succeeds.", "Muted"))
        lay.addWidget(status_panel)

        # Keep Groq configuration directly in General, beside the existing AI Studio controls.
        groq_panel, groq_layout = panel("Groq API")
        groq_layout.addWidget(label(
            "Configure the API key used for transcription and AI Video Studio services.",
            "Muted",
        ))
        key_row = QHBoxLayout()
        key_row.addWidget(label("API key", "Muted"))
        self.groq_api_key_input = QLineEdit()
        self.groq_api_key_input.setEchoMode(QLineEdit.Password)
        self.groq_api_key_input.setPlaceholderText("gsk_...")
        self.groq_api_key_input.setText(load_groq_key())
        key_row.addWidget(self.groq_api_key_input, 1)
        show_key = QCheckBox("Show")
        show_key.toggled.connect(
            lambda checked: self.groq_api_key_input.setEchoMode(
                QLineEdit.Normal if checked else QLineEdit.Password
            )
        )
        key_row.addWidget(show_key)
        save_key = QPushButton("Save API Key")
        save_key.setObjectName("Primary")
        save_key.clicked.connect(self.save_groq_key_from_settings)
        key_row.addWidget(save_key)
        remove_key = QPushButton("Remove")
        remove_key.clicked.connect(self.remove_groq_key_from_settings)
        key_row.addWidget(remove_key)
        groq_layout.addLayout(key_row)
        groq_layout.addWidget(label(
            "Encrypted with Windows DPAPI. The key is never stored in project.json.",
            "Muted",
        ))
        lay.addWidget(groq_panel)
        lay.addStretch()
        self.refresh_engine_status()
        return page


    def make_windows_mcp(self):
        # This page is embedded inside Settings > Automation Controls, so it
        # deliberately has no second page title or oversized outer margins.
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        local_panel, local_layout = panel("Local MCP server")
        local_layout.addWidget(label(
            "Run the HyperFame MCP server through Codex or another compatible "
            "STDIO host. HyperFame does not start it automatically.",
            "Muted"
        ))

        # Keep the established server identifier internal; no extra field is needed.
        self.mcp_server_name_input = QLineEdit("powershell", page)
        self.mcp_server_name_input.hide()
        config_path = Path.home() / ".codex" / "config.toml"
        self.mcp_config_path_label = label(f"Codex config: {config_path}", "Muted")
        self.mcp_config_path_label.hide()

        local_actions = QHBoxLayout()
        test = QPushButton("Test MCP server")
        test.clicked.connect(self._test_mcp_server)
        register = QPushButton("Register in Codex")
        register.setObjectName("Primary")
        register.clicked.connect(self._register_mcp_server)
        local_actions.addWidget(test)
        local_actions.addStretch(1)
        local_actions.addWidget(register)
        local_layout.addLayout(local_actions)

        self.mcp_server_status_label = label("Status: Not tested", "Muted")
        local_layout.addWidget(self.mcp_server_status_label)
        lay.addWidget(local_panel)

        log_panel, log_layout = panel("MCP activity")
        self.mcp_log = QTextEdit()
        self.mcp_log.setReadOnly(True)
        self.mcp_log.setMinimumHeight(90)
        self.mcp_log.setMaximumHeight(150)
        self.mcp_log.setFont(QFont("Consolas", 9))
        log_layout.addWidget(self.mcp_log)

        clear_log = QPushButton("Clear log")
        clear_log.clicked.connect(self.mcp_log.clear)
        log_actions = QHBoxLayout()
        log_actions.addStretch(1)
        log_actions.addWidget(clear_log)
        log_layout.addLayout(log_actions)
        lay.addWidget(log_panel)

        self._append_mcp_log("Local MCP controls ready. No server is auto-started.")
        return page

    def _append_mcp_log(self, message, *, persist=True):
        if persist:
            severity = 40 if str(message).startswith("FAIL:") or "process error:" in str(message).lower() else 20
            diagnostic_event("mcp", "%s", message, level=severity)
        if hasattr(self, "mcp_log"):
            self.mcp_log.append(str(message))

    def _save_mcp_settings(self):
        self.mcp_settings = {
            "tunnel_exe": self.tunnel_exe_input.text().strip(),
            "profile": self.tunnel_profile_input.text().strip() or "powershell-win",
            "remember_key": self.tunnel_remember_key.isChecked(),
        }
        self.settings_data["powershell_mcp"] = self.mcp_settings
        save_settings(self.settings_data)
        self._append_mcp_log("MCP settings saved. API key is not stored in settings.json.")

    def _detect_mcp_environment(self):
        from .services.powershell_mcp_control import detect_tunnel_client
        found = detect_tunnel_client()
        if found:
            self.tunnel_exe_input.setText(found)
            self._append_mcp_log(f"Detected tunnel client: {found}")
        else:
            self._append_mcp_log("Tunnel client was not found automatically. Use Browse to select tunnel-client.exe.")
        self._save_mcp_settings()

    def _browse_mcp_tunnel_exe(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select tunnel-client.exe", "", "Executable (*.exe);;All files (*)")
        if path:
            self.tunnel_exe_input.setText(path)
            self._save_mcp_settings()

    def _test_mcp_server(self):
        from .services.powershell_mcp_control import test_server_import
        self.mcp_server_status_label.setText("Status: Testing…")
        self._append_mcp_log("Testing combined HyperFame MCP: Windows automation plus native Headless tools…")
        ok, output = test_server_import(sys.executable, str(APP_DIR))
        if ok:
            self.mcp_server_status_label.setText("Status: Ready · native Headless tools loaded")
            self.mcp_server_status_label.setStyleSheet("color:#71D6A0;")
            self._append_mcp_log("PASS: Combined HyperFame MCP exposes Windows automation and native Headless tools.")
        else:
            self.mcp_server_status_label.setText("Status: Test failed · check dependencies")
            self.mcp_server_status_label.setStyleSheet("color:#E6B566;")
            diagnostic_event("mcp", "Combined MCP self-test failed", level=40)
            self._append_mcp_log("FAIL: " + (output or "No diagnostic output."), persist=False)
            QMessageBox.warning(self, "MCP server test failed", (output or "No diagnostic output.")[-4000:])

    def _register_mcp_server(self):
        from .services.powershell_mcp_control import register_codex_server, test_server_import
        name = self.mcp_server_name_input.text().strip()
        ok, output = test_server_import(sys.executable, str(APP_DIR))
        if not ok:
            QMessageBox.warning(self, "MCP server not ready", (output or "Install the application requirements first.")[-4000:])
            return
        try:
            config = register_codex_server(name, sys.executable, str(APP_DIR))
            self.mcp_config_path_label.setText(f"Codex config: {config}")
            self.mcp_server_status_label.setText(f"Status: Registered as '{name}' · restart Codex to load it")
            self.mcp_server_status_label.setStyleSheet("color:#71D6A0;")
            self._append_mcp_log(f"Registered combined local STDIO MCP server in {config}. Existing config backed up as .bak when applicable.")
            QMessageBox.information(self, "MCP registered", f"Combined HyperFame MCP was registered in:\n{config}\n\nRestart Codex to load the combined MCP server.")
        except Exception as exc:
            QMessageBox.critical(self, "Registration failed", str(exc))

    def _save_mcp_api_key(self):
        from .services.powershell_mcp_control import save_api_key_encrypted
        key = self.tunnel_api_key_input.text().strip()
        if not key:
            QMessageBox.information(self, "API key required", "Enter the Runtime API key first.")
            return
        if not self.tunnel_remember_key.isChecked():
            QMessageBox.warning(self, "Secure remembering disabled", "Enable the DPAPI checkbox before saving the key.")
            return
        try:
            save_api_key_encrypted(key)
            self.tunnel_api_key_input.clear()
            self.mcp_saved_key_label.setText("Encrypted DPAPI key found.")
            self._append_mcp_log("Runtime API key saved using Windows DPAPI. Plaintext was not written to settings or logs.")
        except Exception as exc:
            QMessageBox.critical(self, "Could not save API key", str(exc))

    def _forget_mcp_api_key(self):
        from .services.powershell_mcp_control import forget_saved_api_key, saved_api_key_exists
        if not saved_api_key_exists():
            self.mcp_saved_key_label.setText("No saved Runtime API key.")
            return
        answer = QMessageBox.question(self, "Forget saved key", "Delete the encrypted Runtime API key from this Windows account?")
        if answer != QMessageBox.Yes:
            return
        try:
            forget_saved_api_key()
            self.mcp_saved_key_label.setText("No saved Runtime API key.")
            self._append_mcp_log("Encrypted Runtime API key deleted at user request.")
        except Exception as exc:
            QMessageBox.critical(self, "Could not delete key", str(exc))

    def _runtime_mcp_key(self):
        from .services.powershell_mcp_control import resolve_runtime_api_key
        return resolve_runtime_api_key(self.tunnel_api_key_input.text(), self.tunnel_remember_key.isChecked())

    def _validate_mcp_tunnel(self):
        from .services.powershell_mcp_control import profile_path
        exe = Path(self.tunnel_exe_input.text().strip().strip('"'))
        if not exe.is_file():
            raise FileNotFoundError("Select a valid tunnel-client.exe file.")
        profile = self.tunnel_profile_input.text().strip()
        profile_file = profile_path(profile)
        if not profile_file.is_file():
            raise FileNotFoundError(f"Tunnel profile not found:\n{profile_file}\n\nCreate it first with tunnel-client init.")
        key = self._runtime_mcp_key()
        if not key:
            raise ValueError("Runtime API key is required. Enter it or save it securely first.")
        return exe, profile, key

    def _start_mcp_tunnel(self):
        if self.mcp_tunnel_process.state() != QProcess.NotRunning:
            return
        try:
            exe, profile, key = self._validate_mcp_tunnel()
            env = QProcessEnvironment.systemEnvironment()
            env.insert("CONTROL_PLANE_API_KEY", key)
            self.mcp_tunnel_process.setProcessEnvironment(env)
            self.mcp_tunnel_process.setWorkingDirectory(str(exe.parent))
            self.mcp_tunnel_process.setProgram(str(exe))
            self.mcp_tunnel_process.setArguments(["run", "--profile", profile])
            self._save_mcp_settings()
            self.tunnel_api_key_input.clear()
            key = ""
            self.mcp_tunnel_status_label.setText("Tunnel status: Starting…")
            self._append_mcp_log(f"Starting authenticated tunnel profile '{profile}'…")
            self.mcp_tunnel_process.start()
            self._refresh_mcp_controls()
        except Exception as exc:
            QMessageBox.warning(self, "Could not start tunnel", str(exc))

    def _on_mcp_tunnel_started(self):
        # Clear the key from the QProcess object's retained launch environment;
        # the already-started child keeps its inherited environment.
        self.mcp_tunnel_process.setProcessEnvironment(QProcessEnvironment.systemEnvironment())
        self.mcp_tunnel_status_label.setText("Tunnel status: Running")
        self.mcp_tunnel_status_label.setStyleSheet("color:#71D6A0;")
        self._append_mcp_log("Tunnel process started. Check readiness messages below.")
        self._refresh_mcp_controls()

    def _read_mcp_tunnel_output(self):
        data = bytes(self.mcp_tunnel_process.readAllStandardOutput()).decode("utf-8", errors="replace")
        for line in data.splitlines():
            self._append_mcp_log(line, persist=False)

    def _on_mcp_tunnel_finished(self, code, exit_status):
        self.mcp_tunnel_status_label.setText(f"Tunnel status: Stopped · exit {code}")
        self.mcp_tunnel_status_label.setStyleSheet("color:#E6B566;")
        self._append_mcp_log(f"Tunnel process exited with code {code}.")
        self._refresh_mcp_controls()

    def _on_mcp_tunnel_error(self, error):
        self.mcp_tunnel_process.setProcessEnvironment(QProcessEnvironment.systemEnvironment())
        if self.mcp_tunnel_process.state() == QProcess.NotRunning:
            self.mcp_tunnel_status_label.setText("Tunnel status: Could not start")
            self.mcp_tunnel_status_label.setStyleSheet("color:#E6B566;")
            self._append_mcp_log("Tunnel process error: " + self.mcp_tunnel_process.errorString())
            self._refresh_mcp_controls()

    def _stop_mcp_tunnel(self):
        if self.mcp_tunnel_process.state() == QProcess.NotRunning:
            return
        self.mcp_tunnel_status_label.setText("Tunnel status: Stopping…")
        self._append_mcp_log("Graceful tunnel stop requested.")
        self.mcp_tunnel_process.terminate()
        QTimer.singleShot(8000, self._force_stop_mcp_tunnel)
        self._refresh_mcp_controls()

    def _force_stop_mcp_tunnel(self):
        if self.mcp_tunnel_process.state() != QProcess.NotRunning:
            self._append_mcp_log("Graceful stop timed out; terminating tunnel process.")
            self.mcp_tunnel_process.kill()

    def _run_mcp_doctor(self):
        if self.mcp_tunnel_process.state() != QProcess.NotRunning:
            QMessageBox.information(self, "Tunnel running", "Stop the tunnel before running Doctor.")
            return
        if self.mcp_doctor_process.state() != QProcess.NotRunning:
            return
        try:
            exe, profile, key = self._validate_mcp_tunnel()
            env = QProcessEnvironment.systemEnvironment()
            env.insert("CONTROL_PLANE_API_KEY", key)
            self.mcp_doctor_process.setProcessEnvironment(env)
            self.mcp_doctor_process.setWorkingDirectory(str(exe.parent))
            self.mcp_doctor_process.setProgram(str(exe))
            self.mcp_doctor_process.setArguments(["doctor", "--profile", profile, "--explain"])
            self.tunnel_api_key_input.clear()
            key = ""
            self._append_mcp_log("Running tunnel-client Doctor…")
            self.mcp_doctor_process.start()
            self._refresh_mcp_controls()
        except Exception as exc:
            QMessageBox.warning(self, "Doctor could not start", str(exc))

    def _on_mcp_doctor_started(self):
        self.mcp_doctor_process.setProcessEnvironment(QProcessEnvironment.systemEnvironment())

    def _read_mcp_doctor_output(self):
        data = bytes(self.mcp_doctor_process.readAllStandardOutput()).decode("utf-8", errors="replace")
        for line in data.splitlines():
            self._append_mcp_log("[doctor] " + line, persist=False)

    def _on_mcp_doctor_finished(self, code, exit_status):
        self.mcp_doctor_process.setProcessEnvironment(QProcessEnvironment.systemEnvironment())
        self._append_mcp_log(f"Doctor finished with exit code {code}.")
        if code == 0:
            self.mcp_tunnel_status_label.setText("Tunnel status: Doctor passed")
            self.mcp_tunnel_status_label.setStyleSheet("color:#71D6A0;")
        else:
            self.mcp_tunnel_status_label.setText(f"Tunnel status: Doctor failed · exit {code}")
            self.mcp_tunnel_status_label.setStyleSheet("color:#E6B566;")
        self._refresh_mcp_controls()

    def _on_mcp_doctor_error(self, error):
        self.mcp_doctor_process.setProcessEnvironment(QProcessEnvironment.systemEnvironment())
        self._append_mcp_log("Doctor process error: " + self.mcp_doctor_process.errorString())
        self.mcp_tunnel_status_label.setText("Tunnel status: Doctor could not start")
        self.mcp_tunnel_status_label.setStyleSheet("color:#E6B566;")
        self._refresh_mcp_controls()

    def _open_mcp_dashboard(self):
        from .services.powershell_mcp_control import DASHBOARD_URL
        from PySide6.QtGui import QDesktopServices
        if self.mcp_tunnel_process.state() == QProcess.NotRunning:
            QMessageBox.information(self, "Tunnel stopped", "Start the tunnel before opening its dashboard.")
            return
        QDesktopServices.openUrl(QUrl(DASHBOARD_URL))

    def _refresh_mcp_controls(self):
        if not hasattr(self, "mcp_start_tunnel_button"):
            return
        running = self.mcp_tunnel_process.state() != QProcess.NotRunning
        doctor_running = self.mcp_doctor_process.state() != QProcess.NotRunning
        self.mcp_start_tunnel_button.setEnabled(not running and not doctor_running)
        self.mcp_stop_tunnel_button.setEnabled(running)
        self.mcp_doctor_button.setEnabled(not running and not doctor_running)
        self.mcp_dashboard_button.setEnabled(running)

    def closeEvent(self, event):
        tunnel_running = self.mcp_tunnel_process.state() != QProcess.NotRunning
        doctor_running = self.mcp_doctor_process.state() != QProcess.NotRunning
        if tunnel_running:
            answer = QMessageBox.question(
                self, "Tunnel is running",
                "The authenticated MCP tunnel is still running. Stop it and close HyperFame Studio?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self.mcp_tunnel_process.terminate()
            if not self.mcp_tunnel_process.waitForFinished(5000):
                self.mcp_tunnel_process.kill()
                self.mcp_tunnel_process.waitForFinished(2000)
        if doctor_running:
            self.mcp_doctor_process.kill()
            self.mcp_doctor_process.waitForFinished(2000)
        event.accept()

    def open_groq_settings(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Groq API Settings")
        dialog.setMinimumWidth(470)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("Connect Groq", "SectionTitle"))
        layout.addWidget(label("Enter your Groq API key. It will be encrypted and saved on this Windows account.", "Muted"))
        form = QFormLayout()
        key_input = QLineEdit()
        key_input.setEchoMode(QLineEdit.Password)
        key_input.setPlaceholderText("gsk_...")
        key_input.setText(load_groq_key())
        form.addRow("API key", key_input)
        layout.addLayout(form)
        show_key = QCheckBox("Show API key")
        show_key.toggled.connect(lambda checked: key_input.setEchoMode(QLineEdit.Normal if checked else QLineEdit.Password))
        layout.addWidget(show_key)
        help_text = label("Get a key from console.groq.com. Your key is never written to project.json.", "Muted")
        layout.addWidget(help_text)
        buttons = QDialogButtonBox()
        save_button = buttons.addButton("Save API Key", QDialogButtonBox.AcceptRole)
        remove_button = buttons.addButton("Remove Key", QDialogButtonBox.DestructiveRole)
        cancel_button = buttons.addButton(QDialogButtonBox.Cancel)

        def save_key():
            value = key_input.text().strip()
            if not value:
                QMessageBox.warning(dialog, "API key required", "Paste your Groq API key, or use Remove Key to clear the saved key.")
                return
            try:
                save_groq_key(value)
                QMessageBox.information(dialog, "Saved", "Groq API key was encrypted and saved successfully.")
                dialog.accept()
            except Exception as exc:
                QMessageBox.critical(dialog, "Could not save key", str(exc))

        def remove_key():
            answer = QMessageBox.question(dialog, "Remove Groq key", "Remove the saved Groq API key from this computer?")
            if answer == QMessageBox.Yes:
                try:
                    save_groq_key("")
                    QMessageBox.information(dialog, "Removed", "Saved Groq API key removed.")
                    dialog.accept()
                except Exception as exc:
                    QMessageBox.critical(dialog, "Could not remove key", str(exc))

        save_button.clicked.connect(save_key)
        remove_button.clicked.connect(remove_key)
        cancel_button.clicked.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    font = QFont("Segoe UI", 10)
    app.setFont(font)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
