"""Qt profile dashboard and recent-match cards."""

from PySide6.QtCore import QDateTime, QPointF, QRect, QRectF, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QBoxLayout, QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from artwork import asset_path
from desktop.champion_stats import MODES
from dashboard_charts import MONTHS, RANK_NAMES, MonthChart, RankChart, ResultBar, rank_emblem
from widgets import button, icon_label, label, panel
from worker import DDRAGON
from match_history import history_match, journal_profile, match_result
from connection import connection_view
from navigation import navigation_icon
from palette import ACCENT, BAD, GOOD, LINE, MUTED, PANEL


QUEUE_NAMES = {420: "Solo/Duo", 440: "Flex", 400: "Обычная", 430: "Обычная", 450: "ARAM",
               480: "Быстрая игра", 490: "Быстрая игра", 1700: "Арена", 2400: "ARAM: Хаос"}
QUEUE_NAMES.update({queue: name for name, queues in MODES.values() for queue in queues if queue not in QUEUE_NAMES})
QUEUE_GROUPS = {f"mode:{mode}": queues for mode, (_, queues) in MODES.items() if len(queues) > 1}
OVERVIEW_MATCHES = 3
HISTORY_PAGE = 12
SUMMARY_RECENT = 20


def valid_count(value):
    return type(value) is int and value >= 0


def match_kda(item):
    values = item.get("kda")
    return values if isinstance(values, (list, tuple)) and len(values) == 3 and all(map(valid_count, values)) else None


def match_cs_rate(item):
    cs, duration = item.get("cs"), item.get("duration")
    return cs * 60 / duration if valid_count(cs) and type(duration) is int and duration > 0 else None


def queue_ids(queue):
    return set() if queue == "all" else QUEUE_GROUPS.get(queue, {queue})


def filter_matches(matches, champion="", result="all", queue="all", *, exact_champion=None):
    """Apply the same history criteria to the current snapshot or visible list."""
    champion = str(champion or "").strip().casefold()
    queues = queue_ids(queue)
    return [item for item in matches if history_match(item)
            and (item.get("portrait") == exact_champion if exact_champion else
                 not champion or any(champion in str(item.get(key) or "").casefold()
                                     for key in ("champion", "portrait")))
            and (result == "all" or match_result(item) is (result == "win"))
            and (not queues or item.get("queue") in queues)]


def summarize_matches(matches, period="recent", *, available=False, has_more=False):
    """Summarize loaded rows only; unknown values never become zero samples."""
    if period not in {"recent", "all"}:
        raise ValueError("Unknown summary period")
    rows = list(matches[:SUMMARY_RECENT] if period == "recent" else matches)
    played = [item for item in rows if not item.get("remake")]
    results = [result for item in played if (result := match_result(item)) is not None]
    kdas = [values for item in played if (values := match_kda(item)) is not None]
    cs_rows = [item for item in played if valid_count(item.get("cs"))]
    rate_rows = [item for item in played if match_cs_rate(item) is not None]
    kills, deaths, assists = (sum(values[i] for values in kdas) for i in range(3))
    trend_rows = list(reversed(rows[:SUMMARY_RECENT]))
    activity = {}
    for item in trend_rows:
        stamp = item.get("playedAt")
        if type(stamp) is int and stamp > 0:
            day = QDateTime.fromMSecsSinceEpoch(stamp).toString("yyyy-MM-dd")
            activity[day] = activity.get(day, 0) + 1
    return {"period": period, "recentLimit": SUMMARY_RECENT, "loaded": len(matches), "games": len(rows),
            "wins": sum(results), "losses": len(results) - sum(results), "resultGames": len(results),
            "winrate": 100 * sum(results) / len(results) if results else None,
            "kda": (kills + assists) / max(1, deaths) if kdas else None, "kdaGames": len(kdas),
            "kdaTotals": {"kills": kills, "deaths": deaths, "assists": assists} if kdas else None,
            "cs": sum(item["cs"] for item in cs_rows) / len(cs_rows) if cs_rows else None,
            "csGames": len(cs_rows),
            "csPerMinute": sum(item["cs"] for item in rate_rows) * 60 / sum(item["duration"] for item in rate_rows) if rate_rows else None,
            "csPerMinuteGames": len(rate_rows), "historyAvailable": bool(available), "hasMore": bool(has_more),
            "trends": {"win": [match_result(item) for item in trend_rows],
                       "kda": [(values[0] + values[2]) / max(1, values[1])
                               if not item.get("remake") and (values := match_kda(item)) is not None else None
                               for item in trend_rows],
                       "csPerMinute": [match_cs_rate(item) if not item.get("remake") else None for item in trend_rows],
                       "games": [{"date": day, "games": activity[day]} for day in sorted(activity)]}}


class MiniTrend(QWidget):
    """Small trends with gaps for missing observations, rather than invented zeroes."""
    def __init__(self, kind):
        super().__init__()
        self.kind, self.values = kind, []
        self.setFixedHeight(32)

    def set_data(self, values):
        self.values = list(values)
        self.setAccessibleDescription("От старых матчей к новым. " + ", ".join(
            "нет данных" if value is None else "победа" if value is True else "поражение" if value is False
            else f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",") for value in self.values))
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 2, -1, -2)
        values = self.values
        if not values or not any(value is not None for value in values):
            painter.setPen(QColor(LINE))
            painter.drawLine(box.bottomLeft(), box.bottomRight())
            return
        step = box.width() / max(1, len(values))
        if self.kind == "win":
            for index, value in enumerate(values):
                painter.fillRect(QRectF(box.left() + index * step, box.top() + 4, max(1, step - 3), box.height() - 8),
                                 QColor(GOOD if value is True else BAD if value is False else LINE))
            return
        if self.kind == "games":
            maximum = max(values) or 1
            for index, value in enumerate(values):
                height = box.height() * value / maximum
                painter.fillRect(QRectF(box.left() + index * step, box.bottom() - height, max(1, step - 3), height), QColor(ACCENT))
            return
        known = [value for value in values if value is not None]
        low, high = min(known), max(known)
        span = high - low or max(high, 1)
        painter.setPen(QPen(QColor(ACCENT), 1.6))
        previous = None
        for index, value in enumerate(values):
            if value is None:
                previous = None
                continue
            point = QPointF(box.left() + 2 + index * (box.width() - 4) / max(1, len(values) - 1),
                            box.center().y() if low == high else box.bottom() - 3 - (value - low) / span * (box.height() - 6))
            if previous is not None:
                painter.drawLine(previous, point)
            else:
                painter.drawEllipse(point, 1.5, 1.5)
            previous = point
        if previous is not None:
            painter.setBrush(QColor(ACCENT))
            painter.drawEllipse(previous, 2, 2)


class SummaryMetric(QWidget):
    def __init__(self, title, kind):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        frame, content = card()
        layout.addWidget(frame)
        content.addWidget(label(title, "dashboardMuted"))
        self.value = label("—", "dashboardPercent")
        self.visual = MiniTrend(kind)
        self.note = label("Нет данных", "dashboardMuted", wrap=True)
        content.addWidget(self.value)
        content.addWidget(self.visual)
        content.addWidget(self.note)


def logo_path():
    return asset_path("lolhelper-logo.png")


def set_portrait(widget, image, fallback):
    if image.isNull():
        widget.setText(fallback)
    else:
        widget.setPixmap(image.scaled(widget.contentsRect().size(), Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation))


def card(role="dashboardPanel"):
    frame, contents = panel(role)
    contents.setContentsMargins(19, 15, 19, 15)
    contents.setSpacing(9)
    return frame, contents


class ProfileName(QLabel):
    """Переносит длинный Riot ID даже без пробелов, оставляя исходный текст доступным Qt."""
    def __init__(self, role):
        super().__init__()
        self.setProperty("role", role)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setWordWrap(True)

    def heightForWidth(self, width):
        return self.fontMetrics().boundingRect(QRect(0, 0, max(1, width), 10000),
                                               Qt.TextFlag.TextWrapAnywhere, self.text()).height()

    def paintEvent(self, event):
        if self.fontMetrics().horizontalAdvance(self.text()) <= self.width():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(self.contentsRect(), int(self.alignment()) | int(Qt.TextFlag.TextWrapAnywhere), self.text())


class ProfileCard(QWidget):
    def __init__(self, artwork):
        super().__init__()
        self.artwork = artwork
        self.image_url = ""
        self.initials = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        frame, contents = card("dashboardProfile")
        layout.addWidget(frame)
        contents.addWidget(label("Игровой профиль", "dashboardEyebrow"))
        contents.addStretch()
        identity = QHBoxLayout()
        identity.setSpacing(14)
        self.avatar = icon_label(64, "dashboardAvatar")
        self.avatar.setContentsMargins(2, 2, 2, 2)
        identity.addWidget(self.avatar)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        self.name = ProfileName("dashboardProfileName")
        self.subline = label("", "dashboardMuted", wrap=True)
        texts.addWidget(self.name)
        texts.addWidget(self.subline)
        identity.addLayout(texts, 1)
        contents.addLayout(identity)
        contents.addStretch()
        artwork.changed.connect(self.paint_art)

    def populate(self, profile, patch):
        riot_id = profile.get("riot") or ""
        name, _, tag = riot_id.partition("#")
        level = profile.get("level")
        details = [part for part in (f"#{tag}" if tag else "", "EUW" if profile else "",
                                     f"Уровень {level}" if type(level) is int else "") if part]
        self.name.setText(name or ("Профиль загружается" if profile else "Ожидаем профиль"))
        self.subline.setText("  ·  ".join(details) if details else "Подключитесь к клиенту League of Legends")
        icon = profile.get("icon")
        self.image_url = f"{DDRAGON}/cdn/{patch}/img/profileicon/{icon}.png" if type(icon) is int and patch else ""
        self.initials = name[:2].upper() or "—"
        self.paint_art()

    def paint_art(self):
        set_portrait(self.avatar, self.artwork.image(self.image_url), self.initials)


class RankCard(QWidget):
    def __init__(self, title):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        frame, contents = card()
        layout.addWidget(frame)
        contents.setContentsMargins(16, 13, 16, 13)
        self.blocks = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.blocks.setSpacing(18)
        contents.addLayout(self.blocks)
        identity = QHBoxLayout()
        identity.setSpacing(10)
        self.emblem = icon_label(64, "")
        identity.addWidget(self.emblem)
        names = QVBoxLayout()
        names.setSpacing(1)
        names.addWidget(label(title, "dashboardEyebrow"))
        self.rank = label("", "dashboardRankName", wrap=True)
        names.addWidget(self.rank)
        self.lp = label("", "rankPoints")
        names.addWidget(self.lp)
        identity.addLayout(names, 1)
        self.blocks.addLayout(identity, 4)

        metrics = QHBoxLayout()
        metrics.setSpacing(18)
        self.metrics, self.bars = [], []
        for period in ("За сезон", "За 7 дней"):
            column = QVBoxLayout()
            column.setSpacing(3)
            column.addWidget(label(period, "dashboardMuted"))
            percent = label("", "dashboardPercent")
            percent.setAccessibleName("Доля побед " + period.lower())
            note = label("", "dashboardMuted", wrap=True)
            bar = ResultBar()
            column.addWidget(percent)
            column.addWidget(bar)
            column.addWidget(note)
            self.metrics.append((percent, note))
            self.bars.append(bar)
            metrics.addLayout(column, 1)
        self.blocks.addLayout(metrics, 6)

    def reflow(self, width):
        stacked = width < 510
        self.blocks.setDirection(QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight)
        self.blocks.setSpacing(10 if stacked else 18)

    def populate(self, data, week):
        name = RANK_NAMES.get(data.get("tier"))
        self.rank.setText(" ".join(filter(None, (name, data.get("div")))) if name else
                          {"unranked": "Без ранга", "provisional": "Калибровка"}.get(data.get("state"), "Ранг недоступен"))
        self.emblem.setVisible(bool(name))
        set_portrait(self.emblem, rank_emblem(data.get("tier")), "")
        self.lp.setVisible(type(data.get("lp")) is int)
        if type(data.get("lp")) is int:
            self.lp.setText(f"{data['lp']} LP")
        wins, losses = data.get("w"), data.get("l")
        total = wins + losses if type(wins) is int and type(losses) is int else None
        self.set_metric(0, wins, total, total is not None)
        self.set_metric(1, week.get("wins"), week.get("games"), week.get("complete", False))

    def set_metric(self, index, wins, total, complete):
        percent, note = self.metrics[index]
        if total:
            self.bars[index].set_results(wins, total - wins)
            rate = f"{100 * wins / total:.1f}".replace(".", ",")
            percent.setText(f"{rate}%")
            note.setText(f"{wins} В · {total - wins} П" if complete else f"{wins} В · {total - wins} П · частично")
        else:
            self.bars[index].set_results(0, 0)
            percent.setText("—")
            note.setText("Нет матчей" if complete else "Нет данных")


class MatchCard(QWidget):
    def __init__(self, artwork, item, open_review):
        super().__init__()
        self.artwork = artwork
        self.item = item
        self.match_id = item["id"]
        self.review = None
        self.setMinimumHeight(84)
        self.splash = QPixmap()
        self.portrait = QPixmap()
        champion = item.get("champion") or "Неизвестный чемпион"
        key, patch = item.get("portrait"), item.get("assetVersion")
        self.splash_url = f"{DDRAGON}/cdn/img/champion/splash/{key}_0.jpg" if key else ""
        self.portrait_url = f"{DDRAGON}/cdn/{patch}/img/champion/{key}.png" if key and patch else ""
        self.initials = champion[:2].upper() if key else "—"
        win = match_result(item)
        color = GOOD if win is True else BAD if win is False else MUTED
        self.edge = QColor(color)

        self.row = QGridLayout(self)
        self.row.setContentsMargins(16, 10, 16, 10)
        self.row.setHorizontalSpacing(14)
        self.row.setVerticalSpacing(10)
        self.icon = icon_label(54, "dashboardAvatar")
        self.icon.setContentsMargins(2, 2, 2, 2)
        self.row.addWidget(self.icon, 0, 0)
        details = QVBoxLayout()
        details.setSpacing(3)
        title = QHBoxLayout()
        title.setSpacing(10)
        title.addWidget(label(champion, "dashboardMatchName", wrap=True))
        outcome = "Ремейк" if item.get("remake") else "Победа" if win is True else "Поражение" if win is False else "Нет результата"
        result = label(outcome, "dashboardOutcome")
        result.setStyleSheet(f"color: {color};")
        title.addWidget(result)
        title.addStretch()
        details.addLayout(title)
        queue = item.get("queue")
        date = QDateTime.fromMSecsSinceEpoch(item["playedAt"]).toString("dd.MM, HH:mm") if item.get("playedAt") else ""
        duration = item.get("duration")
        pretty_duration = f"{duration // 60}:{duration % 60:02}" if type(duration) is int and duration > 0 else ""
        context = "  ·  ".join(filter(None, (QUEUE_NAMES.get(queue, "Другой режим"), date, pretty_duration)))
        details.addWidget(label(context, "dashboardMatchMeta", wrap=True))
        self.row.addLayout(details, 0, 1)
        self.row.setColumnStretch(1, 5)

        kda = match_kda(item)
        self.kda = self.stat("KDA", " / ".join(map(str, kda)) if kda else "—")
        self.cs = self.stat("Фарм", self.number(item.get("cs")))
        self.damage = self.stat("Урон", self.number(item.get("damage")))
        self.metrics = QWidget()
        stats = QHBoxLayout(self.metrics)
        stats.setContentsMargins(0, 0, 0, 0)
        stats.setSpacing(14)
        for stat in (self.kda, self.cs, self.damage):
            stats.addWidget(stat, 1, Qt.AlignmentFlag.AlignVCenter)
        self.stacked = None
        self.set_compact(1000)
        if queue == 420:
            self.review = button("Разбор", lambda: open_review(self.match_id), "dashboardReview")
            self.review.setAccessibleName(f"Разбор матча · {champion} · {date}")
            self.review.setIcon(navigation_icon("external"))
            self.row.addWidget(self.review, 0, 3, Qt.AlignmentFlag.AlignVCenter)
        else:
            self.row.addWidget(QWidget(), 0, 3)
        self.row.setColumnMinimumWidth(3, 96)
        artwork.changed.connect(self.paint_art)
        self.paint_art()

    @staticmethod
    def number(value):
        return f"{value:,}".replace(",", " ") if type(value) is int else "—"

    @staticmethod
    def stat(title, value):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        layout.addWidget(label(value, "dashboardMatchStat"))
        layout.addWidget(label(title, "dashboardMatchMeta"))
        return widget

    def set_compact(self, width):
        stacked = width < 790
        if stacked == self.stacked:
            return
        self.stacked = stacked
        self.row.removeWidget(self.metrics)
        self.row.setColumnStretch(2, 0 if stacked else 6)
        if stacked:
            self.row.addWidget(self.metrics, 1, 0, 1, 4)
        else:
            self.row.addWidget(self.metrics, 0, 2)

    def paint_art(self):
        if self.splash.isNull() and self.splash_url:
            self.splash = self.artwork.image(self.splash_url)
            if not self.splash.isNull():
                self.update()
        if self.portrait.isNull():
            self.portrait = self.artwork.image(self.portrait_url)
            set_portrait(self.icon, self.portrait, self.initials)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        bounds = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        border = QPainterPath()
        border.addRoundedRect(bounds, 12, 12)
        painter.setClipPath(border)
        painter.fillRect(bounds, QColor(PANEL))
        if not self.splash.isNull():
            target = QRectF(bounds.width() * 0.36, 0, bounds.width() * 0.64, bounds.height())
            scale = max(target.width() / self.splash.width(), target.height() / self.splash.height())
            width, height = target.width() / scale, target.height() / scale
            source = QRectF((self.splash.width() - width) * 0.62, (self.splash.height() - height) * 0.30, width, height)
            painter.drawPixmap(target, self.splash, source)
            fade = QLinearGradient(target.topLeft(), target.topRight())
            fade.setColorAt(0, QColor(PANEL))
            middle, end = QColor(PANEL), QColor(PANEL)
            middle.setAlpha(200)
            end.setAlpha(210)
            fade.setColorAt(0.48, middle)
            fade.setColorAt(1, end)
            painter.fillRect(target, fade)
        wash = QLinearGradient(0, 0, bounds.width() * .42, 0)
        tint = QColor(self.edge)
        tint.setAlpha(24)
        wash.setColorAt(0, tint)
        tint.setAlpha(0)
        wash.setColorAt(1, tint)
        painter.fillRect(bounds, wash)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(LINE)))
        painter.drawPath(border)


class MatchList(QWidget):
    def __init__(self, artwork, open_review, *, overview=False, open_history=None, open_latest=None):
        super().__init__()
        self.artwork, self.open_review, self.overview = artwork, open_review, overview
        self.limit = OVERVIEW_MATCHES if overview else HISTORY_PAGE
        self.visible_limit = self.limit
        self.matches = []
        self.filtered_matches = []
        self.exact_champion = None
        self.has_more = False
        self.available = False
        self.rows = []
        self.compact_width = 1000
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        if overview:
            header = self.header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
            header.addWidget(label("Последние матчи", "dashboardSection", wrap=True), 1)
            self.latest = button("Последний разбор", open_latest, "dashboardReview")
            self.history = button("Вся история", open_history, "dashboardReview")
            actions = QHBoxLayout()
            actions.addWidget(self.latest)
            actions.addWidget(self.history)
            header.addLayout(actions)
            header.setSpacing(6)
            layout.addLayout(header)
        else:
            self.filters = QBoxLayout(QBoxLayout.Direction.LeftToRight)
            self.filters.setSpacing(8)
            self.filter_champion = QLineEdit()
            self.filter_champion.setPlaceholderText("Поиск чемпиона")
            self.filter_champion.setAccessibleName("Поиск чемпиона в загруженной истории")
            self.filter_champion.setClearButtonEnabled(True)
            self.filter_result = QComboBox()
            self.filter_result.setAccessibleName("Результат матча")
            for text, value in (("Все результаты", "all"), ("Победы", "win"), ("Поражения", "loss")):
                self.filter_result.addItem(text, value)
            self.filter_queue = QComboBox()
            self.filter_queue.setAccessibleName("Режим матча")
            self.filter_queue.addItem("Все режимы", "all")
            for field in (self.filter_champion, self.filter_result, self.filter_queue):
                field.setProperty("role", "dashboardQueue")
                self.filters.addWidget(field, 2 if field is self.filter_champion else 1)
            layout.addLayout(self.filters)
            results = QHBoxLayout()
            results.setSpacing(12)
            self.matched = label("", "dashboardMuted")
            self.winrate = label("", "journalStatValue")
            self.results = ResultBar(8)
            self.results.setMaximumWidth(320)
            self.outcomes = label("", "dashboardMuted", wrap=True)
            results.addWidget(self.matched)
            results.addStretch()
            results.addWidget(self.winrate)
            results.addWidget(self.results, 2)
            results.addWidget(self.outcomes)
            layout.addLayout(results)
            self.filter_champion.textChanged.connect(self.search_edited)
            self.filter_champion.textEdited.connect(self.release_exact_filter)
            self.filter_result.currentIndexChanged.connect(self.apply_filters)
            self.filter_queue.currentIndexChanged.connect(self.apply_filters)
        self.cards = QVBoxLayout()
        self.cards.setSpacing(8)
        layout.addLayout(self.cards)
        self.empty = label("", "dashboardMuted", wrap=True)
        layout.addWidget(self.empty)
        self.more = button("Показать ещё", self.show_more, "dashboardReview")
        layout.addWidget(self.more, alignment=Qt.AlignmentFlag.AlignLeft)
        self.count = label("", "dashboardMuted", wrap=True)
        layout.addWidget(self.count)

    def populate(self, matches, available, has_more=False):
        self.matches = [row for row in matches if history_match(row)]
        self.has_more, self.available = bool(has_more), bool(available)
        if not self.overview:
            selected = self.filter_queue.currentData()
            available_queues = {item["queue"] for item in self.matches}
            groups = [key for key, queues in QUEUE_GROUPS.items() if queues & available_queues]
            choices = sorted(available_queues) + groups
            current = [self.filter_queue.itemData(index) for index in range(1, self.filter_queue.count())]
            if choices != current:
                self.filter_queue.blockSignals(True)
                self.filter_queue.clear()
                self.filter_queue.addItem("Все режимы", "all")
                for queue in choices:
                    if queue in QUEUE_GROUPS:
                        name = MODES[queue.split(":")[1]][0] + " · все очереди"
                    else:
                        name = QUEUE_NAMES.get(queue, f"Режим {queue}")
                        if any(queue in QUEUE_GROUPS[g] for g in groups):
                            name += f" · {queue}"
                    self.filter_queue.addItem(name, queue)
                self.filter_queue.setCurrentIndex(max(0, self.filter_queue.findData(selected)))
                self.filter_queue.blockSignals(False)
        self.render_matches()

    def filter_state(self):
        queue = self.filter_queue.currentData() if not self.overview else "all"
        return {"champion": self.filter_champion.text() if not self.overview else "",
                "exactChampion": self.exact_champion,
                "result": self.filter_result.currentData() if not self.overview else "all",
                "queue": queue, "queueIds": sorted(queue_ids(queue)),
                "loaded": len(self.matches), "matched": len(self.filtered_matches), "shown": len(self.rows),
                "hasMore": self.has_more, "available": self.available, "pageSize": HISTORY_PAGE,
                "requested": self.limit, "incomplete": self.has_more}

    def set_champion_filter(self, key):
        if not self.overview:
            self.filter_champion.setText(str(key or ""))
            self.release_exact_filter()

    def search_edited(self):
        self.exact_champion = None
        self.filter_champion.setToolTip("")
        self.apply_filters()

    def release_exact_filter(self):
        # Ручная замена выделенного текста тем же ключом не меняет textChanged.
        if self.exact_champion:
            self.search_edited()

    def select_champion(self, key, mode):
        queues = MODES[mode][1] if mode in MODES else set()
        queue = f"mode:{mode}" if len(queues) > 1 else next(iter(queues), "all")
        index = self.filter_queue.findData(queue)
        if index < 0:
            return
        with QSignalBlocker(self.filter_champion), QSignalBlocker(self.filter_queue), QSignalBlocker(self.filter_result):
            self.exact_champion = key
            self.filter_champion.setText(key)
            self.filter_champion.setToolTip("Выбран один чемпион. Измените текст для поиска по части имени.")
            self.filter_queue.setCurrentIndex(index)
            self.filter_result.setCurrentIndex(0)
        self.apply_filters()

    def apply_filters(self):
        self.visible_limit = OVERVIEW_MATCHES if self.overview else HISTORY_PAGE
        self.render_matches()

    def render_matches(self):
        state = self.filter_state()
        self.filtered_matches = filter_matches(self.matches, state["champion"], state["result"], state["queue"],
                                               exact_champion=state["exactChampion"])
        if not self.overview:
            summary = summarize_matches(self.filtered_matches, "all", available=self.available)
            self.matched.setText(f"Матчи: {summary['games']} из {len(self.matches)}")
            rate = summary["winrate"]
            self.winrate.setText(f"{rate:.1f}% побед".replace(".", ",") if rate is not None else "Нет результатов")
            self.results.set_results(summary["wins"], summary["losses"])
            self.outcomes.setText(f"{summary['wins']} В  ·  {summary['losses']} П")
            self.matched.setVisible(bool(self.matches))
            self.winrate.setVisible(bool(self.filtered_matches))
            self.results.setVisible(rate is not None)
            self.outcomes.setVisible(rate is not None)
        desired = self.filtered_matches[:self.visible_limit]
        if desired != [row.item for row in self.rows]:
            self.replace_rows(desired)
        if not self.matches:
            text = "В истории пока нет матчей." if self.available else "История появится после подключения к клиенту."
        else:
            text = "В загруженных матчах совпадений нет. Измените фильтры или загрузите ещё матчи." if self.has_more else "В загруженных матчах совпадений нет."
        self.empty.setText(text)
        self.empty.setVisible(not self.filtered_matches)
        suffix = " · История загружена частично" if self.has_more else ""
        self.count.setText(f"Показано {len(self.rows)} из {len(self.filtered_matches)} · Загружено матчей: {len(self.matches)}{suffix}")
        self.count.setVisible(not self.overview and bool(self.matches or self.available))
        self.update_more()

    def show_more(self):
        if self.overview:
            return
        self.visible_limit += HISTORY_PAGE
        if len(self.filtered_matches) <= len(self.rows) and self.has_more:
            self.limit = max(self.limit + HISTORY_PAGE, len(self.matches) + HISTORY_PAGE)
        else:
            self.limit = max(self.limit, self.visible_limit)
        self.render_matches()

    def update_more(self):
        pending_loaded = len(self.filtered_matches) > self.visible_limit
        self.more.setText("Показать ещё" if pending_loaded else "Загрузить ещё матчи")
        self.more.setVisible(not self.overview and (self.has_more or pending_loaded))
        self.update_focus_order()

    def update_focus_order(self):
        controls = [row.review for row in self.rows if row.review is not None]
        controls.append(self.more)
        # Keep the list at its existing place in the window's focus chain.
        anchor = self.history if self.overview else self.more.previousInFocusChain()
        while not self.overview and anchor is not self.more and (self.isAncestorOf(anchor)
                                                                or not anchor.focusPolicy() & Qt.FocusPolicy.TabFocus):
            anchor = anchor.previousInFocusChain()
        if anchor is not self.more:
            controls.insert(0, anchor)
        for before, after in zip(controls, controls[1:]):
            QWidget.setTabOrder(before, after)

    def replace_rows(self, matches):
        existing = {row.match_id: row for row in self.rows}
        focused = next((row for row in self.rows if row.review and row.review.hasFocus()), None)
        replacement = None
        for row in self.rows:
            self.cards.removeWidget(row)
        self.rows.clear()
        for item in matches:
            row = existing.get(item["id"])
            if row is not None and row.item == item:
                existing.pop(row.match_id)
                self.cards.addWidget(row)
                self.rows.append(row)
            else:
                added = self.add_row(item)
                if row is focused and focused is not None:
                    replacement = added
        for row in existing.values():
            row.setProperty("automationRetired", True)
            row.hide()
            row.deleteLater()
        if replacement and replacement.review and self.isVisible():
            replacement.show()
            replacement.review.setFocus(Qt.FocusReason.OtherFocusReason)

    def add_rows(self):
        for item in self.filtered_matches[len(self.rows):self.visible_limit]:
            self.add_row(item)

    def add_row(self, item):
        row = MatchCard(self.artwork, item, self.open_review)
        if row.review is not None:
            scope = "overview" if self.overview else "history"
            row.review.setProperty("automationId", f"{scope}_match_{row.match_id}_review")
            row.review.setAccessibleName(f"Разбор матча {row.match_id}")
        row.set_compact(self.compact_width)
        self.cards.addWidget(row)
        self.rows.append(row)
        return row

    def reflow(self, width):
        self.compact_width = width
        if self.overview:
            self.header.setDirection(QBoxLayout.Direction.TopToBottom if width < 500 else QBoxLayout.Direction.LeftToRight)
        else:
            self.filters.setDirection(QBoxLayout.Direction.TopToBottom if width < 600 else QBoxLayout.Direction.LeftToRight)
        for row in self.rows:
            row.set_compact(width)


class Dashboard(QWidget):
    def __init__(self, artwork, open_review, open_history, open_latest):
        super().__init__()
        self.data = {}
        self.profile_external = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.connection_panel, self.connection_row = card()
        connection = QVBoxLayout()
        connection.setSpacing(4)
        self.connection_row.addLayout(connection, 1)
        self.connection_title = label("", "dashboardSection", wrap=True)
        self.connection_message = label("", "captionStrong", wrap=True)
        self.connection_hint = label("", "caption", wrap=True)
        for item in (self.connection_title, self.connection_message, self.connection_hint):
            connection.addWidget(item)
        self.connection_actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.retry = button("Повторить подключение", lambda: None, "tab")
        self.builds = button("Посмотреть сборки", lambda: None, "primary")
        self.voice = button("Проверить голос", lambda: None, "tab")
        for item in (self.retry, self.builds, self.voice):
            self.connection_actions.addWidget(item)
        self.connection_row.addLayout(self.connection_actions)
        layout.addWidget(self.connection_panel)
        self.profile_area = QWidget()
        self.top = QGridLayout(self.profile_area)
        self.top.setContentsMargins(0, 0, 0, 0)
        self.top.setSpacing(14)
        self.profile = ProfileCard(artwork)
        self.ranks = {"solo": RankCard("Solo/Duo"), "flex": RankCard("Flex")}
        layout.addWidget(self.profile_area)

        self.charts_area = QWidget()
        self.charts = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.charts_area)
        self.charts.setContentsMargins(0, 0, 0, 0)
        self.charts.setSpacing(14)
        trend_panel, trend = card()
        self.trend_panel = trend_panel
        trend_header = QHBoxLayout()
        trend_header.addWidget(label("Изменение ранга", "dashboardSection", wrap=True), 1)
        self.queue = QComboBox()
        self.queue.setProperty("role", "dashboardQueue")
        self.queue.addItem("Solo/Duo", "solo")
        self.queue.addItem("Flex", "flex")
        self.queue.currentIndexChanged.connect(self.paint_trend)
        trend_header.addWidget(self.queue)
        trend.addLayout(trend_header)
        self.season = label("Сезон", "dashboardMuted")
        trend.addWidget(self.season)
        self.trend = RankChart()
        trend.addWidget(self.trend)
        self.charts.addWidget(trend_panel, 3)

        activity_panel, activity = card()
        self.activity_panel = activity_panel
        activity.addWidget(label("Активность за месяц", "dashboardSection"))
        self.month = label("", "dashboardMuted", wrap=True)
        activity.addWidget(self.month)
        self.activity = MonthChart()
        activity.addWidget(self.activity)
        self.charts.addWidget(activity_panel, 2)
        layout.addWidget(self.charts_area)

        self.matches = MatchList(artwork, open_review, overview=True, open_history=open_history, open_latest=open_latest)
        layout.addWidget(self.matches)
        summary_header = QHBoxLayout()
        summary_header.addWidget(label("Текущая форма", "dashboardSection"), 1)
        self.summary_period = QComboBox()
        self.summary_period.setProperty("role", "dashboardQueue")
        self.summary_period.setAccessibleName("Период сводки матчей")
        self.summary_period.addItem("Последние 20", "recent")
        self.summary_period.addItem("Все загруженные", "all")
        self.summary_period.currentIndexChanged.connect(self.paint_summary)
        summary_header.addWidget(self.summary_period)
        layout.addLayout(summary_header)
        self.summary_area = QWidget()
        self.summary_grid = QGridLayout(self.summary_area)
        self.summary_grid.setContentsMargins(0, 0, 0, 0)
        self.summary_grid.setSpacing(12)
        self.summary_cards = {"winrate": SummaryMetric("Победы", "win"),
                              "kda": SummaryMetric("KDA", "kda"),
                              "csPerMinute": SummaryMetric("Фарм / мин", "csPerMinute"),
                              "games": SummaryMetric("Матчи", "games")}
        self.summary_columns = None
        layout.addWidget(self.summary_area)
        self.summary_note = label("", "dashboardMuted", wrap=True)
        layout.addWidget(self.summary_note)
        self.columns = None
        self.card_keys = None
        self.reflow(1000)
        self.paint_summary()

    def populate(self, data, connection=None):
        data = journal_profile(data)
        self.data = data
        info = connection or connection_view({"homeProfile": data, "phase": "offline"})
        self.connection_title.setText(info["title"])
        self.connection_message.setText(info["message"])
        self.connection_hint.setText(info["hint"])
        self.connection_hint.setVisible(bool(info["hint"]))
        ready = info.get("state") == "ready"
        self.connection_title.setVisible(not ready and not info.get("profileCached"))
        for item in (self.builds, self.voice):
            item.setVisible(not ready)
        self.connection_panel.setVisible(not ready or info.get("history") in {"cached", "unavailable"})
        self.retry.setEnabled(not info.get("refreshing", False))
        self.retry.setVisible(info.get("state") != "ready")
        has_profile = bool(data.get("profile"))
        self.profile_area.setVisible(has_profile)
        for key, widget in self.ranks.items():
            widget.setVisible(has_profile and bool(data.get("ranks", {}).get(key)))
        self.reflow(getattr(self, "content_width", 1000))
        self.trend_panel.setVisible(any(data.get("trend", {}).values()))
        self.activity_panel.setVisible(bool(data.get("month", {}).get("available")))
        self.charts_area.setVisible(not self.trend_panel.isHidden() or not self.activity_panel.isHidden())
        self.matches.setVisible(bool(data.get("matches")) or bool(data.get("historyAvailable")))
        self.profile.populate(data.get("profile", {}), data.get("assetVersion"))
        for key, widget in self.ranks.items():
            widget.populate(data.get("ranks", {}).get(key, {}), data.get("weekly", {}).get(key, {}))
        month = data.get("month", {})
        if month:
            amount = sum(month.get("days", {}).values())
            month_name = MONTHS[month["month"] - 1]
            if month.get("available"):
                text = f"{month_name}  ·  Матчей: {amount}"
                if not month.get("complete"):
                    text += "  ·  Частичные данные"
            else:
                text = f"{month_name}  ·  История недоступна"
        else:
            text = "Матчи по дням"
        self.month.setText(text)
        self.activity.set_data(month)
        self.matches.populate(data.get("matches", []), data.get("historyAvailable", False))
        self.paint_trend()
        self.paint_summary()

    def summary_model(self, period=None):
        return summarize_matches(self.data.get("matches", []), period or self.summary_period.currentData(),
                                 available=self.data.get("historyAvailable", False),
                                 has_more=self.data.get("historyHasMore", False))

    def paint_summary(self):
        model = self.summary_model()
        self.summary_area.setVisible(bool(model["games"]))
        for key, metric in self.summary_cards.items():
            value = model[key]
            if value is None:
                text = "—"
            elif key == "games":
                text = str(value)
            else:
                decimals = 1 if key in {"winrate", "csPerMinute"} else 2
                text = f"{value:.{decimals}f}".rstrip("0").rstrip(".").replace(".", ",")
                if key == "winrate":
                    text += "%"
            metric.value.setText(text)
            trend = model["trends"]["win" if key == "winrate" else key]
            metric.visual.set_data([day["games"] for day in trend] if key == "games" else trend)
            samples = model[{"winrate": "resultGames", "kda": "kdaGames", "csPerMinute": "csPerMinuteGames", "games": "games"}[key]]
            metric.note.setText(f"Данные: {samples} из {model['games']} матчей" if key != "games" else "По дням · последние 20 игр")
            metric.visual.setAccessibleName(f"{metric.value.text()} · {metric.note.text()}")
        scope = "Последние 20" if model["period"] == "recent" else "Все загруженные"
        note = f"{scope} · Выборка: {model['games']} · Победы: {model['wins']} · Поражения: {model['losses']}"
        if model["resultGames"] < model["games"]:
            note += f" · Результат неизвестен: {model['games'] - model['resultGames']}"
        if model["hasMore"]:
            note += " · История загружена частично"
        if not model["historyAvailable"] and not model["games"]:
            note = "Сводка появится после загрузки истории матчей."
        self.summary_note.setText(note + " · Мини-графики: до 20 последних загруженных игр" if model["games"] else note)

    def set_profile_external(self, external):
        self.profile_external = bool(external)
        self.card_keys = None
        self.reflow(getattr(self, "content_width", 1000))

    def paint_trend(self):
        period = self.data.get("range", ())
        queue = self.queue.currentData()
        points = self.data.get("trend", {}).get(queue, ())
        caption = f"Сезон {QDateTime.fromMSecsSinceEpoch(period[0]).date().year()}" if period else "Сезон"
        self.season.setText(f"{caption}  ·  Замеров: {len(points)}" if points else caption)
        self.trend.set_data(points, period, self.data.get("ranks", {}).get(queue, {}))

    def reflow(self, width):
        self.content_width = width
        inline = width >= 1050 and bool(self.data.get("matches"))
        self.connection_row.setDirection(QBoxLayout.Direction.LeftToRight if inline else QBoxLayout.Direction.TopToBottom)
        inset = 10 if inline else 15
        self.connection_row.setContentsMargins(16, inset, 16, inset)
        self.connection_actions.setDirection(QBoxLayout.Direction.TopToBottom if width < 660 else QBoxLayout.Direction.LeftToRight)
        columns = 3 if width >= 880 else 2 if width >= 590 else 1
        self.matches.reflow(width)
        summary_columns = 4 if width >= 880 else 2 if width >= 460 else 1
        if self.summary_columns != summary_columns:
            self.summary_columns = summary_columns
            for widget in self.summary_cards.values():
                self.summary_grid.removeWidget(widget)
            for index, widget in enumerate(self.summary_cards.values()):
                self.summary_grid.addWidget(widget, index // summary_columns, index % summary_columns)
            for index in range(4):
                self.summary_grid.setColumnStretch(index, int(index < summary_columns))
        self.profile.setVisible(not self.profile_external)
        card_keys = tuple(key for key in self.ranks if self.data.get("ranks", {}).get(key))
        rank_columns = min(columns, len(card_keys) + int(not self.profile_external))
        for key in card_keys:
            self.ranks[key].reflow((width + self.top.spacing()) // rank_columns - self.top.spacing())
        if columns == self.columns and card_keys == self.card_keys:
            return
        self.columns = columns
        self.card_keys = card_keys
        for widget in (self.profile, *self.ranks.values()):
            self.top.removeWidget(widget)
        cards = [*(() if self.profile_external else (self.profile,)), *(self.ranks[key] for key in card_keys)]
        if columns == 2 and len(cards) == 3:
            self.top.addWidget(self.profile, 0, 0, 1, 2)
            self.top.addWidget(cards[1], 1, 0)
            self.top.addWidget(cards[2], 1, 1)
        else:
            for index, widget in enumerate(cards):
                self.top.addWidget(widget, index // columns, index % columns)
        for index in range(3):
            self.top.setColumnStretch(index, int(index < min(columns, len(cards))))
        direction = QBoxLayout.Direction.LeftToRight if columns == 3 else QBoxLayout.Direction.TopToBottom
        self.charts.setDirection(direction)
