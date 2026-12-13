"""Data Dragon images and the desktop draft header."""

import sys
from collections import OrderedDict
from math import ceil
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImageReader, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QWidget
from palette import BG, LINE_STRONG, RAISED
from response_limits import CATALOG_BYTES, IMAGE_BYTES, parse_json, read_limited


IMAGE_RETRY_SECONDS = 15


def asset_path(name):
    assets = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent / "assets"
    return assets / name


def loadout_catalog():
    if getattr(sys, "frozen", False):
        path = Path(sys._MEIPASS) / "loadout.json"
    else:
        path = Path(__file__).resolve().parents[1] / "web/loadout.json"
    with path.open("rb") as file:
        return parse_json(read_limited(file, CATALOG_BYTES))


def decode_image(data):
    """Проверяем формат и габариты до распаковки PNG/JPEG в память."""
    if not data or len(data) > IMAGE_BYTES:
        return QPixmap()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        fmt = b"png"
    elif data.startswith(b"\xff\xd8"):
        fmt = b"jpeg"
    else:
        return QPixmap()
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer, fmt)
    reader.setAutoDetectImageFormat(False)
    size = reader.size()
    if (not size.isValid() or size.isEmpty() or max(size.width(), size.height()) > 4096
            or size.width() * size.height() > 8_000_000):
        return QPixmap()
    if max(size.width(), size.height()) > 720:
        reader.setScaledSize(size.scaled(720, 720, Qt.AspectRatioMode.KeepAspectRatio))
    return QPixmap.fromImage(reader.read())


class Artwork(QNetworkAccessManager):
    changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.offline = "--smoke" in sys.argv
        self.images = OrderedDict()
        self.pending = {}
        self.failed_until = {}
        self.finished.connect(self.store)
        self.refresh = QTimer(self)
        self.refresh.setSingleShot(True)
        self.refresh.timeout.connect(self.changed.emit)
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self.retry_failed)

    def image(self, url):
        if self.offline or not isinstance(url, str) or not url.startswith("https://ddragon.leagueoflegends.com/cdn/"):
            return QPixmap()
        if url in self.images:
            self.images.move_to_end(url)
            return self.images[url]
        if len(self.pending) < 32 and url not in self.pending and self.failed_until.get(url, 0) <= monotonic():
            self.failed_until.pop(url, None)
            request = QNetworkRequest(QUrl(url))
            request.setTransferTimeout(6000)
            request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                                 QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
            reply = self.get(request)
            self.pending[url] = reply
            reply.setReadBufferSize(IMAGE_BYTES + 1)
            reply.readyRead.connect(lambda: reply.abort() if reply.bytesAvailable() > IMAGE_BYTES else None)
        return QPixmap()

    def set_icon(self, widget, title, url):
        widget.setAccessibleName(title)
        widget.setToolTip(title)
        pixmap = self.image(url)
        if pixmap.isNull():
            widget.setText(title[:2].upper())
            return
        scale = widget.devicePixelRatioF()
        size = round((widget.width() - 2) * scale)
        icon = pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        icon.setDevicePixelRatio(scale)
        widget.setPixmap(icon)

    def store(self, reply):
        key = reply.request().url().toString()
        self.pending.pop(key, None)
        image = QPixmap()
        if (reply.error() == QNetworkReply.NetworkError.NoError
                and reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) == 200):
            image = decode_image(bytes(reply.read(IMAGE_BYTES + 1)))
        reply.deleteLater()
        if image.isNull():
            self.failed_until[key] = monotonic() + IMAGE_RETRY_SECONDS
            if not self.retry.isActive():
                self.retry.start(ceil(IMAGE_RETRY_SECONDS * 1000))
            return
        self.images[key] = image
        # A full draft can use 60 portraits before the build icons are loaded.
        if len(self.images) > 128:
            self.images.popitem(last=False)
        if not self.refresh.isActive():
            self.refresh.start(0)

    def retry_failed(self):
        now = monotonic()
        waiting = {url: deadline for url, deadline in self.failed_until.items() if deadline > now}
        expired = len(waiting) != len(self.failed_until)
        self.failed_until = waiting
        if waiting:
            self.retry.start(ceil((min(waiting.values()) - now) * 1000))
        if expired and not self.refresh.isActive():
            self.refresh.start(0)


class DraftHero(QWidget):
    def __init__(self):
        super().__init__()
        self.art = QPixmap()
        self.setMinimumHeight(146)

    def set_art(self, art):
        if art.cacheKey() != self.art.cacheKey():
            self.art = art
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        bounds = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        contour = QPainterPath()
        contour.addRoundedRect(bounds, 15, 15)
        painter.setClipPath(contour)
        background = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
        background.setColorAt(0, QColor(RAISED))
        background.setColorAt(1, QColor(BG))
        painter.fillRect(bounds, background)

        if not self.art.isNull():
            target = QRectF(bounds.width() * 0.29, 0, bounds.width() * 0.71, bounds.height())
            ratio = max(target.width() / self.art.width(), target.height() / self.art.height())
            width, height = target.width() / ratio, target.height() / ratio
            source = QRectF((self.art.width() - width) * 0.55,
                            (self.art.height() - height) * 0.34, width, height)
            painter.drawPixmap(target, self.art, source)
            fade = QLinearGradient(bounds.left(), 0, bounds.right(), 0)
            fade.setColorAt(0, QColor(RAISED))
            fade.setColorAt(0.31, QColor(RAISED))
            fade.setColorAt(0.58, QColor(23, 25, 29, 217))
            fade.setColorAt(1, QColor(12, 13, 17, 42))
            painter.fillRect(bounds, fade)

        painter.setClipping(False)
        painter.setPen(QPen(QColor(LINE_STRONG)))
        painter.drawPath(contour)
