"""Shared materials, type and sizing for match overlays."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget
import palette


@dataclass(frozen=True)
class Theme:
    name: str
    base: str
    light: str
    shadow: str
    textures: tuple[str, ...]
    cut: bool = False


THEMES = {
    "circuit": Theme("Неоновая сетка", palette.PANEL, palette.ACCENT, "#617a89", ("circuit",), True),
    "void": Theme("Бездна", palette.BG, "#bac6cf", "#4d5965", ("void",), True),
    "crystal": Theme("Аметист", palette.PANEL, palette.ACCENT, "#607887", ("crystal",), True),
    "hex": Theme("Гексагон", palette.PANEL, "#a0bdcd", "#4a6271", ("hex",), True),
    "mist": Theme("Лиловый дым", palette.RAISED, "#b2bcc5", "#66717c", ("mist",)),
    "carmine": Theme("Кармин", palette.PANEL, "#bfc4ca", "#6b747e", ("carmine",)),
    "hex_crystal": Theme("Аметист × Гексагон", palette.PANEL, "#b0c5d1", "#5b7687", ("hex", "crystal"), True),
    "void_carmine": Theme("Бездна × Кармин", palette.BG, "#b9c3cb", "#5a6672", ("void", "carmine"), True),
}
DEFAULT_THEME = "crystal"
FOREGROUND = QColor(palette.FG)
MUTED = QColor(palette.MUTED)
GOOD = QColor(palette.GOOD)
BAD = QColor(palette.BAD)
GOLD = QColor("#ffda86")
MIN_SCALE, MAX_SCALE = 80, 140


def asset_folder(name):
    root = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent / "assets"
    return root / name


def hud_font(size, weight=QFont.Weight.DemiBold):
    font = QFont("Segoe UI")
    font.setPixelSize(round(size))
    font.setWeight(weight)
    return font


def alpha(color, opacity):
    color = QColor(color)
    color.setAlpha(opacity)
    return color


@lru_cache(maxsize=len(THEMES))
def texture(name):
    # Decorative skins share the graphite palette; game artwork stays untouched.
    image = QImage(str(asset_folder("overlay-themes") / f"{name}.jpg"))
    return QPixmap.fromImage(image.convertToFormat(QImage.Format.Format_Grayscale8))


def cover(painter, rect, pixmap, opacity):
    if pixmap.isNull():
        return
    ratio = max(rect.width() / pixmap.width(), rect.height() / pixmap.height())
    source_w = rect.width() / ratio
    source_h = rect.height() / ratio
    source = QRectF((pixmap.width() - source_w) / 2, (pixmap.height() - source_h) * .25, source_w, source_h)
    painter.setOpacity(opacity)
    painter.drawPixmap(rect, pixmap, source)
    painter.setOpacity(1)


def density(painter, opacity):
    return min(255, round(opacity * getattr(painter.device(), "background_density", 1)))


def draw_panel(painter, rect, theme):
    inside = rect.adjusted(.5, .5, -.5, -.5)
    if inside.isEmpty():
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    shape = QPainterPath()
    corner = min(8, inside.height() / 3)
    if theme.cut:
        shape.moveTo(inside.left() + corner, inside.top())
        shape.lineTo(inside.right(), inside.top())
        shape.lineTo(inside.right(), inside.bottom() - corner)
        shape.lineTo(inside.right() - corner, inside.bottom())
        shape.lineTo(inside.left(), inside.bottom())
        shape.lineTo(inside.left(), inside.top() + corner)
        shape.closeSubpath()
    else:
        shape.addRoundedRect(inside, corner, corner)
    fill = QLinearGradient(inside.topLeft(), inside.bottomRight())
    fill.setColorAt(0, alpha(theme.base, density(painter, 224)))
    fill.setColorAt(1, alpha(palette.BG, density(painter, 212)))
    painter.fillPath(shape, fill)
    painter.setClipPath(shape)
    for index, name in enumerate(theme.textures):
        cover(painter, inside, texture(name), (.28 if index == 0 else .18) * density(painter, 210) / 210)
    if getattr(painter.device(), "background_density", 1) > 1:
        painter.fillPath(shape, alpha(palette.BG, round((painter.device().background_density - 1)*650)))
    painter.setClipping(False)
    rim = QLinearGradient(inside.topLeft(), inside.bottomRight())
    rim.setColorAt(0, alpha(theme.light, 245))
    rim.setColorAt(.48, alpha(theme.light, 101))
    rim.setColorAt(1, alpha(theme.shadow, 205))
    painter.setPen(QPen(rim, 1))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(shape)
    painter.setPen(QPen(alpha(theme.light, 236), 2))
    painter.drawLine(QPointF(inside.left() + corner + 2, inside.top() + 1),
                     QPointF(inside.left() + min(inside.width() - 2, corner + 27), inside.top() + 1))
    painter.restore()


class ThemePanel(QWidget):
    def __init__(self):
        super().__init__()
        self.theme = THEMES[DEFAULT_THEME]

    def set_theme(self, theme):
        self.theme = theme
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        draw_panel(painter, QRectF(self.rect()), self.theme)
