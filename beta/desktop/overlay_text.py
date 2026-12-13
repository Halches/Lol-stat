"""Форматирование чисел и текста оверлеев с учётом настройки шрифта."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFontMetrics
from overlay_themes import BAD, FOREGROUND, GOOD, MUTED, hud_font


def money(value):
    return f"{value:,}".replace(",", " ")


def number(value, signed=False):
    if value is None:
        return "—"
    return (f"{value:+.1f}" if signed and value else f"{value:.1f}").replace(".", ",")


def fitted(value, width, size):
    return QFontMetrics(hud_font(size)).elidedText(value, Qt.TextElideMode.ElideRight, int(width))


def text(painter, value, rect, size=15, color=FOREGROUND, alignment=Qt.AlignmentFlag.AlignLeft):
    factor = getattr(painter.device(), "font_factor", 1)
    pixels = max(8, round(size*factor))
    # Важны последние цифры цены и знак разницы. Сначала уменьшаем кегль в узкой ячейке.
    floor = max(8, round(size*.79))
    while pixels > floor and QFontMetrics(hud_font(pixels)).horizontalAdvance(value) > rect[2]:
        pixels -= 1
    painter.setFont(hud_font(pixels))
    value = painter.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, int(rect[2]))
    painter.setPen(color)
    painter.drawText(QRectF(*rect), alignment | Qt.AlignmentFlag.AlignVCenter, value)


def trend(value):
    return GOOD if value > 0 else BAD if value < 0 else MUTED
