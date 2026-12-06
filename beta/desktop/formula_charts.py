"""Нативные графики формул: общие оси, подписи и текущая точка."""
import math

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget
from .formula_widgets import C


def fmt(value, digits=1):
    return f'{value:,.{digits}f}'.replace(',', ' ').replace('.', ',')


class FormulaChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.bars, self.curves = [], []
        self.unit, self.x_label, self.y_label = '', '', ''
        self.selected_x = None
        self.setMinimumHeight(245)
        self.setAccessibleName('Интерактивный график формулы')

    def curve_layout(self):
        metrics = self.fontMetrics()
        height = metrics.height()
        legend, x, y = [], 0, height + 8
        for i, (name, _) in enumerate(self.curves):
            width = metrics.horizontalAdvance(name) + 32
            if x and x + width > self.width():
                x, y = 0, y + height + 6
            legend.append((i, name, QRectF(x + 14, y, width - 18, height + 3)))
            x += width
        top = y + height + 16
        bottom = 3 * height + 16
        return legend, top, bottom, top + max(120, 4 * height) + bottom

    def resize_for_text(self):
        if self.bars:
            height = 24 + len(self.bars) * (2 * self.fontMetrics().height() + 14)
        elif self.curves:
            height = self.curve_layout()[3]
        else:
            height = 245
        if self.minimumHeight() != max(245, height):
            self.setMinimumHeight(max(245, height))
            self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resize_for_text()

    def set_bars(self, rows, unit=''):
        if any(not math.isfinite(value) or value < 0 for _, value in rows):
            raise ValueError('График получил некорректные значения')
        self.bars, self.curves, self.unit = list(rows), [], unit
        self.setAccessibleDescription('; '.join(f'{name}: {fmt(value)} {unit}' for name, value in rows))
        self.resize_for_text()
        self.update()

    def set_curves(self, series, x_label='', y_label='', selected_x=None):
        if any(not math.isfinite(x) or not math.isfinite(y) for _, points in series for x, y in points):
            raise ValueError('График получил некорректные значения')
        self.bars, self.curves = [], list(series)
        self.x_label, self.y_label, self.selected_x = x_label, y_label, selected_x
        self.setAccessibleDescription(f'{y_label} в зависимости от {x_label}. ' + '; '.join(name for name, _ in series))
        self.resize_for_text()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = [C['good'], C['blue'], C['gold'], C['red'], C['mute']]
        metrics, text_height = self.fontMetrics(), self.fontMetrics().height()
        if self.bars:
            left = min(self.width() * .45, max(metrics.horizontalAdvance(name) for name, _ in self.bars) + 18)
            rect = QRectF(left, 12, max(1, self.width() - left - 12), self.height() - 24)
            maximum = max(1, max(value for _, value in self.bars))
            step = rect.height() / len(self.bars)
            for i, (name, value) in enumerate(self.bars):
                top = rect.top() + i * step
                p.setPen(QColor(C['fg']))
                flags = int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft) | int(Qt.TextFlag.TextWordWrap)
                p.drawText(QRectF(0, top, left - 10, step), flags, name)
                bar = QRectF(rect.left(), top + text_height + 8, rect.width(), max(8, text_height * .35))
                p.fillRect(bar, QColor(C['raise']))
                bar.setWidth(rect.width() * value / maximum)
                p.fillRect(bar, QColor(colors[0]))
                p.drawText(QRectF(rect.left(), top, rect.width(), text_height + 3), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, fmt(value) + (' ' + self.unit if self.unit else ''))
            return
        if not self.curves:
            p.setPen(QColor(C['mute']))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Для графика нужны исходные данные')
            return
        points = [point for _, values in self.curves for point in values]
        if not points:
            return
        xs, ys = zip(*points)
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(0, min(ys)), max(1, max(ys))
        legend, top, bottom, _ = self.curve_layout()
        left = max(metrics.horizontalAdvance(fmt(value, 0)) for value in (ymin, (ymin + ymax) / 2, ymax)) + 12
        rect = QRectF(left, top, max(1, self.width() - left - 16), max(1, self.height() - top - bottom))
        pos = lambda x, y: QPointF(rect.left() + (x - xmin) / max(1e-9, xmax - xmin) * rect.width(),
                                  rect.bottom() - (y - ymin) / max(1e-9, ymax - ymin) * rect.height())
        p.setPen(QColor(C['mute']))
        p.drawText(QRectF(0, 0, self.width(), text_height + 4), Qt.AlignmentFlag.AlignLeft, self.y_label)
        for i, name, label_rect in legend:
            p.fillRect(QRectF(label_rect.left() - 14, label_rect.top() + text_height / 2 - 4, 9, 9), QColor(colors[i % len(colors)]))
            p.setPen(QColor(C['fg']))
            p.drawText(label_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
        for fraction in (0, .5, 1):
            y = ymin + (ymax - ymin) * fraction
            y_pos = pos(xmin, y).y()
            p.setPen(QPen(QColor(C['line']), 1))
            p.drawLine(QPointF(rect.left(), y_pos), QPointF(rect.right(), y_pos))
            p.setPen(QColor(C['mute']))
            p.drawText(QRectF(0, y_pos - text_height / 2, left - 8, text_height + 3), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, fmt(y, 0))
        for fraction in (0, .5, 1):
            x = xmin + (xmax - xmin) * fraction
            x_pos = pos(x, ymin).x()
            label = fmt(x, 0)
            width = metrics.horizontalAdvance(label) + 8
            label_left = max(0, min(self.width() - width, x_pos - width / 2))
            p.drawText(QRectF(label_left, rect.bottom() + 4, width, text_height + 3), Qt.AlignmentFlag.AlignCenter, label)
        flags = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap)
        p.drawText(QRectF(0, self.height() - 2 * text_height - 4, self.width(), 2 * text_height + 4), flags, self.x_label)
        for i, (_, values) in enumerate(self.curves):
            color = QColor(colors[i % len(colors)])
            path = QPainterPath()
            for j, (x, y) in enumerate(values):
                (path.moveTo if j == 0 else path.lineTo)(pos(x, y))
            p.setPen(QPen(color, 2))
            p.drawPath(path)
            if self.selected_x is not None and values:
                x, y = min(values, key=lambda point: abs(point[0] - self.selected_x))
                p.setBrush(color)
                p.drawEllipse(pos(x, y), 4, 4)
