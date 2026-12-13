"""Галерея рабочих оверлеев с миниатюрами из тех же виджетов, что и в игре."""
from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QCheckBox, QFrame, QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from artwork import asset_path
from widgets import button, label


# Порядок показа, фон и короткая подпись к примеру.
CARDS = {
    "objectives": (2, "Таймеры дракона и Барона, напоминания о появлении."),
    "metrics": (0, "Фарм, обзор, участие и таймеры по вашей позиции."),
    "build": (1, "Предметы, заклинания и руны выбранной сборки."),
    "lane": (3, "Разница в стоимости предметов с соперником на линии."),
    "purchase": (1, "Сколько золота осталось до покупки с учётом компонентов."),
    "tab": (0, "Перевес команд и сравнение игроков в таблице Tab."),
    "advice": (2, "Одно уведомление. Остальные сообщения хранятся в журнале."),
    "standings": (3, "Рейтинг десяти игроков по стоимости предметов."),
}


class CardSwitch(QCheckBox):
    def __init__(self, title):
        super().__init__()
        self.setAccessibleName(title)
        self.setProperty("role", "cardSwitch")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(36)

    def hitButton(self, point):
        return self.rect().contains(point)

    def setChecked(self, checked):
        super().setChecked(checked)
        self.setText("Включено" if checked else "Выключено")


class Miniature(QWidget):
    def __init__(self, atlas, spec, artwork, catalog):
        super().__init__()
        self.setFixedHeight(158)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Пример · " + spec.title)
        self.setToolTip(spec.description)
        self.atlas, self.key = atlas, spec.key
        self.sample = spec.card(artwork, catalog, demo=True)
        self.sample.setParent(self)
        self.sample.hide()
        self.sample.set_content(spec.sample)
        self.opacity = 1
        artwork.changed.connect(self.update)

    def style_sample(self, theme, opacity):
        self.opacity = opacity / 100
        self.sample.set_appearance(theme, 1)
        self.sample.resize(self.sample.sizeHint())
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, self.width(), self.height() + 12), 12, 12)
        painter.setClipPath(clip)
        tile = CARDS[self.key][0]
        w, h = self.atlas.width() / 2, self.atlas.height() / 2
        if w and h:
            source = QRectF(w * (tile % 2) + 8, h * (tile // 2) + 8, w - 16, h - 16)
            factor = min(source.width() / self.width(), source.height() / self.height())
            sample = QRectF(0, 0, self.width() * factor, self.height() * factor)
            sample.moveCenter(source.center())
            painter.drawPixmap(QRectF(self.rect()), self.atlas, sample)
        painter.fillRect(self.rect(), QColor(6, 14, 18, 65))
        # В крупной таблице показываем начало списка в читаемом масштабе.
        widget = self.sample
        height = min(widget.height(), 152) if self.key == "standings" else widget.height()
        zoom = min((self.width() - 32) / widget.width(), (self.height() - 22) / height, 1.24)
        painter.translate((self.width() - widget.width() * zoom) / 2, (self.height() - height * zoom) / 2)
        painter.scale(zoom, zoom)
        painter.setOpacity(self.opacity)
        widget.render(painter, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
        painter.end()


class OverlayGallery(QWidget):
    order = tuple(CARDS)

    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        self.tiles, self.previews, self.configure = {}, {}, {}
        self.columns = 0
        self.atlas = QPixmap(str(asset_path("journal/overlay-scenes.png")))

    def add(self, spec, toggle, artwork, catalog, configure):
        key = spec.key
        tile = self.tiles[key] = QFrame()
        tile.setProperty("role", "overlayTile")
        column = QVBoxLayout(tile)
        column.setContentsMargins(1, 1, 1, 1)
        column.setSpacing(0)
        preview = self.previews[key] = Miniature(self.atlas, spec, artwork, catalog)
        column.addWidget(preview)
        detail = QVBoxLayout()
        detail.setContentsMargins(13, 10, 13, 12)
        detail.setSpacing(5)
        detail.addWidget(label(spec.title, "overlayTitle", wrap=True))
        description = label(CARDS[key][1], "caption", wrap=True)
        description.setMinimumHeight(36)
        detail.addWidget(description)
        detail.addStretch()
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(toggle, 1)
        edit = self.configure[key] = button("Настроить", lambda: configure(key), "tab")
        edit.setFixedHeight(36)
        edit.setAccessibleName("Настроить · " + spec.title)
        row.addWidget(edit)
        detail.addSpacing(5)
        detail.addLayout(row)
        column.addLayout(detail, 1)

    def arrange(self, width):
        columns = 3 if width >= 830 else 2 if width >= 546 else 1
        if self.columns == columns:
            return
        self.columns = columns
        for tile in self.tiles.values():
            self.grid.removeWidget(tile)
        for i, key in enumerate(self.order):
            self.grid.addWidget(self.tiles[key], *divmod(i, columns))
        for i in range(3):
            self.grid.setColumnStretch(i, int(i < columns))
        self.updateGeometry()
