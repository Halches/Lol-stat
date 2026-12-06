"""Нативные элементы калькуляторов в общей палитре LoL Helper."""
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QWidget, QFrame, QLabel, QPushButton, QVBoxLayout,
                               QHBoxLayout, QComboBox, QCheckBox)
from .palette import FG, MUTED, ACCENT, GOOD, BAD, LINE, RAISED

C = dict(fg=FG, mute=MUTED, gold=ACCENT, good=GOOD, red=BAD, blue='#95a8de',
         line=LINE, raise_=RAISED)
C['raise'] = RAISED


class Label(QLabel):
    def __init__(self, text='', size=11, tone='fg', bold=False, serif=False):
        super().__init__(str(text))
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setStyleSheet(f'color: {C.get(tone, FG)}; background: transparent; '
                          f'font-size: {round(size * 1.3)}px; font-weight: {600 if bold else 400};')


class Button(QPushButton):
    def __init__(self, text, action):
        super().__init__(text)
        self.setMinimumHeight(34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: action())


class Panel(QFrame):
    def __init__(self, parent=None, padding=14, kind='panel', horizontal=False):
        super().__init__(parent)
        if kind:
            self.setProperty('role', 'panel')
        self.box = QHBoxLayout(self) if horizontal else QVBoxLayout(self)
        self.box.setContentsMargins(padding, padding, padding, padding)
        self.box.setSpacing(10)


class Page(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(14)

    def title(self, text):
        self.box.addWidget(Label(text, 20, bold=True))

    def note(self, text):
        self.box.addWidget(Label(text, 10, 'mute'))


def row(*widgets):
    result = QWidget()
    layout = QHBoxLayout(result)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    for widget in widgets:
        layout.addWidget(widget)
    return result


def combo(options, value=None, changed=None):
    result = QComboBox()
    result.setMinimumHeight(34)
    for key, title in options.items():
        result.addItem(title, key)
    index = result.findData(value)
    if index >= 0:
        result.setCurrentIndex(index)
    if changed:
        result.currentIndexChanged.connect(lambda index: changed(result.itemData(index)))
    return result


def check(text, checked, changed):
    result = QCheckBox(text)
    result.setChecked(checked)
    result.toggled.connect(changed)
    return result


class StatIcons:
    def label(self, kind, key, size):
        root = Path(sys._MEIPASS) / 'stat-icons' if getattr(sys, 'frozen', False) else Path(__file__).parent / 'assets/stat_icons'
        result = QLabel()
        result.setFixedSize(size, size)
        result.setPixmap(QPixmap(str(root / f'{key}.png')).scaled(
            size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        result.setAccessibleName('Игровая иконка: ' + key)
        return result
