"""Match overlays and their shared desktop and in-game controls."""
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
import sys
import base64
import math

from PySide6.QtCore import QBuffer, QIODevice, QEvent, QObject, QPoint, QRect, QRectF, QSignalBlocker, Qt, QTimer, QUrl
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea, QSlider, QToolTip,
    QVBoxLayout, QWidget,
)

from worker import DDRAGON, foreground_game
# Как и захват Tab, используем один тип MonitorInfo для общей функции Win32.
from desktop import native
from overlay_samples import SampleCard, ScoreboardDecoration, metric_rows
from desktop.overlay_geometry import free_side, regions, near_map, nearest_gap
from desktop.overlay_status import diagnostics, LIMITED
from overlay_tab import TabFrameFinder
from overlay_preferences import OverlayPreferences
from desktop.overlay_gallery import CardSwitch, OverlayGallery
from desktop.match_tools import MatchTools
from overlay_themes import DEFAULT_THEME, MAX_SCALE, MIN_SCALE, THEMES, ThemePanel, asset_folder
from palette import FG, LINE_STRONG
from widgets import icon_label, label, panel


class IconGrid(QWidget):
    def __init__(self, artwork, size, columns, role="icon"):
        super().__init__()
        self.artwork = artwork
        self.base_size = self.icon_size = size
        self.columns = columns
        self.role = role
        self.assets = []
        self.icons = []
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(4)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

    def set_assets(self, assets):
        self.assets = list(assets)
        while len(self.icons) < len(self.assets):
            row, col = divmod(len(self.icons), self.columns)
            icon = icon_label(self.icon_size, self.role)
            self.icons.append(icon)
            self.grid.addWidget(icon, row, col)
        for index, icon in enumerate(self.icons):
            icon.setVisible(index < len(self.assets))
        self.setVisible(bool(self.assets))
        self.paint_icons()

    def paint_icons(self):
        for icon, (title, url) in zip(self.icons, self.assets):
            self.artwork.set_icon(icon, title, url)

    def set_scale(self, scale):
        self.icon_size = round(self.base_size * scale)
        self.grid.setSpacing(round(4 * scale))
        for icon in self.icons:
            icon.setFixedSize(self.icon_size, self.icon_size)
        self.paint_icons()


class BuildCard(QWidget):
    def __init__(self, artwork, catalog, *, demo=False):
        super().__init__()
        self.catalog = catalog
        self.demo = demo
        self.demo_assets = asset_folder("overlay-preview")
        self.bundled = demo
        self.portrait = IconGrid(artwork, 48, 1)
        self.spells = IconGrid(artwork, 22, 2)
        self.items = IconGrid(artwork, 30, 6)
        self.runes = IconGrid(artwork, 20, 6, "overlayRune")
        self.shards = IconGrid(artwork, 16, 3, "overlayRune")
        self.icon_groups = self.portrait, self.spells, self.items, self.runes, self.shards

        left = QVBoxLayout()
        self.left = left
        left.addWidget(self.portrait)
        left.addWidget(self.spells)
        left.addStretch()
        self.perks = QWidget()
        perks = QHBoxLayout(self.perks)
        self.perk_layout = perks
        perks.setContentsMargins(0, 0, 0, 0)
        perks.addWidget(self.runes, alignment=Qt.AlignmentFlag.AlignVCenter)
        perks.addWidget(self.shards, alignment=Qt.AlignmentFlag.AlignVCenter)
        perks.addStretch()
        right = QVBoxLayout()
        self.right = right
        right.addWidget(self.items)
        right.addStretch()
        right.addWidget(self.perks)

        frame = self.frame = ThemePanel()
        contents = QHBoxLayout(frame)
        self.contents = contents
        contents.addLayout(left)
        contents.addLayout(right, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(frame)
        self.set_appearance(THEMES[DEFAULT_THEME], 1)
        artwork.changed.connect(self.paint_icons)

    def set_appearance(self, theme, scale):
        self.frame.set_theme(theme)
        self.setFixedWidth(round(300 * scale))
        self.contents.setContentsMargins(round(14 * scale), round(12 * scale), round(14 * scale), round(12 * scale))
        self.contents.setSpacing(round(12 * scale))
        self.left.setSpacing(round(4 * scale))
        self.right.setSpacing(round(6 * scale))
        self.perk_layout.setSpacing(round(6 * scale))
        for group in self.icon_groups:
            group.set_scale(scale)

    def asset(self, path):
        if self.bundled:
            return QUrl.fromLocalFile(str(self.demo_assets / path.rsplit("/", 1)[-1])).toString()
        return f"{DDRAGON}/cdn/{path}"

    def set_content(self, build):
        self.bundled = self.demo or build.get("example", False)
        version = build.get("assetVersion") or self.catalog["version"]
        champion = build.get("championKey")
        self.portrait.set_assets([(build["champion"], self.asset(f"{version}/img/champion/{champion}.png") if champion else None)])
        self.items.set_assets((item["name"], self.asset(f"{version}/img/item/{item['id']}.png") if item.get("id") else None)
                              for item in build.get("items", []))
        spell_catalog = self.catalog["spells"]
        spell_ids = build.get("spellIds", [])
        spells = []
        for index, name in enumerate(build.get("spellNames", [])):
            spell = spell_catalog.get(str(spell_ids[index])) if index < len(spell_ids) else None
            spells.append((spell["name"], self.asset(f"{version}/img/spell/{spell['image']}")) if spell else (name, None))
        self.spells.set_assets(spells)
        for key, grid in (("runes", self.runes), ("shards", self.shards)):
            entries = ((rune_id, self.catalog["runes"].get(str(rune_id))) for rune_id in build.get(key, []))
            grid.set_assets((rune["name"], self.asset(f"img/{rune['image']}")) if rune else (f"Руна {rune_id}", None)
                            for rune_id, rune in entries)
        self.perks.setVisible(bool(self.runes.assets or self.shards.assets))

    def paint_icons(self):
        for group in self.icon_groups:
            group.paint_icons()

    def event(self, event):
        if event.type() == QEvent.Type.DevicePixelRatioChange:
            self.paint_icons()
        return super().event(event)


@dataclass(frozen=True)
class OverlaySpec:
    key: str
    title: str
    description: str
    card: Callable[..., QWidget]
    sample: dict
    default_position: tuple[float, float] | None = None
    preview_only: bool = False
    attached: bool = False


OVERLAYS = (
    OverlaySpec("advice", "Текст помощника", "Фразы, выбранные в настройках помощника.",
                partial(SampleCard, kind="metrics"), {"title": "Подсказка", "lines": ["Дракон появится через минуту"], "single": True}, (.5, .75)),
    OverlaySpec(
        "build", "Сборка в матче", "Предметы по порядку покупки, заклинания и руны из драфта.",
        BuildCard, {"example": True, "champion": "Виктор", "championKey": "Viktor", "items": [
            {"id": 3020, "name": "Сапоги чародея"}, {"id": 3100, "name": "Гроза личей"},
            {"id": 4645, "name": "Пламя Тьмы"}, {"id": 3089, "name": "Смертельная шляпа Рабадона"},
            {"id": 3135, "name": "Посох Бездны"}, {"id": 3157, "name": "Песочные часы Жони"},
        ], "spellIds": [4, 12], "spellNames": ["Скачок", "Телепорт"],
            "runes": [8230, 8226, 8210, 8237, 8304, 8345], "shards": [5008, 5008, 5001]},
    ),
    OverlaySpec("metrics", "Темп игры", "Фарм, наличное золото, KDA и уровень текущего игрока.",
                partial(SampleCard, kind="metrics"), {}, (.815, .18), preview_only=False),
    OverlaySpec("lane", "Золото на линии", "Разница стоимости предметов с соперником известной роли.",
                partial(SampleCard, kind="lane"), {}, (.815, .39), preview_only=False),
    OverlaySpec("standings", "Стоимость предметов", "Десять чемпионов по стоимости предметов, от большей к меньшей.",
                partial(SampleCard, kind="standings"), {}, (.04, .31), preview_only=False),
    OverlaySpec("purchase", "До покупки", "Учитывает купленные компоненты. Для быстрого закупа нужна иконка рядом с золотом, для драфта — совместимая сборка с порядком покупки.",
                partial(SampleCard, kind="purchase"), {}, (.815, .60), preview_only=False),
    OverlaySpec("objectives", "События объектов", "Напоминания по таймерам Ущелья и время с последнего убийства. В тренировке ручное появление объекта может изменить расписание.",
                partial(SampleCard, kind="objectives"), {}, (.55, .06), preview_only=False),
    OverlaySpec("tab", "Перевес в Tab", "Стоимость предметов команд, разница по строкам и сравнение на линии.",
                partial(SampleCard, kind="tab"), {}, attached=True),
)


class OverlaySurface(QWidget):
    def __init__(self, title, content):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setWindowTitle("LoL Helper · " + title)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(content)

    def set_interactive(self, interactive):
        if native.IS_WIN:
            native.styles(self, not interactive)
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not interactive)

    def present(self, area, position=None):
        size = self.sizeHint()
        # При первом показе и после смены высоты с Tab обновляем и буфер Qt, и окно Win32.
        if self.size() != size:
            self.resize(size)
        visible = native.place_overlay(self, area, size, position)
        self.setVisible(visible)


def saved_position(value):
    """QSettings on Windows returns saved numeric lists as QStringList."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        if any(isinstance(v, bool) or not isinstance(v, (int, float, str)) for v in value):
            return None
        point = tuple(float(v) for v in value)
    except (TypeError, ValueError, OverflowError):
        return None
    return point if all(math.isfinite(v) and 0 <= v <= 1 for v in point) else None


class OverlayCard(OverlaySurface):
    def __init__(self, spec, settings, artwork, catalog):
        self.card = spec.card(artwork, catalog)
        super().__init__(spec.title, self.card)
        self.settings = settings
        self.default_position = spec.default_position
        self.position_key = self.common_position_key = f"overlays/{spec.key}/position"
        self.restore_position()
        self.content = None
        self.drag_offset = None
        self.editing = False
        self.set_interactive(False)

    def restore_position(self):
        self.position = saved_position(self.settings.value(self.position_key))
        if self.position_key != self.common_position_key and self.position is None:
            self.position = saved_position(self.settings.value(self.common_position_key))

    def set_content(self, content):
        if content != self.content:
            self.content = content
            if content is not None:
                self.card.set_content(content)

    def set_editing(self, editing):
        if self.editing == editing:
            return
        self.editing = editing
        if not editing:
            self.finish_drag()
        self.set_interactive(editing)
        self.setCursor(Qt.CursorShape.SizeAllCursor if editing else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event):
        if self.editing and event.button() == Qt.MouseButton.LeftButton:
            if hasattr(self, "before_drag"):
                self.before_drag(self)
            self.drag_offset = native.cursor() - QPoint(*native.geometry(self)[:2])
            event.accept()
        else:
            super().mousePressEvent(event)

    def finish_drag(self):
        if self.drag_offset is not None:
            self.drag_offset = None
            if self.position is not None:
                self.settings.setValue(self.position_key, list(self.position))
                self.settings.sync()

    def present_card(self, area):
        if self.drag_offset is not None:
            if self.editing and native.primary_mouse_down():
                point = native.cursor() - self.drag_offset - area.topLeft()
                _, _, width, height = native.geometry(self)
                self.position = (
                    min(1, max(0, point.x() / max(1, area.width() - width))),
                    min(1, max(0, point.y() / max(1, area.height() - height))),
                )
            else:
                self.finish_drag()
        super().present(area, self.position or self.default_position)


def tab_values(live, detected):
    """Use recognized screen columns, never fixed role order or assumed sides."""
    by_champion = {p["c"]: p for p in live["players"]}
    own_left = detected["teams"][0] == live["myTeam"]
    gold = [sum(p["gold"] for p in live["players"] if p["team"] == team) for team in detected["teams"]]
    differences = []
    for left, right in zip(*detected["columns"]):
        a, b = by_champion.get(left), by_champion.get(right)
        differences.append((a["gold"] - b["gold"]) * (1 if own_left else -1) if a and b else None)
    lane = live.get("lane")
    if lane:
        ours, theirs = detected["columns"] if own_left else reversed(detected["columns"])
        if lane["me"]["champion"] not in ours or lane["opponent"]["champion"] not in theirs:
            lane = None
    return {"gold": gold, "ownLeft": own_left, "differences": differences,
            "columns": detected["columns"], "lane": lane, "version": live.get("version")}


class ScoreboardSurface(OverlaySurface):
    def __init__(self, artwork=None):
        self.decoration = ScoreboardDecoration(artwork)
        self.render_key = None
        super().__init__("Перевес в Tab", self.decoration)
        self.set_interactive(False)

    def attach(self, area, bounds, frame, theme, scale):
        x0, body_top, x1, bottom, top = frame
        x, y = bounds["x"] + x0, bounds["y"] + top
        for _ in range(2):
            ratio = self.devicePixelRatioF()
            available = y - area.top()
            bar = min(round(33 * scale * ratio), available)
            extra = round(36 * scale * ratio)
            if (not (self.decoration.live or {}).get("lane") or available < bar + extra
                    or x1 - x0 < 540 * scale * ratio):
                extra = 0
            target = QRect(x, y - bar - extra, x1 - x0, bottom - top + bar + extra)
            if bar < 16 or not area.contains(target):
                self.hide()
                return
            # SetWindowPos alone does not update the Qt backing store of a
            # hidden translucent window. Its child can remain 0x0 after show.
            # Resize only when needed; repeated Tab scans must not resize it.
            logical_size = round(target.width() / ratio), round(target.height() / ratio)
            if self.size().toTuple() != logical_size:
                self.resize(*logical_size)
            if native.geometry(self) == target.getRect():
                break
            try:
                native.move(self, *target.getRect())
            except OSError:
                self.hide()
                return
        key = (theme, scale, bar/ratio, extra/ratio, (body_top-top+bar)/ratio, (bottom-body_top)/ratio, self.decoration.live)
        if key != self.render_key:
            self.render_key = key
            self.decoration.theme = theme
            self.decoration.scale = scale
            self.decoration.bar = bar / ratio
            self.decoration.extra = extra / ratio
            self.decoration.header = (body_top - top + bar + extra) / ratio
            self.decoration.rows = (bottom - body_top) / ratio
            self.decoration.update()
        if not self.isVisible():
            self.show()


class OverlayControls(QObject):
    def __init__(self, parent, settings, artwork, catalog, *, probe=False):
        super().__init__(parent)
        self.settings = settings
        self.probe = probe
        self.previewing = probe
        self.match_active = False
        self.match_contents = {}
        self.artwork = artwork
        self.tab_portraits = {}
        self.tempo_placement = None
        self.tab_status = {"state": "hidden"}
        self.theme_id = settings.value("overlays/theme", DEFAULT_THEME, type=str)
        if self.theme_id not in THEMES:
            self.theme_id = DEFAULT_THEME
        self.scale_percent = min(MAX_SCALE, max(MIN_SCALE, settings.value("overlays/scale", 100, type=int)))
        self.objective_phase = 0
        self.last_probe = None
        self.editing = False
        self.cards = {}
        self.desktop = {}
        self.in_game = {}
        self.samples = {}
        self.tab_finder = TabFrameFinder()
        self.scoreboard = ScoreboardSurface(artwork)
        self.tools = MatchTools()
        self.detail_card = SampleCard(artwork, catalog, kind="metrics")
        self.detail = OverlaySurface("Сводка матча", self.detail_card)
        self.detail.set_interactive(False)
        self.detail_content = None
        self.previous_keys = set()
        self.pinned = False
        self.requested_view = None
        self.diagnosis = "Ожидаем игру."
        self.diagnostics = {}
        self.placement = None
        self.notice = None
        self.purchase_status = {}
        self.detail_kind = None
        self.detail_session = None
        indicator = self.indicator_skin = ThemePanel()
        contents = QVBoxLayout(indicator)
        contents.setContentsMargins(11, 5, 11, 5)
        contents.addWidget(label("Предпросмотр · пример данных", "captionStrong"))
        self.preview_indicator = OverlaySurface("Предпросмотр", indicator)
        self.preview_indicator.set_interactive(False)

        self.preferences, desktop_layout = panel("overlayPreferences")
        desktop_layout.setContentsMargins(0, 0, 0, 0)
        self.gallery = OverlayGallery()
        self.preferences.installEventFilter(self)
        self.desktop_theme = QComboBox()
        self.desktop_theme.setAccessibleName("Тема оверлеев")
        for key, theme in THEMES.items():
            self.desktop_theme.addItem(theme.name, key)
        self.desktop_scale, self.desktop_percent, desktop_slider = self.scale_controls()
        self.desktop_preview = QCheckBox("Предпросмотр в игре")
        self.desktop_preview.setToolTip("Показывает примерные данные поверх матча или тренировки.")
        self.preferences_model = OverlayPreferences(self, desktop_layout, OVERLAYS, desktop_slider)
        self.laboratory = QWidget()
        laboratory_layout = QVBoxLayout(self.laboratory)
        laboratory_layout.setContentsMargins(0, 0, 0, 0)
        laboratory_layout.addWidget(label(
            "Примеры оформления с демонстрационными данными. Они не анализируют текущий матч. "
            "Включите предпросмотр, чтобы показать примеры поверх игры или тренировки.", "caption", wrap=True))
        laboratory_layout.addWidget(self.desktop_preview)
        self.laboratory.hide()
        self.laboratory_toggle = QPushButton("Лаборатория · демо оверлеев +")
        self.laboratory_toggle.setProperty("role", "tab")
        self.laboratory_toggle.setCheckable(True)
        self.laboratory_toggle.setAccessibleName("Открыть лабораторию демонстрационных оверлеев")
        self.laboratory_toggle.toggled.connect(self.laboratory.setVisible)
        self.laboratory_toggle.toggled.connect(lambda expanded: self.laboratory_toggle.setText(
            "Лаборатория · демо оверлеев −" if expanded else "Лаборатория · демо оверлеев +"))

        drawer_panel = self.drawer_skin = ThemePanel()
        drawer_layout = QVBoxLayout(drawer_panel)
        drawer_layout.setContentsMargins(12, 11, 12, 11)
        drawer_layout.setSpacing(8)
        drawer_panel.setFixedWidth(140)
        drawer_body = QWidget()
        drawer_controls = QVBoxLayout(drawer_body)
        drawer_controls.setContentsMargins(0, 0, 0, 0)
        drawer_controls.setSpacing(7)
        self.game_theme = label("", "captionStrong")
        self.game_theme.setAlignment(Qt.AlignmentFlag.AlignCenter)
        themes = QHBoxLayout()
        themes.setSpacing(4)
        for text, direction, name in (("‹", -1, "Предыдущая тема"), ("›", 1, "Следующая тема")):
            change = QPushButton(text)
            change.setAccessibleName(name)
            change.setProperty("automationId", "game_overlay_theme_previous" if direction == -1 else "game_overlay_theme_next")
            change.setFixedWidth(34)
            change.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            change.clicked.connect(lambda _checked=False, step=direction: self.cycle_theme(step))
            if direction == 1:
                themes.addWidget(self.game_theme, 1)
            themes.addWidget(change)
        drawer_controls.addLayout(themes)
        self.game_scale, self.game_percent, drawer_slider = self.scale_controls()
        self.game_scale.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        drawer_controls.addLayout(drawer_slider)
        self.game_preview = QPushButton()
        self.game_preview.setCheckable(True)
        self.game_preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        drawer_controls.addWidget(self.game_preview)
        self.objective_preview = QPushButton("Сменить объект")
        self.objective_preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.objective_preview.clicked.connect(self.next_objective)
        drawer_controls.addWidget(self.objective_preview)

        self.drawer_rows = QWidget()
        self.drawer_rows.setObjectName("overlayRows")
        drawer_checkboxes = QVBoxLayout(self.drawer_rows)
        drawer_checkboxes.setContentsMargins(0, 2, 0, 2)
        self.drawer_scroll = QScrollArea()
        self.drawer_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.drawer_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.drawer_scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.drawer_scroll.setWidgetResizable(True)
        self.drawer_scroll.setWidget(self.drawer_rows)
        drawer_controls.addWidget(self.drawer_scroll)
        drawer_body.hide()
        self.drawer_header = QPushButton("Оверлеи ▾")
        self.drawer_header.setCheckable(True)
        self.drawer_header.setCursor(Qt.CursorShape.PointingHandCursor)
        self.drawer_header.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        def expand_drawer(expanded):
            drawer_panel.setFixedWidth(274 if expanded else 140)
            self.drawer_header.setText("Оверлеи ▴" if expanded else "Оверлеи ▾")
            drawer_body.setVisible(expanded)

        self.drawer_header.toggled.connect(expand_drawer)
        drawer_layout.addWidget(self.drawer_header)
        drawer_layout.addWidget(drawer_body)
        self.drawer = OverlaySurface("Настройки оверлеев", drawer_panel)
        self.drawer.set_interactive(True)

        demo_heading_shown = False
        for spec in OVERLAYS:
            if spec.preview_only and not demo_heading_shown:
                demo_heading_shown = True
                desktop_layout.addWidget(self.laboratory_toggle)
                desktop_layout.addWidget(self.laboratory)
                drawer_checkboxes.addWidget(label("Только демонстрация", "captionStrong"))
            if not spec.attached:
                self.cards[spec.key] = OverlayCard(spec, settings, artwork, catalog)
                self.cards[spec.key].before_drag = self.preferences_model.remember_move
            title = f"{spec.title} · демо" if spec.preview_only else spec.title
            desktop_toggle = CardSwitch(title)
            game_toggle = QCheckBox(title)
            if spec.preview_only:
                for toggle in (desktop_toggle, game_toggle):
                    toggle.setToolTip("Только демонстрация. Игровые данные не подключены. Включите предпросмотр.")
            game_toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.desktop[spec.key] = desktop_toggle
            self.in_game[spec.key] = game_toggle
            setting = settings.value("overlay", True, type=bool) if spec.key == "build" else True
            enabled = settings.value(f"overlays/{spec.key}/enabled", setting, type=bool)

            preview = spec.card(artwork, catalog, demo=True)
            preview.set_content(spec.sample)
            self.samples[spec.key] = preview
            self.gallery.add(spec, desktop_toggle, artwork, catalog, self.configure_card)
            laboratory_layout.addWidget(label(spec.title, "captionStrong"))
            laboratory_layout.addWidget(preview, alignment=Qt.AlignmentFlag.AlignLeft)
            drawer_checkboxes.addWidget(game_toggle)
            for toggle in (desktop_toggle, game_toggle):
                toggle.setChecked(enabled and (self.previewing or not spec.preview_only))
                toggle.toggled.connect(lambda checked, key=spec.key: self.set_enabled(key, checked))

        self.gallery.arrange(600)
        desktop_layout.addWidget(self.laboratory_toggle)
        desktop_layout.addWidget(self.laboratory)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync)
        manual = settings.value("overlays/manual_profile", "common", type=str)
        self.preferences_model.activate(manual if self.preferences_model.profile.findData(manual) >= 0 else "common")
        self.preferences_model.target.currentIndexChanged.connect(lambda: self.sync())
        self.refresh_preview_controls()
        self.desktop_theme.currentIndexChanged.connect(lambda index: self.set_theme(self.desktop_theme.itemData(index)))
        self.desktop_scale.valueChanged.connect(self.set_scale)
        self.game_scale.valueChanged.connect(self.set_scale)
        self.desktop_preview.toggled.connect(self.set_preview)
        self.game_preview.toggled.connect(self.set_preview)

    @staticmethod
    def setting_row(title, widget):
        row = QHBoxLayout()
        row.addWidget(label(title, "captionStrong", wrap=True))
        row.addWidget(widget, 1)
        return row

    def scale_controls(self):
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setAccessibleName("Масштаб оверлеев")
        slider.setRange(MIN_SCALE, MAX_SCALE)
        slider.setSingleStep(5)
        slider.setPageStep(10)
        row = self.setting_row("Масштаб", slider)
        value = label("", "captionStrong")
        value.setFixedWidth(40)
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(value)
        return slider, value, row

    def cycle_theme(self, direction):
        keys = tuple(THEMES)
        self.set_theme(keys[(keys.index(self.theme_id) + direction) % len(keys)])

    def set_theme(self, key):
        if key in THEMES and key != self.theme_id:
            self.theme_id = key
            self.settings.setValue("overlays/theme", key)
            self.refresh_appearance()
            self.sync()

    def set_scale(self, value):
        if value != self.scale_percent:
            self.scale_percent = value
            self.settings.setValue("overlays/scale", value)
            self.refresh_appearance()
            self.sync()

    def refresh_appearance(self):
        theme = THEMES[self.theme_id]
        self.drawer_skin.set_theme(theme)
        self.indicator_skin.set_theme(theme)
        self.drawer_rows.setStyleSheet(f"QWidget#overlayRows {{ background: {theme.base}; }}")
        self.game_theme.setText(theme.name)
        self.game_theme.setStyleSheet(f"color: {theme.light};")
        with QSignalBlocker(self.desktop_theme):
            self.desktop_theme.setCurrentIndex(self.desktop_theme.findData(self.theme_id))
        for slider in (self.desktop_scale, self.game_scale, *self.preferences_model.numbers):
            style = f"""
                QSlider::groove:horizontal {{ height: 4px; background: {LINE_STRONG}; border-radius: 2px; }}
                QSlider::sub-page:horizontal {{ background: {theme.shadow}; border-radius: 2px; }}
                QSlider::handle:horizontal {{
                    width: 13px; margin: -5px 0; border: 1px solid {FG};
                    border-radius: 7px; background: {theme.light};
                }}
            """
            if slider.styleSheet() != style:
                slider.setStyleSheet(style)
            if slider in (self.desktop_scale, self.game_scale):
                with QSignalBlocker(slider):
                    slider.setValue(self.scale_percent)
        for value in (self.desktop_percent, self.game_percent):
            value.setText(f"{self.scale_percent}%")
        self.preferences_model.reflect()
        self.styles = {key: self.preferences_model.appearance(key) for key in self.samples}
        for key, sample in self.samples.items():
            style = self.styles[key]
            surface = self.cards.get(key, self.scoreboard)
            surface.setWindowOpacity(style["opacity"] / 100)
            readability = self.preferences_model.readability(key)
            game = surface.card if key in self.cards else self.scoreboard.decoration
            for widget in (game, sample, self.gallery.previews[key].sample):
                panel = widget.frame if key == "build" else widget
                panel.background_density = readability["background"]/100
                panel.font_factor = readability["font"]/100
                if key == "metrics":
                    widget.demo_role = self.preferences_model.active
                    prefs = self.preferences_model
                    view = prefs.tempo_view(widget is not game and prefs.tempo_sample.isChecked())
                    widget.set_tempo_view(view)
                    if widget is not game:
                        widget.set_compact(view == "strip" and prefs.compact.isChecked())
                elif widget is not game:
                    widget.demo_role = self.preferences_model.active
                panel.update()
            if key in self.cards:
                self.cards[key].card.set_appearance(theme, style["scale"] / 100)
            sample.set_appearance(theme, style["scale"] / 100)
            sample.setMinimumHeight(sample.sizeHint().height())
            self.gallery.previews[key].style_sample(theme, style["opacity"])

    def refresh_preview_controls(self):
        for toggle in (self.desktop_preview, self.game_preview):
            with QSignalBlocker(toggle):
                toggle.setChecked(self.previewing)
        self.game_preview.setText("Завершить предпросмотр" if self.previewing else "Предпросмотр")
        self.objective_preview.setVisible(self.previewing)
        for spec in OVERLAYS:
            if spec.preview_only:
                enabled = self.previewing and self.settings.value(f"overlays/{spec.key}/enabled", True, type=bool)
                for toggle in (self.desktop[spec.key], self.in_game[spec.key]):
                    with QSignalBlocker(toggle):
                        toggle.setChecked(enabled)
                    toggle.setEnabled(self.previewing)

    def set_preview(self, enabled):
        self.previewing = enabled
        self.refresh_preview_controls()
        self.update_match(self.match_active, self.match_contents)

    def next_objective(self):
        self.objective_phase = (self.objective_phase + 1) % 3
        for widget in (self.cards["objectives"].card, self.samples["objectives"]):
            widget.phase = self.objective_phase
            widget.update()

    def set_enabled(self, key, enabled):
        if not self.previewing and any(spec.key == key and spec.preview_only for spec in OVERLAYS):
            return
        self.settings.setValue(self.preferences_model.path(key, "enabled"), enabled)
        for toggle in (self.desktop[key], self.in_game[key]):
            with QSignalBlocker(toggle):
                toggle.setChecked(enabled)
        self.sync()

    def update_match(self, active, contents):
        self.match_active, self.match_contents = active, contents
        role = contents.get("metrics", {}).get("visual", {}).get("role")
        if not active or role is not None or self.preferences_model.match_role is None:
            self.preferences_model.follow((role or "") if active else None)
        for spec in OVERLAYS:
            if not spec.attached:
                if self.previewing:
                    content = spec.sample
                else:
                    content = None if spec.preview_only else contents.get(spec.key)
                self.cards[spec.key].set_content(content)
        if active or self.probe or self.previewing:
            if not self.timer.isActive():
                self.timer.start(75)
        else:
            self.timer.stop()
        self.sync()

    def configure_card(self, key):
        target = self.preferences_model.target
        target.setCurrentIndex(target.findData(key))
        target.setFocus(Qt.FocusReason.OtherFocusReason)
        scroll = self.preferences.parentWidget()
        while scroll is not None and not isinstance(scroll, QScrollArea):
            scroll = scroll.parentWidget()
        if scroll is not None:
            scroll.verticalScrollBar().setValue(target.mapTo(scroll.widget(), QPoint()).y() - 60)

    def eventFilter(self, watched, event):
        if watched is self.preferences and event.type() in (QEvent.Type.Show, QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            if self.gallery.columns:
                self.gallery.arrange(watched.width())
            height = watched.layout().totalHeightForWidth(watched.width())
            if height > 0 and watched.minimumHeight() != height:
                watched.setMinimumHeight(height)
        return super().eventFilter(watched, event)

    def command(self, action):
        prefs = self.preferences_model
        if action == "hide":
            self.requested_view = None
            self.pinned = False
        elif not self.match_active or self.previewing or not self.tools.available or not foreground_game():
            return False
        elif action == "restart":
            if (self.tools.queue != 3140 or not self.tools.plan or self.tools.score is None
                    or not prefs.reset.currentData() or prefs.reset.currentData() in prefs.conflicts):
                return False
            self.tools.restart()
        else:
            key = {"guide": prefs.guide, "history": prefs.history, "pin": prefs.sticky}[action].currentData()
            if not key or key in prefs.conflicts or (action == "guide" and self.tools.queue in LIMITED):
                return False
            self.requested_view = None if action == "pin" else action
            self.pinned = action == "pin"
        self.sync()
        return True

    def details_state(self):
        visual = (self.cards["metrics"].content or {}).get("visual", {})
        rows = (metric_rows(visual, self.cards["metrics"].card.compact) if "csMinute" in visual else [])
        surface = self.cards["metrics"]
        # Сохранённое содержимое виджета может относиться к прошлому матчу.
        tempo = surface.card.tempo() if surface.content is not None else None
        if tempo and visual:
            rows = [(r["label"], r["value"], r["delta"]) for r in tempo["rows"]]
        return dict(status=self.diagnosis, diagnostics=self.diagnostics, placement=self.placement,
                    tempoExample=self.samples["metrics"].tempo(),
                    tempo=tempo, tempoPlacement=self.tempo_placement,
                    metrics=[dict(label=label, value=value, delta=delta) for label,value,delta in rows],
                    notice=self.notice, pending=list(self.tools.pending), log=list(self.tools.log), guide=self.tools.guide, exercise=self.tools.plan,
                    pinned=self.pinned, visible=self.detail.isVisible(), card=self.detail_content if self.detail.isVisible() else None)

    def requested_details(self, foreground, tab):
        prefs, tools = self.preferences_model, self.tools
        showing = foreground and self.match_active and not self.previewing and tools.available
        if not showing or self.detail_session != tools.session:
            if self.detail_session is not None or not showing:
                self.requested_view = None
                self.pinned = False
            self.detail_session = tools.session
        keys = {w.currentData() for w in prefs.keys if showing and w.currentData() not in prefs.conflicts
                and native.detail_key(w.currentData())}
        if self.requested_view == "guide" and tools.queue in LIMITED:
            self.requested_view = None
        if self.requested_view:
            binding = prefs.guide if self.requested_view == "guide" else prefs.history
            if binding.currentData() and binding.currentData() not in prefs.conflicts:
                keys.add(binding.currentData())
            else:
                self.requested_view = None
        pressed = keys - self.previous_keys
        self.previous_keys = keys
        if not showing or not prefs.sticky.currentData() or prefs.sticky.currentData() in prefs.conflicts:
            self.pinned = False
        if prefs.sticky.currentData() in pressed:
            self.requested_view = None
            self.pinned = not self.pinned
        if prefs.reset.currentData() in pressed and prefs.training_goal.currentData():
            tools.restart()
        content = None
        self.detail_kind = None
        if showing:
            if prefs.history.currentData() in keys:
                self.detail_kind = "history"
                content = tools.history()
            elif prefs.guide.currentData() in keys and self.tools.queue not in LIMITED:
                self.detail_kind = "guide"
                content = tools.guide or dict(title="Справка", lines=["Загрузка умений…" if tools.job else
                                                                    "Нет данных текущего патча."])
            elif self.pinned:
                self.detail_kind = "summary"
                lines = []
                for name in ("metrics", "lane", "purchase", "tab"):
                    if self.desktop[name].isChecked() and self.match_contents.get(name):
                        card = self.match_contents[name]
                        if name == "metrics" and "csMinute" in card.get("visual", {}):
                            lines.extend(f"{label}   {score}" for label, score, _ in metric_rows(card["visual"], False))
                        else:
                            lines.append(card["title"]+" · "+" · ".join(card["lines"][:2]))
                content = dict(title="Сводка матча", lines=lines or ["Нет доступных показателей"])
            elif not tab:
                content = tools.exercise()
                if content:
                    self.detail_kind = "exercise"
        return content

    def show_details(self, area, content, tab, config):
        self.placement = None
        if not content:
            self.detail.hide()
            return
        width, height = area.width(), area.height()
        zones = regions(width, height, config, self.preferences_model.frame)
        blocked = [zones["Карта"]]
        if tab:
            blocked.append(zones["Tab"])
        for window in (*self.cards.values(), self.scoreboard, self.drawer):
            if window.isVisible():
                x, y, w, h = native.geometry(window)
                blocked.append(QRectF(x-area.x(), y-area.y(), w, h))
        ratio = self.detail.devicePixelRatioF() if native.IS_WIN else 1
        choices = [content]
        if self.detail_kind == "guide" and len(content["lines"]) >= 8:
            choices.append(dict(content, lines=content["lines"][:8:2]+content["lines"][8:]))
            choices.append(dict(content, lines=content["lines"][:8:2]))
        # Подбираем размер до изменения виджета. Иначе компактная справка
        # на каждом тике сначала раскрывается, затем опять уменьшается.
        preferred = self.scale_percent / 100
        scales = sorted({preferred, *(size for size in (1, .85, .72) if size < preferred)}, reverse=True)
        for index, variant in enumerate(choices):
            lines = self.detail_card.text_lines(variant)
            for scale in scales:
                w, h = round(330*scale), round((42+len(lines)*23)*scale)
                slot = free_side(width, height, w*ratio, h*ratio, blocked)
                if slot:
                    if self.detail_content != variant:
                        self.detail_content = variant
                        self.detail_card.set_content(variant)
                    if self.detail_card.scale != scale or self.detail_card.theme != THEMES[self.theme_id]:
                        self.detail_card.set_appearance(THEMES[self.theme_id], scale)
                    side, pos = slot
                    self.detail.present(area, pos)
                    self.placement = dict(kind=self.detail_kind, side=side, compact=index > 0, scale=scale)
                    return
        self.detail.hide()
        self.placement = dict(kind=self.detail_kind, reason="no_space")

    def choose_notice(self, detail):
        prefs = self.preferences_model
        objects = self.match_contents.get("objectives")
        visual = (objects or {}).get("visual", {})
        alert = visual.get("alert")
        countdown = visual.get("nearest") if prefs.safe_mode.isChecked() else None
        history = self.detail_kind == "history" and detail is not None
        if history and (alert or countdown):
            objects = None
        elif countdown and not alert:
            objects = dict(objects, visual=dict(visual, countdown=countdown))
        self.cards["objectives"].set_content(objects)
        # У лесника ближайший объект уже может быть над картой или в оповещении.
        # Не повторяем его одновременно в показателях.
        metrics = self.match_contents.get("metrics")
        data = (metrics or {}).get("visual", {})
        if data.get("next"):
            visible = (objects and self.desktop["objectives"].isChecked() and
                       (alert or countdown and not (prefs.alert_only.isEnabled() and prefs.alert_only.isChecked())))
            if visible and data["next"] == (alert or countdown) and self.detail_kind != "summary":
                metrics = dict(metrics, visual=dict(data, next=None))
            self.cards["metrics"].set_content(metrics)
        advice = self.tools.notification()
        if not history and alert and self.desktop["objectives"].isChecked():
            self.notice = dict(alert, kind="objectives", objective=alert["kind"])
        elif not history and advice and self.desktop["advice"].isChecked():
            self.notice = dict(advice, kind="advice")
        self.cards["advice"].set_content(
            dict(title=advice["title"], lines=[advice["text"]], single=True)
            if self.notice and self.notice["kind"] == "advice" else None)

    def present_tempo(self, area, bounds, tab, config):
        card = self.cards["metrics"]
        # Рамка Tab задана в окне игры, координаты панелей — на видимой части монитора.
        ox, oy = bounds["x"] - area.x(), bounds["y"] - area.y()
        zones = regions(bounds["width"], bounds["height"], config, self.preferences_model.frame)
        blocked = [zones["Карта"].translated(ox, oy)]
        if tab:
            blocked.append(zones["Tab"].translated(ox, oy))
        for widget in (*self.cards.values(), self.scoreboard, self.drawer, self.preview_indicator):
            if widget is not card and widget.isVisible():
                x, y, w, h = native.geometry(widget)
                blocked.append(QRectF(x-area.x(), y-area.y(), w, h))
        preferred = card.position or card.default_position
        for _ in range(2):
            ratio = card.devicePixelRatioF() if native.IS_WIN else 1
            size = card.sizeHint()
            pos = nearest_gap(area.width(), area.height(), round(size.width()*ratio),
                              round(size.height()*ratio), preferred, blocked)
            if pos is None:
                break
            card.present(area, pos)
            if native.IS_WIN and ratio != card.devicePixelRatioF():
                continue
            if card.isVisible():
                self.tempo_placement = dict(position=pos, moved=pos != preferred)
                return
            break
        card.hide()
        self.tempo_placement = dict(reason="no_space")

    def sync(self):
        bounds = foreground_game() if self.timer.isActive() else None
        area = native.overlay_area(bounds) if bounds else None
        has_area = area is not None and not area.isEmpty()
        editing = has_area and native.overlay_edit_key() and (self.previewing or not self.preferences_model.safe_mode.isChecked())
        raise_drawer = editing and not self.editing
        if editing != self.editing:
            if not editing:
                QToolTip.hideText()
            self.editing = editing
            self.timer.setInterval(25 if editing else 75)
        tab_key_down = has_area and native.scoreboard_key()
        prefs = self.preferences_model
        detail = self.requested_details(has_area, tab_key_down)
        if has_area and prefs.game_size != (area.width(), area.height()):
            prefs.game_size = area.width(), area.height()
            prefs.layout_info()
        elif not self.match_active and not self.previewing and prefs.game_size:
            prefs.game_size = None
            prefs.layout_info()
        config = prefs.geometry()
        self.notice = None
        if not self.previewing:
            self.choose_notice(detail)
            if not has_area:
                self.notice = None
        merged = self.detail_kind == "summary" and detail is not None and has_area
        tempo_view = prefs.tempo_view(tab_key_down)
        self.tempo_placement = None
        show_tempo = False
        self.cards["metrics"].card.set_tempo_view(tempo_view)
        for key, card in self.cards.items():
            visible = has_area and (self.match_active or self.previewing) and card.content is not None and self.desktop[key].isChecked()
            if key in ("metrics", "purchase"):
                compact = prefs.compact.isChecked() and not tab_key_down
                card.card.set_compact(compact and (key != "metrics" or tempo_view != "table"))
            if merged and key in ("metrics", "lane", "purchase"):
                visible = False
            if key == "objectives" and visible and not self.previewing:
                if prefs.alert_only.isEnabled() and prefs.alert_only.isChecked() and not tab_key_down:
                    visible = bool(card.content.get("visual", {}).get("alert"))
            card.set_editing(editing and visible)
            if visible and key == "metrics" and tempo_view != "classic" and not editing:
                show_tempo = True
                continue
            if visible:
                was_visible = card.isVisible()
                if key == "objectives" and prefs.safe_mode.isChecked() and not self.previewing:
                    size = card.card.sizeHint()
                    ratio = card.devicePixelRatioF() if native.IS_WIN else 1
                    pos = near_map(area.width(), area.height(), size.width()*ratio, size.height()*ratio, config)
                    if pos:
                        card.present(area, pos)
                    else:
                        card.hide()
                else:
                    card.present_card(area)
                raise_drawer |= editing and not was_visible and card.isVisible()
            else:
                card.hide()
        live = (self.match_contents.get("tab") or {}).get("visual")
        tab_enabled = self.desktop["tab"].isChecked()
        show_tab = has_area and (self.previewing or self.match_active and live) and tab_enabled and tab_key_down
        tab_bounds = tuple(bounds[key] for key in ("x", "y", "width", "height")) if show_tab else None
        portraits = None
        players = None
        session = None
        if show_tab and not self.previewing:
            players = live["players"]
            session = live.get("session")
            portraits = {}
            for player in players:
                key = player["c"]
                url = f"{DDRAGON}/cdn/{live['version']}/img/champion/{key}.png"
                if url not in self.tab_portraits:
                    image = self.artwork.image(url)
                    if not image.isNull():
                        buffer = QBuffer()
                        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                        image.save(buffer, "PNG")
                        self.tab_portraits[url] = base64.b64encode(bytes(buffer.data())).decode("ascii")
                if url in self.tab_portraits:
                    portraits[key] = self.tab_portraits[url]
        detected = self.tab_finder.update(tab_bounds, portraits, players, session)
        frame = detected.get("frame") if isinstance(detected, dict) else detected
        self.scoreboard.decoration.live = None
        self.tab_status = {"state": "searching" if show_tab else "hidden"}
        if show_tab and not self.previewing and isinstance(detected, dict):
            values = tab_values(live, detected)
            if not prefs.tab_lane.isChecked():
                values["lane"] = None
            self.scoreboard.decoration.live = values
            self.tab_status = dict(values, state="attached", frame=list(frame), confidence=detected["confidence"])
        if show_tab and frame:
            self.scoreboard.attach(area, bounds, frame, THEMES[self.theme_id], self.styles["tab"]["scale"] / 100)
            self.tab_status["laneVisible"] = self.scoreboard.isVisible() and bool(self.scoreboard.decoration.extra)
            if not self.scoreboard.isVisible():
                self.tab_status = {"state": "searching", "reason": "Рамка находится за доступной областью окна."}
        else:
            self.scoreboard.hide()
        reason = ("disabled" if not tab_enabled else "game_not_foreground" if not has_area
                  else "key_released" if not tab_key_down else "no_live_data" if not (self.previewing or self.match_active and live)
                  else "outside_game_area" if "reason" in self.tab_status
                  else "detecting" if self.tab_status["state"] == "searching" else "visible")
        self.tab_status.update(reasonCode=reason, enabled=tab_enabled, keyDown=tab_key_down,
                               gameForeground=has_area, dataAvailable=bool(live),
                               windowVisible=self.scoreboard.isVisible())
        prefs.frame = list(frame) if show_tab and frame and self.scoreboard.isVisible() else None
        if has_area and self.previewing:
            self.preview_indicator.present(area, (.5, .012))
        else:
            self.preview_indicator.hide()
        if editing:
            height = round(area.height() / self.drawer.devicePixelRatioF())
            available = max(32, height - 245)
            self.drawer_scroll.setFixedHeight(min(235, available, self.drawer_rows.sizeHint().height()))
            self.drawer.present(area, (1, 0.24))
            if raise_drawer:
                self.drawer.raise_()
        else:
            self.drawer.hide()
        if show_tempo:
            self.present_tempo(area, bounds, tab_key_down, config)
        self.show_details(area, detail, tab_key_down, config)
        if merged and not self.detail.isVisible():
            for key in ("lane", "purchase", "metrics"):
                card = self.cards[key]
                if card.content is not None and self.desktop[key].isChecked():
                    if key == "metrics" and tempo_view != "classic":
                        self.present_tempo(area, bounds, tab_key_down, config)
                    else:
                        card.present_card(area)
        self.diagnostics, status = diagnostics(self, has_area)
        if status != self.diagnosis:
            self.diagnosis = status
            prefs.diagnostic.setText(status)
        if self.probe and sys.stdout:
            result = {"foregroundGame": bounds, "overlayVisible": self.visible(), "editing": editing}
            if result != self.last_probe:
                print(result, flush=True)
                self.last_probe = result

    def visible(self):
        return self.detail.isVisible() or any(card.isVisible() for card in self.cards.values()) or self.scoreboard.isVisible()

    def close(self):
        self.timer.stop()
        for card in self.cards.values():
            card.finish_drag()
            card.close()
        self.tools.close()
        self.detail.close()
        self.drawer.close()
        self.preview_indicator.close()
        self.scoreboard.close()
        self.tab_finder.close()
