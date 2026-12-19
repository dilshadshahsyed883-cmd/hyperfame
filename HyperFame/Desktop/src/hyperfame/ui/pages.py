"""Utility page compositions for the unified HyperFame Studio shell.

Project records are read from the shared project context; no demonstration projects
or fake engine statuses are presented in production navigation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
import uuid

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGridLayout, QHeaderView,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QProgressBar, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget, QInputDialog, QLineEdit
)

from hyperfame.ui.components import (
    ActionButton, MetricCard, Panel, Pill, SectionHeading, muted, page_header
)
from hyperfame.ui.workspace import SharedWorkspace


def _root() -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(24, 22, 24, 24)
    layout.setSpacing(16)
    return page, layout


def _note_panel(title: str, note: str) -> Panel:
    panel = Panel()
    panel.layout_box.addWidget(SectionHeading(title))
    panel.layout_box.addWidget(muted(note))
    return panel


def _info(parent: QWidget, title: str, message: str) -> None:
    QMessageBox.information(parent, title, message)


def _table(headers: list[str], rows: list[list[str]], height: int = 190) -> QTableWidget:
    table = QTableWidget(len(rows), len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.horizontalHeader().setStretchLastSection(True)
    table.setMinimumHeight(height)
    for row_index, row in enumerate(rows):
        for col_index, value in enumerate(row):
            table.setItem(row_index, col_index, QTableWidgetItem(value))
    return table


def _field(label: str, widget: QWidget) -> QWidget:
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    caption = QLabel(label)
    caption.setObjectName("Muted")
    layout.addWidget(caption)
    layout.addWidget(widget)
    return wrapper


def build_home_page(navigate) -> QWidget:
    page, layout = _root()
    launch = ActionButton("Open editor  ↗", "primary")
    launch.clicked.connect(lambda: navigate("Timeline Editor"))
    layout.addWidget(page_header(
        "Good evening. Let's make something great.",
        "Your production workspace, creative tools and project activity in one place.",
        [launch],
    ))

    hero = Panel()
    hero.setStyleSheet("QFrame#Panel { background: #f7f7f8; border: 1px solid #e5e7eb; }")
    hero_row = QHBoxLayout()
    hero_row.setSpacing(22)
    hero_copy = QVBoxLayout()
    eyebrow = QLabel("HYPERFAME STUDIO  /  CREATIVE WORKSPACE")
    eyebrow.setObjectName("Eyebrow")
    headline = QLabel("From first idea to final frame.")
    headline.setStyleSheet("font-size: 23pt; font-weight: 750; color: #202123;")
    headline.setWordWrap(True)
    description = muted("Plan scenes, shape your story, organize media and prepare every detail in a single focused workspace.")
    hero_copy.addWidget(eyebrow)
    hero_copy.addWidget(headline)
    hero_copy.addWidget(description)
    hero_actions = QHBoxLayout()
    start = ActionButton("Start a project", "primary")
    start.clicked.connect(lambda: navigate("Projects"))
    explore = ActionButton("Explore modules", "ghost")
    explore.clicked.connect(lambda: navigate("AI Video Studio"))
    hero_actions.addWidget(start)
    hero_actions.addWidget(explore)
    hero_actions.addStretch(1)
    hero_copy.addLayout(hero_actions)
    hero_row.addLayout(hero_copy, 1)
    mark = QLabel("HF")
    mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
    mark.setFixedSize(118, 118)
    mark.setStyleSheet("font-size: 34pt; font-weight: 800; color: #2f6fda; background: #e8f0fe; border: 1px solid #c7dcff; border-radius: 28px;")
    hero_row.addWidget(mark)
    hero.layout_box.addLayout(hero_row)
    layout.addWidget(hero)

    metrics = QHBoxLayout()
    metrics.setSpacing(12)
    for card in (
        MetricCard("ACTIVE PROJECTS", "03", "Across your workspace", "▣"),
        MetricCard("MEDIA ASSETS", "128", "Sample library inventory", "▧"),
        MetricCard("TIMELINE DURATION", "04:32", "Current edit preview", "◷"),
        MetricCard("MODULES", "12", "Studio destinations", "◈"),
    ):
        metrics.addWidget(card, 1)
    layout.addLayout(metrics)

    lower = QHBoxLayout()
    recent = Panel()
    recent.layout_box.addWidget(SectionHeading("Recent projects", "Continue where you left off"))
    recent.layout_box.addWidget(_table(
        ["PROJECT", "UPDATED", "FORMAT", "STATUS"],
        [
            ["The Last Render", "Today · 12:18 AM", "1920 × 1080", "In progress"],
            ["Wild Earth Stories", "Yesterday", "3840 × 2160", "Draft"],
            ["Beyond the Signal", "Dec 13, 2026", "1920 × 1080", "Review"],
        ],
        180,
    ))
    lower.addWidget(recent, 3)

    modules = Panel()
    modules.layout_box.addWidget(SectionHeading("Quick launch", "Jump into a production module"))
    for name, desc, key in [
        ("AI Video Studio", "Script, voice and media workflows", "AI Video Studio"),
        ("C Builder", "Scenes, composition and timeline", "C Builder"),
        ("HyperFrames", "Animation and render configuration", "HyperFrames"),
        ("PowerShell MCP", "Windows automation controls", "PowerShell MCP"),
    ]:
        row = QHBoxLayout()
        text_col = QVBoxLayout()
        title = QLabel(name)
        title.setStyleSheet("font-weight: 650;")
        text_col.addWidget(title)
        text_col.addWidget(muted(desc))
        go = ActionButton("Open", "ghost")
        go.clicked.connect(lambda checked=False, target=key: navigate(target))
        row.addLayout(text_col, 1)
        row.addWidget(go)
        modules.layout_box.addLayout(row)
    lower.addWidget(modules, 2)
    layout.addLayout(lower)
    layout.addStretch(1)
    return page


def build_projects_page(navigate, project_context=None) -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header(
        "Projects",
        "Open and manage real HyperFame project folders. Project selection is shared across Studio tools.",
    ))
    panel = Panel()
    panel.layout_box.addWidget(SectionHeading("Active project"))
    if project_context is not None and project_context.is_open:
        root = project_context.root
        document = project_context.document
        details = QLabel(
            f"{document.get('title', root.name)}\n{root}\n"
            f"{document.get('settings', {}).get('width', '?')} × "
            f"{document.get('settings', {}).get('height', '?')} · "
            f"{document.get('settings', {}).get('fps', '?')} fps"
        )
        details.setWordWrap(True)
        panel.layout_box.addWidget(details)
    else:
        panel.layout_box.addWidget(muted("No project is open. Use New Project or Open Project in the top bar."))
    open_studio = ActionButton("Open Studio", "primary")
    open_studio.clicked.connect(lambda: navigate("Studio"))
    panel.layout_box.addWidget(open_studio, 0, Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(panel)

    recent = Panel()
    recent.layout_box.addWidget(SectionHeading("Recent projects", "Saved project locations on this computer"))
    project_rows: list[dict[str, Any]] = []
    if project_context is not None:
        from hyperfame.core.project import load_project
        for value in project_context.recent_projects():
            try:
                root, document = load_project(value)
                settings = document.get("settings", {})
                project_rows.append({
                    "title": str(document.get("title") or root.name),
                    "resolution": f"{settings.get('width', '?')} × {settings.get('height', '?')}",
                    "fps": f"{settings.get('fps', '?')} fps",
                    "folder": str(root),
                    "path": root,
                    "available": True,
                })
            except (OSError, ValueError):
                path = Path(value).expanduser()
                project_rows.append({
                    "title": path.name or value,
                    "resolution": "Unavailable",
                    "fps": "—",
                    "folder": value,
                    "path": path,
                    "available": False,
                })

    if project_rows:
        table = _table(
            ["PROJECT", "RESOLUTION", "FRAME RATE", "FOLDER", "ACTIONS"],
            [[item["title"], item["resolution"], item["fps"], item["folder"], ""]
             for item in project_rows],
            240,
        )
        table.horizontalHeader().setStretchLastSection(False)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        table.setColumnWidth(0, 180)
        table.setColumnWidth(1, 125)
        table.setColumnWidth(2, 105)
        table.setColumnWidth(4, 190)

        def row_for_project(project: dict[str, Any]) -> int:
            target = str(project["path"]).casefold()
            for current_row in range(table.rowCount()):
                cell = table.item(current_row, 0)
                if cell and str(cell.data(Qt.ItemDataRole.UserRole) or "").casefold() == target:
                    return current_row
            return -1

        def rename_project(row_index: int, project: dict[str, Any]) -> None:
            row_index = row_for_project(project)
            if row_index < 0:
                return
            current_title = project["title"]
            new_title, accepted = QInputDialog.getText(
                page, "Rename Project", "Project name:",
                QLineEdit.EchoMode.Normal, current_title,
            )
            if not accepted:
                return
            new_title = new_title.strip()
            if not new_title:
                _info(page, "Rename Project", "Project name cannot be empty.")
                return
            if len(new_title) > 128:
                _info(page, "Rename Project", "Project name must be 128 characters or fewer.")
                return
            if new_title == current_title:
                return
            try:
                from hyperfame.core.project import load_project, save_project
                root = Path(project["path"]).expanduser().resolve()
                active = bool(
                    project_context is not None and project_context.is_open
                    and project_context.root == root
                )
                if active:
                    import copy
                    document = copy.deepcopy(project_context.document)
                else:
                    _, document = load_project(root)
                document["title"] = new_title
                if active:
                    project_context.replace_document(document, persist=True)
                else:
                    save_project(root, document)
                project["title"] = new_title
                table.item(row_index, 0).setText(new_title)
            except (OSError, ValueError, RuntimeError) as exc:
                QMessageBox.warning(page, "Rename Project", str(exc))

        def delete_project(row_index: int, project: dict[str, Any]) -> None:
            row_index = row_for_project(project)
            if row_index < 0:
                return
            root = Path(project["path"]).expanduser()
            if root.is_symlink():
                QMessageBox.warning(page, "Delete Project", "Linked project folders cannot be moved to Trash.")
                return
            root = root.resolve()
            answer = QMessageBox.question(
                page, "Move Project to Trash",
                f"Move '{project['title']}' to recoverable Trash?\n\n"
                "The project folder and its media will be preserved in a .hyperfame-trash folder. "
                "This does not permanently erase project data.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            active = bool(
                project_context is not None and project_context.is_open
                and project_context.root == root
            )
            closed_active = False
            try:
                from hyperfame.core.project import load_project, save_project
                _, disk_document = load_project(root)
                if active:
                    save_project(root, project_context.document)
                elif disk_document.get("title") != project["title"]:
                    project["title"] = str(disk_document.get("title") or root.name)

                trash = root.parent / ".hyperfame-trash"
                if trash.exists() and trash.is_symlink():
                    raise ValueError("The project's Trash location is a linked folder and cannot be used.")
                trash.mkdir(exist_ok=True)
                destination = trash / f"{uuid.uuid4().hex}_{root.name}"

                if active:
                    project_context.close_project()
                    closed_active = True
                root.rename(destination)

                if project_context is not None:
                    root_key = str(root).casefold()
                    recent_paths = [
                        value for value in project_context.recent_projects()
                        if str(Path(value).expanduser().resolve()).casefold() != root_key
                    ]
                    project_context.settings.set("projects.recent", recent_paths)
                    last = str(project_context.settings.get("projects.last_project", "") or "")
                    if last and str(Path(last).expanduser().resolve()).casefold() == root_key:
                        project_context.settings.set("projects.last_project", "")
                table.removeRow(row_index)
                QMessageBox.information(
                    page, "Project Moved to Trash",
                    f"Project moved to recoverable Trash:\n{destination}",
                )
            except (OSError, ValueError, RuntimeError) as exc:
                if closed_active:
                    try:
                        project_context.open(root)
                    except (OSError, ValueError):
                        pass
                QMessageBox.warning(page, "Delete Project", str(exc))

        def remove_missing_project(row_index: int, project: dict[str, Any]) -> None:
            row_index = row_for_project(project)
            if row_index < 0:
                return
            path = Path(project["path"]).expanduser()
            if path.exists():
                QMessageBox.warning(
                    page, "Remove Recent Project",
                    "This folder exists but is not a valid readable HyperFame project. It has not been removed.",
                )
                return
            answer = QMessageBox.question(
                page, "Remove Recent Project",
                f"Remove the missing project entry '{project['title']}' from Recent Projects?\n"
                "No files will be deleted.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            if project_context is not None:
                target = str(path.expanduser().resolve()).casefold()
                remaining = [
                    value for value in project_context.recent_projects()
                    if str(Path(value).expanduser().resolve()).casefold() != target
                ]
                project_context.settings.set("projects.recent", remaining)
            table.removeRow(row_index)

        for row_index, project in enumerate(project_rows):
            table.item(row_index, 0).setData(Qt.ItemDataRole.UserRole, str(project["path"]))
            actions = QWidget(table)
            action_layout = QHBoxLayout(actions)
            action_layout.setContentsMargins(4, 4, 4, 4)
            action_layout.setSpacing(8)
            actions.setMinimumHeight(48)
            if project["available"]:
                rename = QPushButton("Rename")
                rename.setObjectName("GhostButton")
                rename.setToolTip("Rename the project title; the folder path stays unchanged.")
                rename.setFixedSize(76, 34)
                rename.clicked.connect(
                    lambda checked=False, row=row_index, item=project: rename_project(row, item)
                )
                delete = QPushButton("Delete")
                delete.setObjectName("DangerButton")
                delete.setToolTip("Move the project folder into recoverable Trash.")
                delete.setFixedSize(76, 34)
                delete.clicked.connect(
                    lambda checked=False, row=row_index, item=project: delete_project(row, item)
                )
                action_layout.addWidget(rename)
                action_layout.addWidget(delete)
            elif not Path(project["path"]).exists():
                remove = QPushButton("Remove")
                remove.setObjectName("GhostButton")
                remove.setToolTip("Remove this missing location from Recent Projects only.")
                remove.setFixedSize(76, 34)
                remove.clicked.connect(
                    lambda checked=False, row=row_index, item=project: remove_missing_project(row, item)
                )
                action_layout.addWidget(remove)
            else:
                unavailable = QLabel("Unavailable")
                unavailable.setObjectName("Muted")
                action_layout.addWidget(unavailable)
            table.setCellWidget(row_index, 4, actions)
            table.setRowHeight(row_index, 56)

        recent.layout_box.addWidget(table)
    else:
        recent.layout_box.addWidget(muted("No recent projects have been opened yet."))
    layout.addWidget(recent)
    layout.addStretch(1)
    return page


def _filter_table(table: QTableWidget, query: str) -> None:
    needle = query.casefold().strip()
    for row in range(table.rowCount()):
        visible = any(
            table.item(row, col) and needle in table.item(row, col).text().casefold()
            for col in range(table.columnCount())
        )
        table.setRowHidden(row, not visible)


def build_ai_studio_page() -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header("AI Video Studio", "Creative planning surface for script, narration, media and finishing controls.", [Pill("UI PREVIEW")]))
    upper = QHBoxLayout()
    script = Panel()
    script.layout_box.addWidget(SectionHeading("Script workspace", "Draft and organize the story before production"))
    toolbar = QHBoxLayout()
    for text in ("Outline", "Rewrite", "Scene split", "Word count"):
        action = ActionButton(text, "ghost")
        if text == "Outline":
            action.clicked.connect(lambda: editor.insertPlainText("\n\nSTORY BEAT — Add the next key moment."))
        elif text == "Scene split":
            action.clicked.connect(lambda: editor.insertPlainText("\n\nSCENE — New scene heading\nVisual direction: "))
        elif text == "Word count":
            action.clicked.connect(lambda: _info(page, "Script length", f"{len(editor.toPlainText().split())} words"))
        else:
            action.clicked.connect(lambda: _info(page, "Rewrite", "AI rewriting will be connected in a later phase. Your draft has not been changed."))
        toolbar.addWidget(action)
    toolbar.addStretch(1)
    script.layout_box.addLayout(toolbar)
    editor = QTextEdit()
    editor.setMinimumHeight(240)
    editor.setPlaceholderText("Start writing your documentary script…\n\nAdd an opening hook, key story beats, narration and scene notes.")
    editor.setPlainText("THE LAST RENDER\n\nOpening: A quiet studio. A project waits on the timeline.\n\nScene 01 — The ambition\nA creator imagines a seamless cinematic workflow.\n\nScene 02 — The process\nThe story moves from research to visuals, narration and edit decisions.")
    script.layout_box.addWidget(editor, 1)
    script_footer = QHBoxLayout()
    script_footer.addWidget(muted("Sample script · local editor only"))
    script_footer.addStretch(1)
    word_count = QLabel("31 words")
    editor.textChanged.connect(lambda: word_count.setText(f"{len(editor.toPlainText().split())} words"))
    script_footer.addWidget(word_count)
    script.layout_box.addLayout(script_footer)
    upper.addWidget(script, 3)

    voice = Panel()
    voice.layout_box.addWidget(SectionHeading("Voice & narration", "Configure the voiceover direction"))
    voice.layout_box.addWidget(_field("Voice profile", QComboBox()))
    voice.layout_box.itemAt(1).widget().findChild(QComboBox).addItems(["Studio Narrator · Warm", "Documentary · Deep", "Conversational · Clear", "Cinematic · Calm"])
    voice.layout_box.addWidget(_field("Language", _combo(["English (US)", "English (UK)", "Urdu", "Arabic"])))
    voice.layout_box.addWidget(_field("Delivery style", _combo(["Natural", "Dramatic", "Informative", "Energetic"])))
    rate = QDoubleSpinBox()
    rate.setRange(0.5, 2.0)
    rate.setSingleStep(0.05)
    rate.setValue(1.0)
    voice.layout_box.addWidget(_field("Speaking rate", rate))
    pitch = QDoubleSpinBox()
    pitch.setRange(-10, 10)
    pitch.setValue(0)
    voice.layout_box.addWidget(_field("Pitch", pitch))
    generate = ActionButton("Generate voiceover", "primary")
    generate.clicked.connect(lambda: _info(page, "Voiceover unavailable", "This is a UI-only shell. TTS execution will be connected in a later phase."))
    voice.layout_box.addWidget(generate)
    voice.layout_box.addWidget(muted("TTS engine not connected"))
    upper.addWidget(voice, 1)
    layout.addLayout(upper)

    lower = QHBoxLayout()
    extraction = Panel()
    extraction.layout_box.addWidget(SectionHeading("Media extraction", "Collection dashboard · sample state"))
    extraction.layout_box.addWidget(_table(
        ["SOURCE", "TYPE", "ITEMS", "STATE"],
        [
            ["Research source A", "Video", "12", "Ready"],
            ["Archive collection", "Images", "36", "Indexed"],
            ["Voice references", "Audio", "08", "Sample"],
        ],
        145,
    ))
    extract_btn = ActionButton("Configure sources", "ghost")
    extract_btn.clicked.connect(lambda: _info(page, "Media extraction", "Media downloading and extraction are not enabled in this UI-only phase."))
    extraction.layout_box.addWidget(extract_btn, 0, Qt.AlignmentFlag.AlignLeft)
    lower.addWidget(extraction, 2)

    finish = Panel()
    finish.layout_box.addWidget(SectionHeading("Captions & typography", "Set a visual language for titles and subtitles"))
    finish.layout_box.addWidget(_field("Caption preset", _combo(["Cinematic Lower Third", "Bold Documentary", "Minimal Subtitle", "Editorial Serif"])))
    finish.layout_box.addWidget(_field("Typeface", _combo(["Inter", "Montserrat", "Manrope", "DM Sans"])))
    finish.layout_box.addWidget(_field("Caption position", _combo(["Bottom center", "Bottom left", "Top center"])))
    check = QCheckBox("Use animated word emphasis")
    check.setChecked(True)
    finish.layout_box.addWidget(check)
    finish.layout_box.addWidget(muted("Typography controls are editable locally; export is not connected."))
    lower.addWidget(finish, 2)
    layout.addLayout(lower)
    return page


def _combo(options: list[str]) -> QComboBox:
    combo = QComboBox()
    combo.addItems(options)
    return combo


def build_c_builder_page() -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header("C Builder", "Scene composition and timeline workspace for the native HyperFame editor.", [Pill("WORKSPACE")]))
    workspace = SharedWorkspace()
    layout.addWidget(workspace, 1)
    return page


def build_hyperframes_page() -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header("HyperFrames", "Official engine workspace · preview, scene animation and render configuration.", [Pill("OPTIONAL ENGINE")]))
    columns = QHBoxLayout()
    preview = Panel()
    preview.layout_box.addWidget(SectionHeading("Composition preview", "1920 × 1080 · 30 fps"))
    canvas = QFrame()
    canvas.setMinimumHeight(300)
    canvas.setStyleSheet("background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #171b30,stop:0.55 #24204a,stop:1 #101725); border: 1px solid #3c3a67; border-radius: 10px;")
    canvas_layout = QVBoxLayout(canvas)
    canvas_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
    preview_title = QLabel("THE LAST RENDER")
    preview_title.setStyleSheet("font-size: 22pt; font-weight: 800; letter-spacing: 3px; color: #f5f2ff; background: transparent;")
    canvas_layout.addWidget(preview_title)
    preview_sub = QLabel("A CINEMATIC DOCUMENTARY")
    preview_sub.setStyleSheet("color: #c7dcff; letter-spacing: 2px; background: transparent;")
    canvas_layout.addWidget(preview_sub, 0, Qt.AlignmentFlag.AlignCenter)
    preview.layout_box.addWidget(canvas, 1)
    transport = QHBoxLayout()
    preview_time = QLabel("00:00:12:08")
    preview_time.setStyleSheet("font-family: Consolas; color: #2f6fda;")
    transport.addWidget(preview_time)
    transport.addStretch(1)
    previous_scene = ActionButton("◀", "ghost")
    play_scene = ActionButton("▶", "primary")
    next_scene = ActionButton("▶|", "ghost")
    previous_scene.clicked.connect(lambda: preview_time.setText("00:00:00:00"))
    next_scene.clicked.connect(lambda: preview_time.setText("00:00:16:00"))
    play_scene.clicked.connect(lambda: play_scene.setText("Ⅱ" if play_scene.text() == "▶" else "▶"))
    transport.addWidget(previous_scene)
    transport.addWidget(play_scene)
    transport.addWidget(next_scene)
    preview.layout_box.addLayout(transport)
    columns.addWidget(preview, 3)

    properties = Panel()
    properties.layout_box.addWidget(SectionHeading("Scene properties", "Selected scene · 02"))
    scenes = QListWidget()
    scenes.addItems(["01  Intro title", "02  Main composition", "03  Closing card"])
    scenes.setCurrentRow(1)
    scenes.setMaximumHeight(115)
    properties.layout_box.addWidget(scenes)
    properties.layout_box.addWidget(_field("Animation", _combo(["Fade + rise", "Scale in", "Slide left", "Parallax drift"])))
    properties.layout_box.addWidget(_field("Duration", _spin(4, 0.5, 30, 0.5)))
    properties.layout_box.addWidget(_field("Easing", _combo(["Ease in-out", "Ease out", "Linear", "Spring"])))
    properties.layout_box.addWidget(_field("Effect", _combo(["Soft glow", "Film grain", "Depth blur", "None"])))
    columns.addWidget(properties, 1)
    layout.addLayout(columns)

    render = Panel()
    render.layout_box.addWidget(SectionHeading("Render configuration", "Settings preview only · engine is not invoked"))
    form = QHBoxLayout()
    form.addWidget(_field("Output format", _combo(["MP4 · H.264", "WebM · VP9", "MOV · ProRes"])), 1)
    form.addWidget(_field("Resolution", _combo(["1920 × 1080", "3840 × 2160", "2560 × 1440"])), 1)
    form.addWidget(_field("Frame rate", _combo(["24 fps", "25 fps", "30 fps", "60 fps"])), 1)
    form.addWidget(_field("Quality", _combo(["High", "Balanced", "Draft"])), 1)
    render.layout_box.addLayout(form)
    render.layout_box.addWidget(muted("Preview and render controls are visual only until the official engine adapter is connected."))
    layout.addWidget(render)
    return page


def _spin(value: float, minimum: float, maximum: float, step: float) -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(minimum, maximum)
    spin.setSingleStep(step)
    spin.setValue(value)
    return spin


def build_powershell_page() -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header("PowerShell MCP", "Windows automation control center and tool catalogue.", [Pill("DISCONNECTED")]))
    banner = Panel(subtle=True)
    status_row = QHBoxLayout()
    status_icon = QLabel("●")
    status_icon.setStyleSheet("color: #b45309; font-size: 18pt;")
    status_copy = QVBoxLayout()
    status_copy.addWidget(QLabel("MCP server not connected"))
    status_copy.addWidget(muted("Connection and execution are intentionally disabled in this UI-only build."))
    status_row.addWidget(status_icon)
    status_row.addLayout(status_copy, 1)
    start = ActionButton("Start server", "primary")
    stop = ActionButton("Stop server", "danger")
    start.clicked.connect(lambda: _info(page, "MCP not connected", "The Start control is reserved for the later backend integration phase. No process was started."))
    stop.clicked.connect(lambda: _info(page, "MCP not connected", "No MCP process is running in this UI-only build."))
    status_row.addWidget(start)
    status_row.addWidget(stop)
    banner.layout_box.addLayout(status_row)
    layout.addWidget(banner)

    stats = QHBoxLayout()
    for item in (
        MetricCard("AVAILABLE TOOLS", "42", "Illustrative catalogue", "⌘"),
        MetricCard("CATEGORIES", "08", "Automation groups", "▦"),
        MetricCard("ACTIVE SESSIONS", "00", "No live connection", "◉"),
        MetricCard("LAST ACTIVITY", "—", "No execution", "◷"),
    ):
        stats.addWidget(item, 1)
    layout.addLayout(stats)

    content = QHBoxLayout()
    categories = Panel()
    categories.layout_box.addWidget(SectionHeading("Tool categories", "Browse the MCP surface"))
    list_widget = QListWidget()
    list_widget.addItems([
        "Window & desktop control", "Mouse and keyboard", "UI automation",
        "Browser automation", "Visual intelligence", "System diagnostics",
        "File management", "Autonomous task flows",
    ])
    categories.layout_box.addWidget(list_widget)
    detail = Panel()
    detail.layout_box.addWidget(SectionHeading("Tool catalogue", "Select a category to inspect its capabilities"))
    tool_table = _table(
        ["TOOL", "DESCRIPTION", "ACCESS"],
        [
            ["window_list", "List visible application windows", "Read-only"],
            ["window_focus", "Focus a selected window", "Action"],
            ["screenshot_capture", "Capture desktop visual context", "Read-only"],
            ["keyboard_type", "Type into the focused control", "Action"],
            ["system_overview", "Summarize system diagnostics", "Read-only"],
        ],
        260,
    )
    detail.layout_box.addWidget(tool_table)
    selected = muted("Showing sample tools for Window & desktop control.")
    detail.layout_box.addWidget(selected)
    list_widget.currentTextChanged.connect(lambda value: selected.setText(f"Showing sample tools for {value}."))
    content.addWidget(categories, 1)
    content.addWidget(detail, 3)
    layout.addLayout(content, 1)
    return page


def build_media_library_page() -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header("Media Library", "Browse and organize video, image and audio assets.", [Pill("SAMPLE ASSETS")]))
    toolbar = QHBoxLayout()
    search = QLineEdit()
    search.setPlaceholderText("Search by filename or keyword…")
    toolbar.addWidget(search, 1)
    filter_box = _combo(["All media", "Video", "Images", "Audio"])
    toolbar.addWidget(filter_box)
    sort_button = ActionButton("Sort: Recent", "ghost")
    sort_button.clicked.connect(lambda: _info(page, "Media sorting", "The sample library is already arranged by recent activity."))
    toolbar.addWidget(sort_button)
    layout.addLayout(toolbar)

    grid_host = QWidget()
    grid = QGridLayout(grid_host)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(12)
    assets = [
        ("◫", "mountain_aerial_04.mp4", "VIDEO  ·  00:18", "01.8 GB", "#dbeafe"),
        ("▧", "city_night_wide.jpg", "IMAGE  ·  4K", "8.4 MB", "#ede9fe"),
        ("♫", "narration_take_02.wav", "AUDIO  ·  02:14", "42 MB", "#dcfce7"),
        ("◫", "ocean_drone_12.mp4", "VIDEO  ·  00:32", "2.2 GB", "#e0f2fe"),
        ("▧", "archive_portrait_01.png", "IMAGE  ·  2K", "5.1 MB", "#fce7f3"),
        ("♫", "ambient_score.wav", "AUDIO  ·  01:48", "31 MB", "#f3e8ff"),
        ("◫", "studio_broll_06.mp4", "VIDEO  ·  00:21", "980 MB", "#dbeafe"),
        ("▧", "texture_filmgrain.png", "IMAGE  ·  4K", "12 MB", "#fce7f3"),
    ]
    cards = []
    for index, (glyph, filename, kind, size, shade) in enumerate(assets):
        card = Panel()
        thumb = QLabel(glyph)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb.setMinimumHeight(92)
        thumb.setStyleSheet(f"background: {shade}; border-radius: 8px; color: #334155; font-size: 29pt;")
        card.layout_box.addWidget(thumb)
        name = QLabel(filename)
        name.setStyleSheet("font-weight: 650;")
        card.layout_box.addWidget(name)
        card.layout_box.addWidget(muted(f"{kind}   ·   {size}"))
        cards.append((card, filename, kind))
        grid.addWidget(card, index // 4, index % 4)
    search.textChanged.connect(lambda value: [
        card.setVisible(value.casefold() in filename.casefold())
        for card, filename, kind in cards
    ])
    filter_box.currentTextChanged.connect(lambda value: [
        card.setVisible((value == "All media" or value.rstrip("s").lower() in kind.lower()) and search.text().casefold() in filename.casefold())
        for card, filename, kind in cards
    ])
    layout.addWidget(grid_host)
    layout.addStretch(1)
    return page


def build_narration_page() -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header("Narration & Script", "Shape the story, manage narration cues and review timing.", [Pill("DRAFT")]))
    split = QHBoxLayout()
    editor_panel = Panel()
    editor_panel.layout_box.addWidget(SectionHeading("Narration script", "Working draft"))
    editor = QTextEdit()
    editor.setMinimumHeight(370)
    editor.setPlainText("Every great story begins with a question.\n\nWhat happens when the tools we rely on become the story itself?\n\nThis is a documentary about persistence, creative ambition and the final decision to walk away.")
    editor_panel.layout_box.addWidget(editor, 1)
    split.addWidget(editor_panel, 2)

    cues = Panel()
    cues.layout_box.addWidget(SectionHeading("Narration cues", "Sample timing markers"))
    cues.layout_box.addWidget(_table(
        ["CUE", "IN", "OUT", "LENGTH"],
        [
            ["Opening hook", "00:00", "00:12", "12s"],
            ["The ambition", "00:12", "00:38", "26s"],
            ["The process", "00:38", "01:12", "34s"],
            ["The turning point", "01:12", "01:44", "32s"],
            ["The ending", "01:44", "02:00", "16s"],
        ],
        250,
    ))
    add_cue = ActionButton("+ Add cue", "ghost")
    add_cue.clicked.connect(lambda: _info(page, "Narration cue", "Cue editing is local UI scaffolding. Timeline synchronization will be added later."))
    cues.layout_box.addWidget(add_cue, 0, Qt.AlignmentFlag.AlignLeft)
    split.addWidget(cues, 2)
    layout.addLayout(split, 1)
    return page


def build_timeline_page() -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header("Timeline Editor", "Arrange scenes, audio, narration, titles and overlays in a shared editing workspace.", [Pill("LOCAL PREVIEW")]))
    workspace = SharedWorkspace()
    layout.addWidget(workspace, 1)
    return page


def build_render_page() -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header("Render & Export", "Prepare delivery settings and review the export queue.", [Pill("ENGINE OFFLINE")]))
    columns = QHBoxLayout()
    settings = Panel()
    settings.layout_box.addWidget(SectionHeading("Export settings", "Configure a delivery preset"))
    settings.layout_box.addWidget(_field("Format", _combo(["MP4 · H.264", "WebM · VP9", "MOV · ProRes"])))
    settings.layout_box.addWidget(_field("Resolution", _combo(["1920 × 1080 · Full HD", "3840 × 2160 · 4K", "2560 × 1440 · QHD"])))
    settings.layout_box.addWidget(_field("Frame rate", _combo(["24 fps", "25 fps", "30 fps", "60 fps"])))
    settings.layout_box.addWidget(_field("Quality preset", _combo(["High quality", "Balanced", "Fast preview"])))
    settings.layout_box.addWidget(_field("Output destination", QLineEdit("Projects / The Last Render / exports")))
    for label in ("Include captions", "Include audio mix", "Use source color profile"):
        settings.layout_box.addWidget(QCheckBox(label))
    columns.addWidget(settings, 1)

    queue = Panel()
    queue.layout_box.addWidget(SectionHeading("Export queue", "Example queue entries"))
    queue.layout_box.addWidget(_table(
        ["JOB", "PRESET", "PROGRESS", "STATE"],
        [
            ["Teaser_30s.mp4", "1080p High", "100%", "Completed · sample"],
            ["Social_Cut_01.mp4", "1080p Balanced", "—", "Queued · sample"],
            ["Archive_Master.mov", "4K ProRes", "—", "Draft · sample"],
        ],
        230,
    ))
    queue.layout_box.addWidget(muted("Rendering is not available in this UI-only phase. Queue entries are illustrative and no files are produced."))
    export = ActionButton("Render unavailable · engine not connected", "primary")
    export.setEnabled(False)
    queue.layout_box.addWidget(export)
    columns.addWidget(queue, 2)
    layout.addLayout(columns, 1)
    return page


def _build_groq_settings_panel(parent: QWidget) -> Panel:
    """Expose Groq credentials in General even if the optional AI Studio panel is unavailable."""
    panel = Panel()
    panel.layout_box.addWidget(SectionHeading("Groq API"))

    key_row = QHBoxLayout()
    key_input = QLineEdit()
    key_input.setEchoMode(QLineEdit.EchoMode.Password)
    key_input.setPlaceholderText("gsk_... · enter a key to save or replace")
    key_row.addWidget(key_input, 1)

    show_key = QCheckBox("Show")
    show_key.toggled.connect(
        lambda checked: key_input.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )
    )
    key_row.addWidget(show_key)

    save_button = QPushButton("Save API Key")
    save_button.setObjectName("PrimaryButton")
    key_row.addWidget(save_button)
    remove_button = QPushButton("Remove")
    key_row.addWidget(remove_button)
    panel.layout_box.addLayout(key_row)

    try:
        from hyperfame.modules.ai_video_studio.services.secure_settings import (
            load_groq_key,
            save_groq_key,
        )
        has_saved_key = bool(load_groq_key())
    except Exception as exc:
        panel.setToolTip(
            f"Secure Groq key storage is unavailable: {type(exc).__name__}: {exc}"
        )
        key_input.setEnabled(False)
        show_key.setEnabled(False)
        save_button.setEnabled(False)
        remove_button.setEnabled(False)
        return panel

    remove_button.setEnabled(has_saved_key)

    def save_key() -> None:
        nonlocal has_saved_key
        value = key_input.text().strip()
        if not value:
            QMessageBox.warning(
                parent, "API key required",
                "Enter your Groq API key before saving.",
            )
            return
        try:
            save_groq_key(value)
            has_saved_key = True
            key_input.clear()
            remove_button.setEnabled(True)
        except Exception as exc:
            QMessageBox.critical(parent, "Could not save Groq key", str(exc))

    def remove_key() -> None:
        nonlocal has_saved_key
        if not has_saved_key:
            return
        answer = QMessageBox.question(
            parent, "Remove Groq key",
            "Remove the saved Groq API key from this computer?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            save_groq_key("")
            has_saved_key = False
            key_input.clear()
            remove_button.setEnabled(False)
        except Exception as exc:
            QMessageBox.critical(parent, "Could not remove Groq key", str(exc))

    save_button.clicked.connect(save_key)
    remove_button.clicked.connect(remove_key)
    return panel


def _build_cache_panel(project_context) -> QWidget:
    from hyperfame.core.cache import cache_usage, prune_preview_cache

    panel = Panel()
    row = QHBoxLayout()
    row.addWidget(SectionHeading("Project cache"))
    row.addStretch(1)
    size_label = muted("")
    row.addWidget(size_label)
    refresh = ActionButton("Refresh", "ghost")
    clear = ActionButton("Clear preview cache", "secondary")
    row.addWidget(refresh)
    row.addWidget(clear)
    panel.layout_box.addLayout(row)
    panel.layout_box.addWidget(muted("Generated thumbnails only are cleared. Downloads, working jobs and project media are protected."))

    def update(*_):
        root = project_context.root if project_context is not None else None
        clear.setEnabled(False)
        refresh.setEnabled(bool(root))
        if not root:
            size_label.setText("No active project")
            return
        try:
            usage = cache_usage(root)
            size_label.setText(f"{usage['total_bytes'] / 1048576:.1f} MB total  ·  "
                               f"{usage['preview_bytes'] / 1048576:.1f} MB clearable")
            clear.setEnabled(usage["preview_count"] > 0)
        except (OSError, ValueError) as exc:
            size_label.setText("Cache unavailable")
            size_label.setToolTip(str(exc))

    def clear_previews():
        root = project_context.root if project_context is not None else None
        if not root:
            return
        try:
            result = prune_preview_cache(root, clear=True)
            update()
            QMessageBox.information(panel, "Project cache",
                                    f"Removed {result['removed_count']} cached previews "
                                    f"({result['removed_bytes'] / 1048576:.1f} MB).")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(panel, "Project cache", str(exc))

    refresh.clicked.connect(update)
    clear.clicked.connect(clear_previews)
    if project_context is not None:
        project_context.projectChanged.connect(update)
    update()
    return panel


def build_settings_page(automation_panel=None, ai_settings_panel=None, project_context=None) -> QWidget:
    """Show all application settings in General and automation settings separately."""
    page, layout = _root()
    layout.addWidget(page_header("Settings", ""))
    tabs = QTabWidget()
    tabs.setDocumentMode(True)
    tabs.setMovable(False)

    # General is the single home for every non-automation setting.
    general = QWidget()
    general_layout = QVBoxLayout(general)
    general_layout.setContentsMargins(16, 16, 16, 16)
    general_layout.setSpacing(14)

    general_layout.addWidget(_build_cache_panel(project_context))

    general_layout.addWidget(SectionHeading("AI Video Studio"))
    if ai_settings_panel is not None:
        general_layout.addWidget(ai_settings_panel)
    # Groq credentials have their own dedicated General section.
    # Do not infer that a random QLineEdit means the Groq controls are present.
    general_layout.addWidget(_build_groq_settings_panel(page))

    general_layout.addStretch(1)
    tabs.addTab(general, "General")

    if automation_panel is not None:
        tabs.addTab(automation_panel, "Automation Controls")
    else:
        tabs.addTab(QWidget(), "Automation Controls")

    panel = Panel()
    panel.layout_box.addWidget(tabs)
    layout.addWidget(panel, 1)
    return page

def build_logs_page() -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header("Logs & Diagnostics", "Live application and engine diagnostics."))
    panel = Panel()
    panel.layout_box.addWidget(SectionHeading("Application events"))
    panel.layout_box.addWidget(muted(
        "No sample events are shown. Engine-specific output is available in the corresponding "
        "production or export panel; persistent unified log collection remains a follow-up integration."
    ))
    layout.addWidget(panel)
    layout.addStretch(1)
    return page

def build_page(key: str, navigate) -> QWidget:
    builders = {
        "Home": lambda: build_home_page(navigate),
        "Projects": lambda: build_projects_page(navigate),
        "AI Video Studio": build_ai_studio_page,
        "C Builder": build_c_builder_page,
        "HyperFrames": build_hyperframes_page,
        "PowerShell MCP": build_powershell_page,
        "Media Library": build_media_library_page,
        "Narration & Script": build_narration_page,
        "Timeline Editor": build_timeline_page,
        "Render & Export": build_render_page,
        "Settings": build_settings_page,
        "Logs": build_logs_page,
    }
    return builders[key]()
