"""UI-only page compositions for the HyperFame Studio shell.

All displayed records are sample data. Buttons never start engines, workers or services.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QProgressBar, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget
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
    hero.setStyleSheet("QFrame#Panel { background: #17172a; border: 1px solid #3a3264; }")
    hero_row = QHBoxLayout()
    hero_row.setSpacing(22)
    hero_copy = QVBoxLayout()
    eyebrow = QLabel("HYPERFAME STUDIO  /  CREATIVE WORKSPACE")
    eyebrow.setObjectName("Eyebrow")
    headline = QLabel("From first idea to final frame.")
    headline.setStyleSheet("font-size: 23pt; font-weight: 750; color: #f8f7ff;")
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
    mark.setStyleSheet("font-size: 34pt; font-weight: 800; color: #e6ddff; background: #33275f; border: 1px solid #6651a9; border-radius: 28px;")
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


def build_projects_page(navigate) -> QWidget:
    page, layout = _root()
    create = ActionButton("+ New project", "primary")
    layout.addWidget(page_header("Projects", "Organize productions, project settings and recent work.", [create]))
    projects = Panel()
    projects.layout_box.addWidget(SectionHeading("Your workspace", "Local sample project cards · no files are created in this UI preview"))
    search = QLineEdit()
    search.setPlaceholderText("Search projects…")
    projects.layout_box.addWidget(search)
    table = _table(
        ["PROJECT", "RESOLUTION", "FRAME RATE", "LAST OPENED", "STATUS"],
        [
            ["The Last Render", "1920 × 1080", "30 fps", "Today", "In progress"],
            ["Wild Earth Stories", "3840 × 2160", "24 fps", "Yesterday", "Draft"],
            ["Beyond the Signal", "1920 × 1080", "30 fps", "Dec 13", "Review"],
            ["City After Dark", "2560 × 1440", "60 fps", "Dec 10", "Archived"],
        ],
        330,
    )
    projects.layout_box.addWidget(table)
    status = muted("Showing 4 example projects")
    projects.layout_box.addWidget(status)
    layout.addWidget(projects)

    def add_project() -> None:
        from PySide6.QtWidgets import QInputDialog
        title, ok = QInputDialog.getText(page, "New project", "Project name:")
        if ok and title.strip():
            row = table.rowCount()
            table.insertRow(row)
            for col, value in enumerate([title.strip(), "1920 × 1080", "30 fps", "Just now", "Local draft"]):
                table.setItem(row, col, QTableWidgetItem(value))
            status.setText(f"Added local draft card: {title.strip()} · not saved to disk")
    create.clicked.connect(add_project)
    search.textChanged.connect(lambda value: _filter_table(table, value))
    open_editor = ActionButton("Open timeline editor", "ghost")
    open_editor.clicked.connect(lambda: navigate("Timeline Editor"))
    layout.addWidget(open_editor, 0, Qt.AlignmentFlag.AlignLeft)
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
    preview_sub.setStyleSheet("color: #b8a9f3; letter-spacing: 2px; background: transparent;")
    canvas_layout.addWidget(preview_sub, 0, Qt.AlignmentFlag.AlignCenter)
    preview.layout_box.addWidget(canvas, 1)
    transport = QHBoxLayout()
    preview_time = QLabel("00:00:12:08")
    preview_time.setStyleSheet("font-family: Consolas; color: #c7baff;")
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
    status_icon.setStyleSheet("color: #e5b45e; font-size: 18pt;")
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
        ("◫", "mountain_aerial_04.mp4", "VIDEO  ·  00:18", "01.8 GB", "#252e4b"),
        ("▧", "city_night_wide.jpg", "IMAGE  ·  4K", "8.4 MB", "#32284d"),
        ("♫", "narration_take_02.wav", "AUDIO  ·  02:14", "42 MB", "#263d43"),
        ("◫", "ocean_drone_12.mp4", "VIDEO  ·  00:32", "2.2 GB", "#243b4b"),
        ("▧", "archive_portrait_01.png", "IMAGE  ·  2K", "5.1 MB", "#3a2b42"),
        ("♫", "ambient_score.wav", "AUDIO  ·  01:48", "31 MB", "#3a354a"),
        ("◫", "studio_broll_06.mp4", "VIDEO  ·  00:21", "980 MB", "#29364d"),
        ("▧", "texture_filmgrain.png", "IMAGE  ·  4K", "12 MB", "#453047"),
    ]
    cards = []
    for index, (glyph, filename, kind, size, shade) in enumerate(assets):
        card = Panel()
        thumb = QLabel(glyph)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb.setMinimumHeight(92)
        thumb.setStyleSheet(f"background: {shade}; border-radius: 8px; color: #d7ceff; font-size: 29pt;")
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


def build_settings_page() -> QWidget:
    page, layout = _root()
    layout.addWidget(page_header("Settings", "Personalize the workspace and review integration preferences."))
    tabs = QTabWidget()
    general = QWidget()
    general_layout = QVBoxLayout(general)
    general_layout.setContentsMargins(16, 16, 16, 16)
    form = QFormLayout()
    form.addRow("Interface theme", _combo(["Midnight Violet", "Midnight Blue", "High Contrast Dark"]))
    form.addRow("Accent color", _combo(["Violet", "Electric Blue", "Indigo"]))
    form.addRow("Workspace density", _combo(["Comfortable", "Compact", "Spacious"]))
    form.addRow("Default project frame rate", _combo(["24 fps", "25 fps", "30 fps", "60 fps"]))
    general_layout.addLayout(form)
    general_layout.addWidget(QCheckBox("Restore last workspace on launch"))
    general_layout.addWidget(QCheckBox("Show tooltips"))
    general_layout.addStretch(1)
    tabs.addTab(general, "General")

    integrations = QWidget()
    integrations_layout = QVBoxLayout(integrations)
    integrations_layout.setContentsMargins(16, 16, 16, 16)
    for title, desc in [
        ("AI Video Studio", "TTS and AI providers · not connected"),
        ("PowerShell MCP", "Windows automation service · disconnected"),
        ("HyperFrames", "Official rendering engine · optional"),
    ]:
        integrations_layout.addWidget(SectionHeading(title, desc))
    integrations_layout.addWidget(muted("Integration settings are displayed for planning. No credentials are requested or stored here."))
    integrations_layout.addStretch(1)
    tabs.addTab(integrations, "Integrations")

    shortcuts = QWidget()
    shortcuts_layout = QVBoxLayout(shortcuts)
    shortcuts_layout.setContentsMargins(16, 16, 16, 16)
    shortcuts_layout.addWidget(_table(
        ["ACTION", "SHORTCUT"],
        [["New project", "Ctrl + N"], ["Open project", "Ctrl + O"], ["Save project", "Ctrl + S"], ["Toggle workspace", "Tab"], ["Zoom timeline", "+ / −"]],
        220,
    ))
    tabs.addTab(shortcuts, "Shortcuts")
    panel = Panel()
    panel.layout_box.addWidget(tabs)
    layout.addWidget(panel, 1)
    return page


def build_logs_page() -> QWidget:
    page, layout = _root()
    clear = ActionButton("Clear view", "ghost")
    layout.addWidget(page_header("Logs", "Application events and integration diagnostics.", [Pill("SAMPLE DATA"), clear]))
    panel = Panel()
    panel.layout_box.addWidget(SectionHeading("Event stream", "Local demonstration entries · no live services are running"))
    table = _table(
        ["TIME", "LEVEL", "SOURCE", "MESSAGE"],
        [
            ["00:48:12", "INFO", "Application", "HyperFame Studio UI initialized"],
            ["00:48:12", "INFO", "Workspace", "Loaded sample workspace layout"],
            ["00:48:13", "WARN", "HyperFrames", "Engine integration is not active"],
            ["00:48:13", "INFO", "Media Library", "Displayed 8 sample assets"],
            ["00:48:14", "INFO", "Timeline", "Loaded local preview tracks"],
            ["00:48:14", "WARN", "PowerShell MCP", "Connection not configured"],
        ],
        380,
    )
    panel.layout_box.addWidget(table)
    clear.clicked.connect(lambda: table.setRowCount(0))
    layout.addWidget(panel, 1)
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
