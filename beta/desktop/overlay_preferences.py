"""Общие параметры матча и отдельные наборы карточек для пяти позиций."""
import sys

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QSlider

from desktop.voice_catalog import ROLES
from rank_labels import TIER_RU
from overlay_themes import MIN_SCALE, MAX_SCALE
from widgets import button, label
from desktop.layout_preview import LayoutPreview
from desktop.overlay_geometry import game_layout


# Меняется только состав. Координаты и оформление остаются у владельца профиля.
BASE = ("metrics", "tab", "advice", "objectives")
PRESETS = {
    "TOP": BASE + ("lane", "purchase", "standings"),
    "MIDDLE": BASE + ("lane", "purchase", "build"),
    "BOTTOM": BASE + ("lane", "purchase", "build", "standings"),
    "JUNGLE": BASE + ("standings", "build"),
    "UTILITY": BASE + ("lane", "build"),
}


class OverlayPreferences:
    def __init__(self, owner, layout, specs, desktop_slider):
        self.owner = owner
        self.settings = owner.settings
        self.controls = {}
        self.numbers = {}
        self.active = "common"
        self.match_role = None
        self.profile = self.choice(layout, "profile", "Профиль карточек", {"common": "Общий", **ROLES})
        self.profile.currentIndexChanged.connect(self.select_profile)
        layout.addWidget(owner.gallery)
        layout.addSpacing(10)
        layout.addWidget(label("Оформление и профиль", "section"))
        layout.addWidget(label("Удерживайте Alt в игре, чтобы открыть настройки или переместить карточки.", "caption", wrap=True))
        layout.addLayout(owner.setting_row("Тема", owner.desktop_theme))
        layout.addLayout(desktop_slider)
        self.auto = self.toggle(layout, "profile_auto", "Включать профиль на выбранной позиции")
        self.auto.toggled.connect(lambda on: self.settings.setValue(self.prefix() + "automatic", on))
        layout.addWidget(label("Профиль хранит видимость, расположение, размер и непрозрачность карточек. "
                               "В матче профиль выбирается автоматически.", "caption", wrap=True))
        self.preset = self.bind("role_preset", button("Применить набор позиции", self.use_preset, "tab"),
                                "Включить готовый набор позиции и автовыбор профиля", "button")
        layout.addWidget(self.preset)
        self.preset_hint = label("", "caption", wrap=True)
        layout.addWidget(self.preset_hint)
        self.target = self.choice(layout, "card", "Настроить карточку", {s.key: s.title for s in specs})
        self.scale = self.slider(layout, "card_scale", "Размер карточки", MIN_SCALE, MAX_SCALE)
        self.inherit = self.toggle(layout, "card_inherit", "Использовать общий масштаб")
        self.opacity = self.slider(layout, "card_opacity", "Непрозрачность", 30, 100)
        self.background = self.slider(layout, "card_background", "Плотность фона", 40, 120)
        self.font = self.slider(layout, "card_font", "Размер текста", 85, 125)
        self.background.valueChanged.connect(lambda value: self.change("background", value))
        self.font.valueChanged.connect(lambda value: self.change("font", value))
        back = self.bind("back_to_cards", button("К карточкам", self.return_to_card, "tab"),
                         "Вернуться к выбранной карточке", "button")
        layout.addWidget(back)
        self.target.currentIndexChanged.connect(self.reflect)
        self.scale.valueChanged.connect(lambda value: self.change("scale", value))
        self.opacity.valueChanged.connect(lambda value: self.change("opacity", value))
        self.inherit.toggled.connect(lambda on: self.change("scale", 0 if on else self.scale.value()))
        layout.addWidget(label("Во время матча", "captionStrong"))
        self.tempo = self.choice(layout, "tempo_view", "Вид темпа игры", {
            "classic": "Классический", "strip": "Темп · полоса",
            "table": "Темп · таблица", "adaptive": "Темп · полоса и Tab",
        }, "table")
        self.tempo.setToolTip("Вид «Темп · таблица» всегда раскрыт. В режиме «Темп · полоса и Tab» "
                              "таблица видна при удержании Tab.")
        self.tempo_sample = self.toggle(layout, "tempo_sample", "Показать в приложении пример темпа по Tab")
        self.tempo_sample.toggled.connect(self.update_tempo)
        self.reflect_tempo()
        self.tempo.currentIndexChanged.connect(self.update_tempo)
        self.compact = self.toggle(layout, "compact", "Показывать детали, пока нажат Tab", False)
        self.compact.setToolTip("Вид «Темп · таблица» остаётся раскрытым и при включённой настройке.")
        self.compact.toggled.connect(self.update_tempo)
        self.tier = self.choice(layout, "tier", "Сравнение с рангом", {"off": "Выкл.", **TIER_RU}, "off")
        layout.addWidget(label("Фарм в минуту сравнивается с целью помощника. Средние ранга за матч берутся "
                               "из Lolalytics для этого чемпиона и позиции в EUW Solo/Duo.", "caption", wrap=True))
        self.purchase = self.choice(layout, "purchase_source", "До покупки",
                                    {"quick_buy": "Быстрый закуп в игре", "draft": "Следующий предмет из драфта"},
                                    "quick_buy")
        self.purchase.setToolTip("Для быстрого закупа помощник распознаёт нижнюю часть окна игры. "
                                 "При выборе предмета из драфта снимок для этой функции не нужен.")
        layout.addWidget(label("Для быстрого закупа помощник читает нижнюю часть окна игры. "
                               "Для таблицы при удержании Tab он читает игровую область активного окна. "
                               "Снимки обрабатываются на компьютере, не сохраняются и не отправляются.",
                               "caption", wrap=True))
        self.advance = self.choice(layout, "alert_advance", "До появления объекта",
                                   {0: "Выкл.", 30: "30 секунд", 45: "45 секунд", 60: "1 минута",
                                    90: "1 минута 30 секунд"}, 60)
        self.duration = self.choice(layout, "alert_duration", "Показывать напоминание",
                                    {5: "5 секунд", 10: "10 секунд", 15: "15 секунд", 20: "20 секунд"}, 10)
        self.alert_only = self.toggle(layout, "alert_only", "Скрывать события между напоминаниями", False)
        self.advance.currentIndexChanged.connect(self.reflect_alert)
        self.reflect_alert()
        self.tab_lane = self.toggle(layout, "tab_lane", "По Tab сравнивать с соперником на линии", True)

        layout.addWidget(label("Быстрый просмотр", "section"))
        keys = {0: "Выкл.", **{111+i: "F"+str(i) for i in (6, 7, 8, 9, 10, 11)}}
        self.history = self.choice(layout, "history_key", "Удерживать для журнала", keys, 118)
        self.guide = self.choice(layout, "guide_key", "Удерживать для справки об умениях", keys, 119)
        self.sticky = self.choice(layout, "pin_key", "Закрепить или скрыть сводку", keys, 0)
        self.safe_mode = self.toggle(layout, "compatible", "Совместимость с другими оверлеями", False)
        layout.addWidget(label("В совместимом режиме Alt не двигает панели. Ближайший объект показан над мини-картой. "
                               "Переназначьте совпадающие клавиши в одной из программ.", "caption", wrap=True))
        self.training_goal = self.choice(layout, "training_cs", "Тренировка · фарм за 10 минут",
                                         {0: "Выкл.", **{n: str(n)+" CS" for n in range(40, 111, 5)}}, 70)
        self.reset = self.choice(layout, "reset_key", "Начать упражнение заново", keys, 117)
        self.keys = (self.history, self.guide, self.sticky, self.reset)
        self.conflict = label("", "notice", wrap=True)
        layout.addWidget(self.conflict)
        for widget in self.keys:
            widget.currentIndexChanged.connect(self.check_keys)
        self.check_keys()
        self.diagnostic = label("", "caption", wrap=True)
        layout.addWidget(self.diagnostic)
        layout.addWidget(label("Проверка расположения", "section"))
        self.layout_roots = () if "--smoke" in sys.argv else None
        self.detected = game_layout(self.layout_roots)
        self.game_size = None
        self.frame = None
        self.display = self.choice(layout, "display", "Игровое окно",
                                   {"auto": "Автоматически", **{s:s.replace("x"," × ") for s in
                                   ("1366x768","1920x1080","2560x1440","3440x1440","3840x2160")}}, "auto")
        self.from_game = self.toggle(layout, "hud_auto", "Читать масштаб и сторону карты из game.cfg", True)
        self.hud = self.slider(layout, "hud_scale", "Интерфейс игры", 0, 100)
        self.map_size = self.slider(layout, "map_scale", "Мини-карта", 0, 300)
        self.map_left = self.toggle(layout, "map_left", "Мини-карта слева", False)
        for slider, path in ((self.hud, "hud_scale"), (self.map_size, "map_scale")):
            slider.setValue(self.settings.value("overlays/"+path, 100, type=int))
            self.numbers[slider].setText(f"{slider.value()}%")
            slider.valueChanged.connect(lambda value, key=path: self.settings.setValue("overlays/"+key, value))
            slider.valueChanged.connect(self.layout_info)
        self.geometry_hint = label("", "caption", wrap=True)
        layout.addWidget(self.geometry_hint)
        self.rescan = self.bind("layout_refresh", button("Обновить из игры", self.reload_layout, "tab"),
                                "Повторно прочитать геометрию из game.cfg", "button")
        layout.addWidget(self.rescan)
        self.from_game.toggled.connect(self.layout_info)
        self.map_left.toggled.connect(self.layout_info)
        self.display.currentIndexChanged.connect(self.layout_info)
        self.layout_info()
        self.zone = self.choice(layout, "zone", "Проверить пересечения",
                                {"Карта":"Мини-карта","Tab":"Таблица Tab","Магазин":"Магазин"}, "Карта")
        self.light = self.toggle(layout, "light", "Светлый фон для проверки читаемости", False)
        self.full = self.toggle(layout, "sample_size", "Показать карточку в игровом размере", False)
        self.preview = LayoutPreview(self)
        self.issues = label("", "caption", wrap=True)
        layout.addWidget(self.preview)
        layout.addWidget(self.issues)
        layout.addWidget(label("Зоны интерфейса показаны приблизительно. Номера соответствуют порядку включённых карточек.",
                               "caption", wrap=True))
        self.undo = self.bind("undo", button("Отменить последнее перемещение", self.undo_move, "tab"),
                              "Отменить последнее перемещение", "button")
        self.undo.setEnabled(False)
        self.last_move = None
        self.undo.setToolTip("Сначала переместите карточку.")
        layout.addWidget(self.undo)

    def tempo_view(self, tab=False):
        selected = self.tempo.currentData()
        if selected == "adaptive":
            return "table" if tab else "strip"
        return selected

    def reflect_tempo(self):
        active = self.tempo.currentData() == "adaptive"
        self.tempo_sample.setEnabled(active)
        self.tempo_sample.setToolTip("Только для примеров. Во время игры используйте Tab." if active
                                     else "Сначала выберите вид «Темп · полоса и Tab».")
        if not active:
            with QSignalBlocker(self.tempo_sample):
                self.tempo_sample.setChecked(False)

    def update_tempo(self):
        self.reflect_tempo()
        self.owner.refresh_appearance()
        self.owner.sync()
        self.preview.animate()

    def select_profile(self):
        self.settings.setValue("overlays/manual_profile", self.profile.currentData())
        self.activate(self.profile.currentData())

    def reload_layout(self):
        self.detected = game_layout(self.layout_roots)
        self.layout_info()

    def geometry(self):
        values = self.detected if self.from_game.isChecked() else {}
        size = self.display.currentData()
        if size != "auto":
            dims, source = tuple(map(int, size.split("x"))), "manual"
        elif self.game_size:
            dims, source = self.game_size, "game"
        elif self.detected.get("display"):
            dims, source = self.detected["display"], "game.cfg"
        else:
            screen = self.display.screen()
            dims = (screen.size()*screen.devicePixelRatio()).toTuple()
            source = "screen"
        return dict(size=dims, source=source, hud=values.get("hud", self.hud.value()),
                    map=values.get("map", self.map_size.value()), left=values.get("left", self.map_left.isChecked()),
                    auto=self.from_game.isChecked(), detected=sorted(k for k in values if k != "display"),
                    frame=self.frame if self.game_size == dims else None)

    def layout_info(self):
        info = self.geometry()
        for key, widget in (("hud", self.hud), ("map", self.map_size), ("left", self.map_left)):
            widget.setEnabled(key not in info["detected"])
            widget.setToolTip("" if widget.isEnabled() else "Для ручной настройки отключите чтение game.cfg.")
            with QSignalBlocker(widget):
                if key == "left":
                    widget.setChecked(info[key] if not widget.isEnabled() else
                                      self.settings.value("overlays/map_left", False, type=bool))
                else:
                    path = "hud_scale" if key == "hud" else "map_scale"
                    widget.setValue(info[key] if not widget.isEnabled() else
                                    self.settings.value("overlays/"+path, 100, type=int))
                    self.numbers[widget].setText(f"{widget.value()}%")
        w, h = info["size"]
        source = {"manual": "Вручную", "game": "Окно игры", "screen": "Экран", "game.cfg": "game.cfg"}[info["source"]]
        note = ("Нет параметров game.cfg. Проверьте значения вручную." if info["auto"] and not info["detected"]
                else "Из game.cfg взяты заблокированные параметры." if info["detected"] else "Масштаб задан вручную.")
        self.geometry_hint.setText(f"{source} · {w} × {h}. {note}")

    def use_preset(self):
        if not self.preset.isEnabled() or self.active not in PRESETS:
            return
        for key in self.owner.desktop:
            self.settings.setValue(self.path(key, "enabled"), key in PRESETS[self.active])
        self.auto.setChecked(True)
        self.activate(self.active)

    def return_to_card(self):
        key = self.target.currentData()
        edit = self.owner.gallery.configure[key]
        edit.setFocus(Qt.FocusReason.OtherFocusReason)
        scroll = getattr(self.owner.parent(), "scroll", None)
        if scroll and scroll.widget().isAncestorOf(edit):
            scroll.ensureWidgetVisible(self.owner.gallery.tiles[key])

    def remember_move(self, card):
        self.last_move = (card, card.position_key, self.settings.value(card.position_key))
        self.undo.setEnabled(True)
        self.undo.setToolTip("")

    def undo_move(self):
        if self.last_move:
            card, key, old = self.last_move
            if old is None:
                self.settings.remove(key)
            else:
                self.settings.setValue(key, old)
            self.last_move = None
            self.undo.setEnabled(False)
            self.undo.setToolTip("Сначала переместите карточку.")
            card.restore_position()
            self.owner.sync()
            self.preview.update()

    def check_keys(self):
        ids = [w.currentData() for w in self.keys]
        self.conflicts = sorted({k for k in ids if k and ids.count(k) > 1})
        self.conflict.setText("Совпадают клавиши. Повторяющиеся команды приостановлены    "
                              + ", ".join(f"F{k-111}" for k in self.conflicts))
        self.conflict.setVisible(bool(self.conflicts))

    def bind(self, key, widget, title, kind):
        widget.setAccessibleName(title)
        self.controls["overlay_" + key] = (title, widget, kind)
        return widget

    def choice(self, layout, key, title, values, default=None):
        box = self.bind(key, QComboBox(), title, "choice")
        for value, name in values.items():
            box.addItem(name, value)
        if default is not None:
            path = "overlays/" + key
            value = self.settings.value(path, default, type=type(default))
            box.setCurrentIndex(box.findData(value if value in values else default))
            box.currentIndexChanged.connect(lambda: self.settings.setValue(path, box.currentData()))
        layout.addLayout(self.owner.setting_row(title, box))
        return box

    def toggle(self, layout, key, title, default=None):
        widget = self.bind(key, QCheckBox(title), title, "checkbox")
        if default is not None:
            path = "overlays/" + key
            widget.setChecked(self.settings.value(path, default, type=bool))
            widget.toggled.connect(lambda value: self.settings.setValue(path, value))
        layout.addWidget(widget)
        return widget

    def slider(self, layout, key, title, low, high):
        slider = self.bind(key, QSlider(Qt.Orientation.Horizontal), title, "integer")
        slider.setRange(low, high)
        row = self.owner.setting_row(title, slider)
        number = label("", "captionStrong")
        number.setFixedWidth(46)
        row.addWidget(number)
        layout.addLayout(row)
        slider.valueChanged.connect(lambda value: number.setText(f"{value}%"))
        self.numbers[slider] = number
        return slider

    def reflect_alert(self):
        for widget in (self.duration, self.alert_only):
            widget.setEnabled(bool(self.advance.currentData()))
            widget.setToolTip("" if widget.isEnabled() else "Сначала включи напоминания об объектах.")

    def prefix(self):
        return "overlays/" if self.active == "common" else f"overlays/profiles/{self.active}/"

    def path(self, key, field):
        return f"{self.prefix()}{key}/{field}"

    def appearance(self, key):
        scale = self.settings.value(self.path(key, "scale"), 0, type=int)
        opacity = self.settings.value(self.path(key, "opacity"), 100, type=int)
        inherited = not MIN_SCALE <= scale <= MAX_SCALE
        return dict(scale=self.owner.scale_percent if inherited else scale,
                    opacity=max(30, min(100, opacity)), inherit=inherited)

    def readability(self, key):
        return {field: max(slider.minimum(), min(slider.maximum(),
                    self.settings.value(self.path(key, field), 100, type=int)))
                for field, slider in (("background", self.background), ("font", self.font))}

    def reflect(self):
        key = self.target.currentData()
        style = dict(self.appearance(key), **self.readability(key))
        self.font.setEnabled(key != "build")
        self.font.setToolTip("У сборки только значки." if key == "build" else "")
        with QSignalBlocker(self.inherit):
            self.inherit.setChecked(style["inherit"])
        self.scale.setEnabled(not style["inherit"])
        self.scale.setToolTip("Сними галочку общего масштаба для настройки размера." if style["inherit"] else "")
        for slider, field in ((self.scale, "scale"), (self.opacity, "opacity"),
                              (self.font, "font"), (self.background, "background")):
            with QSignalBlocker(slider):
                slider.setValue(style[field])
                self.numbers[slider].setText(f"{style[field]}%")

    def change(self, field, value):
        self.settings.setValue(self.path(self.target.currentData(), field), value)
        self.owner.refresh_appearance()
        self.owner.sync()

    def activate(self, profile):
        for card in self.owner.cards.values():
            card.finish_drag()
        self.active = profile
        self.auto.setToolTip("Для этой настройки сначала выбери позицию." if profile == "common"
                             else "Сменить профиль можно между матчами." if self.match_role is not None
                             else "Применять настройки этой позиции при входе в матч.")
        self.preset.setEnabled(profile in PRESETS and self.match_role is None)
        self.preset.setToolTip(self.auto.toolTip() if not self.preset.isEnabled() else "Сохранить положение и оформление.")
        names = [self.owner.desktop[k].accessibleName() for k in PRESETS.get(profile, ())]
        self.preset_hint.setText("Набор включит автовыбор и оставит карточки " + ", ".join(names) + "."
                                 if names else "Выберите позицию для готового набора. Если роль неизвестна, останется ручной профиль.")
        with QSignalBlocker(self.profile), QSignalBlocker(self.auto):
            self.profile.setCurrentIndex(self.profile.findData(profile))
            self.auto.setEnabled(profile != "common" and self.match_role is None)
            self.auto.setChecked(profile != "common" and self.settings.value(self.prefix() + "automatic", False, type=bool))
        for key, desktop in self.owner.desktop.items():
            game = self.owner.in_game[key]
            default = self.settings.value("overlay", True, type=bool) if key == "build" else True
            common = self.settings.value(f"overlays/{key}/enabled", default, type=bool)
            enabled = self.settings.value(self.path(key, "enabled"), common, type=bool)
            with QSignalBlocker(desktop), QSignalBlocker(game):
                desktop.setChecked(enabled)
                game.setChecked(enabled)
            card = self.owner.cards.get(key)
            if card:
                card.position_key = self.path(key, "position")
                card.restore_position()
        self.owner.refresh_appearance()
        if self.match_role is None:
            self.owner.sync()

    def follow(self, role):
        if role == self.match_role:
            return
        if self.match_role is None:
            self.before_match = self.active
        self.match_role = role
        self.profile.setEnabled(role is None)
        self.profile.setToolTip("Во время игры профиль выбирается по позиции." if role is not None else "")
        use_role = role in ROLES and self.settings.value(f"overlays/profiles/{role}/automatic", False, type=bool)
        self.activate(self.before_match if role not in ROLES else role if use_role else "common")

    def options(self):
        return dict(tier=self.tier.currentData() if self.owner.desktop["metrics"].isChecked() else "off",
                    compact=self.compact.isChecked(), tabLane=self.tab_lane.isChecked(),
                    purchaseSource=self.purchase.currentData(), advance=self.advance.currentData(),
                    duration=self.duration.currentData(), alertsOnly=self.alert_only.isEnabled() and self.alert_only.isChecked(),
                    csTarget=self.settings.value("assistant/cs_target", 7.0, type=float))

    def state(self):
        return dict(profile=self.active, role=self.match_role, selectedCard=self.target.currentData(),
                    tempoView=self.tempo.currentData(), tempoSample=self.tempo_sample.isChecked(),
                    hotkeys=dict(zip(("history", "guide", "pin", "reset"), [w.currentData() for w in self.keys])),
                    conflicts=self.conflicts, compatible=self.safe_mode.isChecked(), trainingCS=self.training_goal.currentData(),
                    presets=PRESETS, readability={k:self.readability(k) for k in self.owner.desktop},
                    layout=dict(geometry=self.geometry(), display=self.display.currentData(), zone=self.zone.currentData(), light=self.light.isChecked(), actualSize=self.full.isChecked(),
                                issues=self.preview.compute()[2], canUndo=bool(self.last_move)),
                    profiles={role: self.settings.value(f"overlays/profiles/{role}/automatic", False, type=bool)
                              for role in ROLES},
                    cards={key: dict(self.appearance(key), enabled=toggle.isChecked())
                           for key, toggle in self.owner.desktop.items()}, **self.options())
