"""Reusable visual components for HyperFame Studio."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class Panel(QFrame):
    def __init__(self, parent: QWidget | None = None, *, subtle: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("PanelSubtle" if subtle else "Panel")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(16, 15, 16, 15)
        self.layout_box.setSpacing(11)


class SectionHeading(QWidget):
    def __init__(self, title: str, detail: str = "", action: QWidget | None = None) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title_label = QLabel(title)
        title_label.setObjectName("SectionTitle")
        text_col.addWidget(title_label)
        if detail:
            detail_label = QLabel(detail)
            detail_label.setObjectName("Muted")
            detail_label.setWordWrap(True)
            text_col.addWidget(detail_label)
        row.addLayout(text_col, 1)
        if action is not None:
            row.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)


class ActionButton(QPushButton):
    def __init__(self, text: str, role: str = "secondary", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        if role == "primary":
            self.setObjectName("PrimaryButton")
        elif role == "ghost":
            self.setObjectName("GhostButton")
        elif role == "danger":
            self.setObjectName("DangerButton")


class Pill(QLabel):
    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("Pill")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)


class MetricCard(QFrame):
    def __init__(self, label: str, value: str, note: str, icon: str = "◈") -> None:
        super().__init__()
        self.setObjectName("MetricCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 14, 15, 14)
        layout.setSpacing(5)
        top = QHBoxLayout()
        title = QLabel(label)
        title.setObjectName("MetricLabel")
        glyph = QLabel(icon)
        glyph.setStyleSheet("color: #a18cff; font-size: 16pt;")
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(glyph)
        layout.addLayout(top)
        number = QLabel(value)
        number.setObjectName("MetricValue")
        layout.addWidget(number)
        caption = QLabel(note)
        caption.setObjectName("Muted")
        layout.addWidget(caption)


def muted(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("Muted")
    label.setWordWrap(True)
    return label


def page_header(title: str, subtitle: str, actions: list[QWidget] | None = None) -> QWidget:
    header = QWidget()
    row = QHBoxLayout(header)
    row.setContentsMargins(0, 0, 0, 4)
    text_col = QVBoxLayout()
    text_col.setSpacing(3)
    title_label = QLabel(title)
    title_label.setObjectName("PageTitle")
    subtitle_label = muted(subtitle)
    text_col.addWidget(title_label)
    text_col.addWidget(subtitle_label)
    row.addLayout(text_col, 1)
    for action in actions or []:
        row.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)
    return header


def add_label(layout: QVBoxLayout, text: str, object_name: str = "Muted") -> QLabel:
    label = QLabel(text)
    label.setObjectName(object_name)
    layout.addWidget(label)
    return label
