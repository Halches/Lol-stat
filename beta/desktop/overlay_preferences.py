"""Общие параметры матча и отдельные наборы карточек для пяти позиций."""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QSlider

from desktop.voice_catalog import ROLES
from rank_labels import TIER_RU
from overlay_themes import MIN_SCALE, MAX_SCALE
from widgets import label


class OverlayPreferences:
    def __init__(self, owner, layout, specs):
        self.owner = owner
        self.settings = owner.settings
        self.controls = {}
        self.numbers = {}
        self.active = "common"
        self.match_role = None
        self.profile = self.choice(layout, "profile", "Профиль карточек", {"common": "Общий", **ROLES})
        self.profile.currentIndexChanged.connect(lambda: self.activate(self.profile.currentData()))
        self.auto = self.toggle(layout, "profile_auto", "Включать этот профиль при игре на выбранной позиции")
        self.auto.toggled.connect(lambda on: self.settings.setValue(self.prefix() + "automatic", on))
        layout.addWidget(label("Профиль хранит видимость, расположение, размер и непрозрачность карточек. "
                               "В матче профиль выбирается автоматически.", "caption", wrap=True))
        self.target = self.choice(layout, "card", "Настроить карточку", {s.key: s.title for s in specs})
        self.scale = self.slider(layout, "card_scale", "Размер карточки", MIN_SCALE, MAX_SCALE)
        self.inherit = self.toggle(layout, "card_inherit", "Использовать общий масштаб")
        self.opacity = self.slider(layout, "card_opacity", "Непрозрачность", 30, 100)
        self.target.currentIndexChanged.connect(self.reflect)
        self.scale.valueChanged.connect(lambda value: self.change("scale", value))
        self.opacity.valueChanged.connect(lambda value: self.change("opacity", value))
        self.inherit.toggled.connect(lambda on: self.change("scale", 0 if on else self.scale.value()))
        layout.addWidget(label("Во время матча", "captionStrong"))
        self.compact = self.toggle(layout, "compact", "Показывать подробные показатели только при удержании Tab", False)
        self.tier = self.choice(layout, "tier", "Сравнение с рангом", {"off": "Выкл.", **TIER_RU}, "off")
        layout.addWidget(label("Фарм в минуту сравнивается с целью помощника. Средние ранга за матч берутся "
                               "из Lolalytics для этого чемпиона и позиции в EUW Solo/Duo.", "caption", wrap=True))
        self.purchase = self.choice(layout, "purchase_source", "До покупки",
                                    {"quick_buy": "Быстрый закуп в игре", "draft": "Следующий предмет из драфта"},
                                    "quick_buy")
        self.advance = self.choice(layout, "alert_advance", "До появления объекта",
                                   {0: "Выкл.", 30: "30 секунд", 45: "45 секунд", 60: "1 минута",
                                    90: "1 минута 30 секунд"}, 60)
        self.duration = self.choice(layout, "alert_duration", "Показывать напоминание",
                                    {5: "5 секунд", 10: "10 секунд", 15: "15 секунд", 20: "20 секунд"}, 10)
        self.alert_only = self.toggle(layout, "alert_only", "Скрывать события объектов между напоминаниями", False)
        self.advance.currentIndexChanged.connect(self.reflect_alert)
        self.reflect_alert()
        self.tab_lane = self.toggle(layout, "tab_lane", "Сравнивать меня с соперником на линии при Tab", True)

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

    def reflect(self):
        style = self.appearance(self.target.currentData())
        with QSignalBlocker(self.inherit):
            self.inherit.setChecked(style["inherit"])
        self.scale.setEnabled(not style["inherit"])
        self.scale.setToolTip("Сними галочку общего масштаба для настройки размера." if style["inherit"] else "")
        for slider, field in ((self.scale, "scale"), (self.opacity, "opacity")):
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
        self.activate(self.before_match if role is None else role if use_role else "common")

    def options(self):
        return dict(tier=self.tier.currentData() if self.owner.desktop["metrics"].isChecked() else "off",
                    compact=self.compact.isChecked(), tabLane=self.tab_lane.isChecked(),
                    purchaseSource=self.purchase.currentData(), advance=self.advance.currentData(),
                    duration=self.duration.currentData(), alertsOnly=self.alert_only.isEnabled() and self.alert_only.isChecked(),
                    csTarget=self.settings.value("assistant/cs_target", 7.0, type=float))

    def state(self):
        return dict(profile=self.active, role=self.match_role,
                    profiles={role: self.settings.value(f"overlays/profiles/{role}/automatic", False, type=bool)
                              for role in ROLES},
                    cards={key: dict(self.appearance(key), enabled=toggle.isChecked())
                           for key, toggle in self.owner.desktop.items()}, **self.options())
