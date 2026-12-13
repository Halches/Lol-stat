"""Предпросмотр на схеме игрового окна, без доступа к процессу игры."""
from PySide6.QtCore import QPoint, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QWidget
from desktop.overlay_geometry import near_map, regions
from palette import ACCENT, BAD, BG, MUTED


class LayoutPreview(QWidget):
    def __init__(self, prefs):
        super().__init__()
        self.prefs = prefs
        self.tick = 0
        self.sample = self.last = None
        self.setFixedHeight(228)
        self.setAccessibleName("Проверка расположения карточек")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.animate)

    def showEvent(self, event):
        self.timer.start(150)

    def hideEvent(self, event):
        self.timer.stop()

    def animate(self):
        self.tick += 1
        prefs = self.prefs
        selected = prefs.target.currentData()
        current = prefs.owner.samples.get(selected)
        key = (selected, prefs.owner.theme_id, prefs.appearance(selected)["scale"], prefs.owner.objective_phase,
               prefs.readability(selected), prefs.active, prefs.safe_mode.isChecked(),
               prefs.tempo.currentData(), prefs.tempo_sample.isChecked(), prefs.compact.isChecked())
        if not prefs.full.isChecked():
            self.sample = self.last = None
            if self.height() != 228:
                self.setFixedHeight(228)
        elif current and self.last != key:
            self.last = key
            size = current.sizeHint()
            current.resize(size)
            # Не подмешивать непрозрачный фон родительского окна в игровой пример.
            ratio = self.devicePixelRatioF()
            self.sample = QPixmap(size * ratio)
            self.sample.setDevicePixelRatio(ratio)
            self.sample.fill(Qt.GlobalColor.transparent)
            painter = QPainter(self.sample)
            current.render(painter, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
            painter.end()
            self.setFixedHeight(max(228, size.height()+36))
        self.update()
        issues = self.compute()[2]
        message = ("Пересечения на схеме    " + "   ·   ".join(issues) if issues
                   else "На схеме нет пересечений с выбранной областью.")
        if self.prefs.issues.text() != message:
            self.prefs.issues.setText(message)

    def compute(self):
        prefs, owner = self.prefs, self.prefs.owner
        config = prefs.geometry()
        width, height = config["size"]
        zone = prefs.zone.currentData()
        areas = regions(width, height, config, config.get("frame"))
        boxes = {name: areas[name] for name in ("Карта", zone)}
        blocks, issues = {}, []
        for key, card in owner.cards.items():
            if not owner.desktop[key].isChecked():
                continue
            name = owner.desktop[key].accessibleName()
            size = owner.samples[key].sizeHint()
            w, h = size.width()*self.devicePixelRatioF(), size.height()*self.devicePixelRatioF()
            pos = card.position or card.default_position
            if key == "objectives" and prefs.safe_mode.isChecked():
                w, h = (v * owner.styles[key]["scale"] / 100 * self.devicePixelRatioF() for v in (235, 54))
                pos = near_map(width, height, w, h, config)
                if pos is None:
                    issues.append(name+" / Карта")
                    continue
            x, y = (pos[0]*(width-w), pos[1]*(height-h)) if pos else (width-w-14, 16)
            rect = QRectF(x, y, w, h)
            for label, region in {**boxes, **blocks}.items():
                if rect.intersects(region):
                    issues.append(name+" / "+label)
            blocks[name] = rect
        return boxes, blocks, issues, width, height

    def paintEvent(self, event):
        zones, blocks, issues, width, height = self.compute()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#c7d3d4" if self.prefs.light.isChecked() else "#202e32"))
        scale = min(self.width()/width, self.height()/height)
        p.translate((self.width()-width*scale)/2, (self.height()-height*scale)/2)
        p.scale(scale, scale)
        light = self.prefs.light.isChecked()
        p.fillRect(QRectF(0, 0, width, height), QColor("#c7d3d4" if light else "#202e32"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#a3b5bb" if light else "#344549"))
        for i in range(25):
            x = (i * 351 + self.tick*7) % width
            p.drawEllipse(QRectF(x, (i*135) % height, 42, 42))
        if self.sample is not None and self.prefs.full.isChecked():
            p.resetTransform()
            p.setOpacity(self.prefs.appearance(self.prefs.target.currentData())["opacity"]/100)
            size = self.sample.deviceIndependentSize()
            p.drawPixmap(round((self.width()-size.width())/2), round((self.height()-size.height())/2), self.sample)
            p.end()
            return
        font = p.font()
        font.setPixelSize(round(11/scale))
        p.setFont(font)
        for name, rect in zones.items():
            p.fillRect(rect, QColor(BG))
            p.setPen(QColor(MUTED))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, name)
        for index, (name, rect) in enumerate(blocks.items()):
            color = BAD if any(name in pair.split(" / ") for pair in issues) else ACCENT
            p.fillRect(rect, QColor(color))
            p.setPen(QColor(BG))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(index+1))
        p.end()
