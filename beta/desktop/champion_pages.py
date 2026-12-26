"""Журнал чемпионов и рейтинги по режимам."""
from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QIcon, QPainter
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import QComboBox, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QProgressBar, QVBoxLayout, QWidget

from artwork import asset_path
from dashboard_charts import ResultBar
from desktop.champion_stats import CHAMPIONS, MODES, SOURCES, mode_matches, parse_tiers, personal_tiers, synergy_rows
from home import set_portrait
from journal_pages import ChampionsPage, display
from widgets import button, icon_label, label
from worker import DDRAGON

PAGE_SIZE = 10
TIER_LIMIT = 5_000_000
ROLES = {"top": "Топ", "jungle": "Лес", "middle": "Мид", "bottom": "Стрелок", "support": "Поддержка"}


def control(widget, key, title):
    widget.setAccessibleName(title)
    widget.setProperty("automationId", key)
    return widget


def choice(choices, key, title):
    widget = control(QComboBox(), key, title)
    for value, name in choices.items():
        widget.addItem(name, value)
    return widget


def amount(value):
    return f"{value:,}".replace(",", " ")


class ModeMenu(QComboBox):
    """Небольшая стрелка у вкладки. Список и выбор совпадают с полем на странице."""
    def __init__(self, owner, key, title):
        super().__init__()
        self.owner, self.key = owner, key
        control(self, "menu_" + key + "_section", "Разделы · " + title)
        self.setToolTip(self.accessibleName())
        self.setProperty("role", "modeMenu")
        self.setFixedSize(26, 38)
        self.setMaxVisibleItems(12)
        self.view().setMinimumWidth(230)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.arrow = QIcon(str(asset_path("journal/chevron-down.svg")))

    def bind(self, target):
        self.target = target
        for i in range(target.count()):
            self.addItem(target.itemText(i), target.itemData(i))
        target.currentIndexChanged.connect(self.reflect)
        self.currentIndexChanged.connect(self.select_mode)
        self.activated.connect(self.select_mode)

    def reflect(self, index):
        with QSignalBlocker(self):
            self.setCurrentIndex(index)

    def showPopup(self):
        self.view().setMinimumHeight(self.count() * self.view().sizeHintForRow(0) + 6)
        super().showPopup()
        self.view().scrollToTop()

    def select_mode(self, index):
        self.target.setCurrentIndex(index)
        if self.owner.home_page != self.key:
            self.owner.show_home_page(self.key)

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.hasFocus() or self.underMouse():
            painter.fillRect(self.rect(), self.palette().mid())
        self.arrow.paint(painter, 5, 11, 16, 16)


class RankingTable(QWidget):
    """Показываем только одну страницу и не скачиваем портреты остальных чемпионов."""
    def __init__(self, owner, prefix):
        super().__init__()
        self.owner = owner
        self.page = 0
        self.rows, self.visible, self.portraits = [], [], []
        self.kind = ""
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        self.note = label("", "dashboardMuted", wrap=True)
        box.addWidget(self.note)
        self.empty = label("", "captionStrong", wrap=True)
        box.addWidget(self.empty)
        self.frame = QFrame()
        self.frame.setProperty("role", "dashboardPanel")
        self.grid = QGridLayout(self.frame)
        self.grid.setContentsMargins(14, 12, 14, 12)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(11)
        self.grid.setColumnStretch(2, 3)
        self.grid.setColumnStretch(3, 2)
        self.grid.setColumnStretch(4, 1)
        box.addWidget(self.frame)
        line = QHBoxLayout()
        self.prev = control(button("Назад", lambda: self.move(-1), "tab"), prefix + "_prev", "Предыдущая страница")
        self.next = control(button("Далее", lambda: self.move(1), "tab"), prefix + "_next", "Следующая страница")
        self.counter = label("", "captionStrong")
        line.addWidget(self.prev)
        line.addWidget(self.counter)
        line.addWidget(self.next)
        line.addStretch()
        box.addLayout(line)
        owner.artwork.changed.connect(self.paint_art)

    def populate(self, kind, rows, note, empty, reset=False):
        self.note.setText(note)
        self.empty.setText(empty)
        if not reset and self.kind == kind and self.rows == rows:
            return
        self.kind, self.rows = kind, rows
        self.page = 0 if reset else min(self.page, max(0, (len(rows) - 1) // PAGE_SIZE))
        self.draw()

    def move(self, delta):
        self.page += delta
        self.draw()
        self.owner.scroll.verticalScrollBar().setValue(0)

    def add_portrait(self, i, col, key, name):
        icon = icon_label(38, "dashboardAvatar")
        icon.setAccessibleName(name)
        self.portraits.append((icon, key, name))
        self.grid.addWidget(icon, i, col)

    def paint_art(self):
        patch = getattr(self.owner.companion, "catalog", {}).get("patch")
        for icon, key, name in self.portraits:
            url = f"{DDRAGON}/cdn/{patch}/img/champion/{key}.png" if patch else ""
            set_portrait(icon, self.owner.artwork.image(url), name[:2])

    def draw(self):
        start = self.page * PAGE_SIZE
        self.visible = self.rows[start:start + PAGE_SIZE]
        self.portraits = []
        while self.grid.count():
            old = self.grid.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.empty.setVisible(not self.rows)
        self.frame.setVisible(bool(self.rows))
        pages = (len(self.rows) + PAGE_SIZE - 1) // PAGE_SIZE
        self.counter.setText(f"{self.page + 1} / {pages}")
        for item in (self.prev, self.counter, self.next):
            item.setVisible(pages > 1)
        self.prev.setEnabled(self.page > 0)
        self.next.setEnabled(self.page + 1 < pages)
        self.prev.setToolTip("" if self.prev.isEnabled() else "Начало списка")
        self.next.setToolTip("" if self.next.isEnabled() else "Конец списка")
        if not self.rows:
            return
        columns = {
            "mastery": ("№", "Чемпион", "Очки", "Уровень"),
            "synergy": ("№", "Пара чемпионов", "Победы", "Матчи"),
            "personal": ("Тир", "Чемпион", "Победы", "Матчи"),
            "mayhem": ("Тир", "Чемпион", "Место", ""),
        }.get(self.kind, ("Тир", "Чемпион", "Победы", "Выбор"))
        for col, title in zip((0, 1, 3, 4), columns):
            self.grid.addWidget(label(title, "dashboardMuted"), 0, col, 1, 2 if col == 1 else 1)
        for i, row in enumerate(self.visible, 1):
            tier = row.get("tier")
            grade = label(tier or str(start + i), "grade" if tier else "captionStrong")
            grade.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grade.setFixedSize(38, 32)
            if tier:
                grade.setProperty("level", "best" if tier.startswith("S") or tier in ("T0", "1") else
                                  "high" if tier.startswith("A") or tier in ("T1", "2") else "normal")
            self.grid.addWidget(grade, i, 0)
            self.add_portrait(i, 1, row["champion"], row["name"])
            info = QWidget()
            names = QHBoxLayout(info)
            names.setContentsMargins(0, 0, 0, 0)
            title = row["name"]
            if self.kind == "synergy":
                ally = icon_label(38, "dashboardAvatar")
                ally.setAccessibleName(row["allyName"])
                self.portraits.append((ally, row["ally"], row["allyName"]))
                names.addWidget(ally)
                title += " + " + row["allyName"]
            names.addWidget(label(title, "journalStatValue", wrap=True), 1)
            if row.get("lane") in ROLES:
                names.addWidget(label(ROLES[row["lane"]], "dashboardMuted"))
            self.grid.addWidget(info, i, 2)
            value = QWidget()
            metrics = QVBoxLayout(value)
            metrics.setContentsMargins(0, 0, 0, 0)
            metrics.setSpacing(4)
            if self.kind == "mastery":
                text, end = amount(row["points"]), str(row["level"])
                ratio = row["points"] / self.rows[0]["points"]
            elif self.kind == "mayhem":
                text, end, ratio = str(row["rank"]), "", None
            else:
                text = display(row["winrate"]) + " %"
                end = display(row["pickrate"]) + " %" if "pickrate" in row else amount(row["games"])
                ratio = row["winrate"] / 100
            metrics.addWidget(label(text, "captionStrong"))
            if self.kind == "mastery":
                bar = QProgressBar()
                bar.setProperty("role", "masteryBar")
                bar.setAccessibleName("Очки относительно самого освоенного чемпиона")
                bar.setTextVisible(False)
                bar.setFixedHeight(5)
                bar.setValue(round(ratio * 100))
                metrics.addWidget(bar)
            elif ratio is not None:
                bar = ResultBar(5)
                bar.set_results(round(ratio * 1000), 1000 - round(ratio * 1000))
                bar.setAccessibleDescription("Доля побед · " + text)
                bar.setToolTip(bar.accessibleDescription())
                metrics.addWidget(bar)
            self.grid.addWidget(value, i, 3)
            self.grid.addWidget(label(end, "captionStrong"), i, 4)
        self.paint_art()

    def state(self):
        return dict(rows=self.rows, visibleRows=self.visible, page=self.page + 1 if self.rows else 0,
                    pageSize=PAGE_SIZE, source=self.note.text(), empty="" if self.rows else self.empty.text())


class ChampionJournal(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.profile = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.mode = choice(CHAMPIONS, "champions_section", "Раздел статистики чемпионов")
        layout.addWidget(self.mode)
        self.list = ChampionsPage(owner.artwork, owner.open_champion_history)
        self.special = RankingTable(owner, "champions")
        layout.addWidget(self.list)
        layout.addWidget(self.special)
        self.mode.currentIndexChanged.connect(lambda: self.refresh(True))
        self.refresh(True)

    def populate(self, profile):
        if self.profile != profile:
            self.profile = profile
            self.refresh()

    def refresh(self, reset=False):
        mode = self.mode.currentData()
        special = mode in ("synergy", "mastery")
        self.special.setVisible(special)
        self.list.setVisible(not special)
        if special:
            # У скрытого списка не должно оставаться действий прежнего профиля.
            self.list.populate([], False)
        if mode == "mastery":
            self.special.populate(mode, self.profile.get("mastery") or [], "Очки мастерства из клиента League of Legends",
                                  "Нет очков мастерства." if self.profile.get("mastery") is not None else
                                  "Для загрузки мастерства откройте клиент League of Legends.", reset)
        elif mode == "synergy":
            names = getattr(self.owner.companion, "catalog", {}).get("names", {})
            rows = [dict(row, allyName=names.get(row["ally"], row["ally"]))
                    for row in synergy_rows(self.profile.get("matches", []))]
            self.special.populate(mode, rows, "Ваш чемпион и союзник · по числу совместных матчей",
                                  "В истории пока нет матчей с известным составом команды.", reset)
        else:
            matches = mode_matches(self.profile.get("matches", []), mode)
            self.list.populate(matches, self.profile.get("historyAvailable", False))
            if mode != "all" and not matches:
                self.list.empty.setText("В загруженной истории нет матчей в режиме «" + CHAMPIONS[mode] + "».")
        if not special and self.special.rows:
            self.special.populate("", [], "", "", True)

    def state(self):
        mode = self.mode.currentData()
        if mode in ("mastery", "synergy"):
            return dict(section=mode, **self.special.state())
        return dict(section=mode, rows=self.list.rows, source=self.list.note.text())


class TierList(QWidget):
    def __init__(self, owner, online):
        super().__init__()
        self.owner, self.online = owner, online
        self.network = QNetworkAccessManager(self)
        self.cache = {}
        self.pending = {}
        self.errors = set()
        self.profile = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        toolbar = QHBoxLayout()
        self.mode = choice({key: name for key, (name, _) in MODES.items()}, "tier_list_mode", "Режим тир-листа")
        self.search = control(QLineEdit(), "tier_list_search", "Поиск в тир-листе")
        self.search.setPlaceholderText("Имя чемпиона")
        self.reload = control(button("Обновить", self.fetch, "tab"), "tier_list_refresh", "Обновить рейтинг")
        toolbar.addWidget(self.mode, 2)
        toolbar.addWidget(self.search, 3)
        toolbar.addWidget(self.reload)
        layout.addLayout(toolbar)
        self.table = RankingTable(owner, "tier_list")
        layout.addWidget(self.table)
        self.mode.currentIndexChanged.connect(self.activate)
        self.search.textChanged.connect(lambda: self.refresh(True))
        self.refresh(True)

    def activate(self):
        mode = self.mode.currentData()
        if self.online and mode in SOURCES and mode not in self.cache and mode not in self.pending:
            self.fetch()
        else:
            self.refresh(True)

    def fetch(self):
        mode = self.mode.currentData()
        if not self.online or mode not in SOURCES or mode in self.pending:
            return
        request = QNetworkRequest(QUrl(SOURCES[mode][1]))
        request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, "LoLHelper/3.0")
        request.setTransferTimeout(15000)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.UserVerifiedRedirectPolicy)
        request.setMaximumRedirectsAllowed(3)
        reply = self.network.get(request)
        self.pending[mode] = reply
        host = request.url().host().removeprefix("www.")

        def check_redirect(target):
            url = reply.url().resolved(target)
            if (url.isValid() and url.scheme() == "https" and url.port(443) == 443
                    and not url.userInfo() and url.host().removeprefix("www.") == host):
                reply.redirectAllowed.emit()
            else:
                reply.abort()

        reply.redirected.connect(check_redirect)
        reply.setReadBufferSize(TIER_LIMIT + 1)
        reply.readyRead.connect(lambda: reply.abort() if reply.bytesAvailable() > TIER_LIMIT else None)
        reply.finished.connect(lambda: self.finish(mode))
        self.refresh(True)

    def finish(self, mode):
        reply = self.pending.pop(mode)
        try:
            if reply.error() != reply.NetworkError.NoError or reply.bytesAvailable() > TIER_LIMIT:
                raise ValueError("Нет ответа")
            data = bytes(reply.read(TIER_LIMIT + 1)).decode("utf-8")
            self.cache[mode] = parse_tiers(data, mode, self.owner.companion.catalog)
            self.errors.discard(mode)
        except (IndexError, KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
            self.errors.add(mode)
        finally:
            reply.deleteLater()
        if self.mode.currentData() == mode:
            self.refresh(True)

    def populate(self, profile):
        if self.profile != profile:
            self.profile = profile
            if self.mode.currentData() not in self.cache:
                self.refresh()

    def refresh(self, reset=False):
        mode = self.mode.currentData()
        self.reload.setEnabled(self.online and mode in SOURCES and mode not in self.pending)
        self.reload.setToolTip("Загрузка уже идёт" if mode in self.pending else
                               "Данные обновляются вместе с историей" if mode not in SOURCES else
                               "Сеть отключена для проверки" if not self.online else SOURCES[mode][1])
        self.reload.setVisible(mode in SOURCES)
        status = ("Обновляем рейтинг…  " if mode in self.pending else
                  "Источник недоступен.  " if mode in self.errors else "")
        if mode in self.cache:
            version, rows = self.cache[mode]
            note = SOURCES[mode][0] + "   ·   " + version
            kind = mode
        else:
            rows = personal_tiers(self.profile.get("matches", []), mode)
            note = ("Личный тир-лист · оценка по формуле (победы + 2) / (матчи + 4). Процент побед фактический."
                    if rows else "Личный тир-лист · по загруженным матчам")
            if mode in self.pending and not rows:
                status, note = "", SOURCES[mode][0]
            kind = "personal"
        query = self.search.text().strip().casefold()
        filtered = [row for row in rows if query in row["name"].casefold() or query in row["champion"].casefold()]
        empty = ("Чемпион не найден. Проверьте имя или очистите поиск." if rows else
                 "Загружаем статистику чемпионов…" if mode in self.pending else
                 "Нет матчей этого режима с известным результатом.")
        self.table.populate(kind, filtered, status + note, empty, reset)

    def state(self):
        mode = self.mode.currentData()
        return dict(mode=mode, search=self.search.text(), loading=mode in self.pending, failed=mode in self.errors,
                    personal=mode not in self.cache, url=SOURCES[mode][1] if mode in SOURCES else None,
                    **self.table.state())
