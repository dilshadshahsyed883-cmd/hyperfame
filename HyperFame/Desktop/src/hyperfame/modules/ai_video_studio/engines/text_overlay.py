"""Qt-based transparent text overlays for native FFmpeg rendering.

Using the desktop's existing PySide6 dependency keeps native typography
consistent without adding a separate image-processing dependency.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
)


_QT_APP = None


def _ensure_gui_application() -> None:
    global _QT_APP
    app = QGuiApplication.instance()
    if app is not None:
        if not isinstance(app, QGuiApplication):
            raise RuntimeError(
                "Native text rendering requires a Qt GUI application, but only a QCoreApplication exists."
            )
        return
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    _QT_APP = QGuiApplication([])


def _font_for_style(style: dict[str, Any], font_file: str | Path | None) -> QFont:
    family = str(style.get("fontFamily") or style.get("font") or "Sans").strip() or "Sans"
    if font_file:
        candidate = Path(font_file)
        if candidate.is_file():
            font_id = QFontDatabase.addApplicationFont(str(candidate))
            if font_id >= 0:
                families = QFontDatabase.applicationFontFamilies(font_id)
                if families:
                    family = str(families[0])
    font = QFont(family)
    size = max(8, min(300, int(round(_number(
        style.get("fontSizePx", style.get("size", style.get("fontSize", 48))), 48.0
    )))))
    font.setPixelSize(size)
    weight = max(100, min(900, int(round(_number(style.get("fontWeight"), 600.0)))))
    font.setWeight(QFont.Weight(weight))
    font.setItalic(bool(style.get("italic", False)))
    tracking = _number(style.get("tracking"), 0.0)
    if abs(tracking) <= 1.0:
        tracking *= size / max(1, size)  # normalized values are resolved against canvas height below
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, tracking)
    return font


def _number(value: Any, fallback: float = 0.0) -> float:
    try:
        result = float(value)
        return result if result == result and abs(result) != float("inf") else fallback
    except (TypeError, ValueError):
        return fallback


def _wrap_lines(text: str, metrics: QFontMetricsF, max_width: float) -> list[str]:
    """Wrap at words, and split overlong words without dropping characters."""
    lines: list[str] = []
    for paragraph in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not paragraph:
            lines.append("")
            continue
        words = paragraph.split()
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if not current or metrics.horizontalAdvance(candidate) <= max_width:
                if metrics.horizontalAdvance(candidate) <= max_width:
                    current = candidate
                    continue
            if current:
                lines.append(current)
                current = ""
            if metrics.horizontalAdvance(word) <= max_width:
                current = word
                continue
            fragment = ""
            for char in word:
                attempt = fragment + char
                if fragment and metrics.horizontalAdvance(attempt) > max_width:
                    lines.append(fragment)
                    fragment = char
                else:
                    fragment = attempt
            current = fragment
        if current:
            lines.append(current)
    return lines or [""]


def render_text_overlay(
    output: str | Path,
    text: str,
    style: dict[str, Any],
    width: int,
    height: int,
    *,
    font_file: str | Path | None = None,
) -> Path:
    """Render a full-canvas transparent PNG with wrapped text and rounded backing."""
    _ensure_gui_application()
    width = max(2, int(width))
    height = max(2, int(height))
    style = style if isinstance(style, dict) else {}
    font = _font_for_style(style, font_file)
    tracking = _number(style.get("tracking"), 0.0)
    if abs(tracking) <= 1.0:
        tracking *= height
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, tracking)

    metrics = QFontMetricsF(font)
    max_width_ratio = max(0.1, min(1.0, _number(style.get("maxWidth"), 0.84)))
    pad_x = max(0.0, min(0.2, _number(style.get("backgroundPaddingX"), 0.025))) * width
    pad_y = max(0.0, min(0.2, _number(style.get("backgroundPaddingY"), 0.012))) * height
    max_text_width = max(8.0, width * max_width_ratio - 2.0 * pad_x)
    lines = _wrap_lines(str(text), metrics, max_text_width)
    line_height = max(0.5, min(3.0, _number(style.get("lineHeight"), 1.2)))
    line_step = max(metrics.height(), 1.0) * line_height
    text_height = max(metrics.height(), 1.0) + max(0, len(lines) - 1) * line_step
    measured_width = max(
        (metrics.horizontalAdvance(line) for line in lines),
        default=0.0,
    )
    block_width = min(max_text_width, max(1.0, measured_width))
    block_height = text_height + 2.0 * pad_y
    align = str(style.get("align") or style.get("textAlign") or "center").lower()
    if align == "left":
        block_x = width * 0.08
    elif align == "right":
        block_x = width * 0.92 - block_width
    else:
        block_x = (width - block_width) / 2.0
    position = str(style.get("position") or "center").lower()
    if position == "top":
        block_y = height * 0.12
    elif position == "bottom":
        block_y = height * 0.90 - block_height
    else:
        block_y = (height - block_height) / 2.0

    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    background = str(style.get("background") or "").strip()
    if background:
        color = QColor(background)
        if color.isValid():
            color.setAlphaF(max(0.0, min(1.0, _number(style.get("backgroundOpacity"), 0.75))))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            box = QRectF(
                block_x - pad_x,
                block_y,
                block_width + 2.0 * pad_x,
                block_height,
            )
            radius = max(0.0, min(0.2, _number(style.get("backgroundRadius"), 0.0))) * height
            if radius > 0:
                painter.drawRoundedRect(box, radius, radius)
            else:
                painter.drawRect(box)

    color = QColor(str(style.get("color") or "#FFFFFF"))
    if not color.isValid():
        color = QColor("#FFFFFF")
    outline = QColor(str(
        style.get("strokeColor") or style.get("outlineColor") or style.get("outline") or "#000000"
    ))
    if not outline.isValid():
        outline = QColor("#000000")
    stroke_width = _number(style.get("strokeWidth", style.get("outlineWidth", 2.0)), 2.0)
    if 0 < stroke_width <= 1.0:
        stroke_width *= height
    stroke_width = max(0.0, min(40.0, stroke_width))
    shadow = bool(style.get("shadow", False))

    for index, line in enumerate(lines):
        line_width = metrics.horizontalAdvance(line)
        if align == "left":
            x = block_x
        elif align == "right":
            x = block_x + block_width - line_width
        else:
            x = block_x + (block_width - line_width) / 2.0
        baseline = block_y + pad_y + metrics.ascent() + index * line_step
        path = QPainterPath()
        path.addText(QPointF(x, baseline), font, line)
        if shadow:
            shadow_path = QPainterPath(path)
            shadow_path.translate(max(1.0, height * 0.002), max(1.0, height * 0.002))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 190))
            painter.drawPath(shadow_path)
        if stroke_width > 0:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(
                outline, stroke_width, Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin,
            ))
            painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPath(path)

    painter.end()
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(target), "PNG"):
        raise OSError(f"Could not write native text overlay: {target}")
    return target
