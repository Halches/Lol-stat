"""Выбор частей, защита от повторных записей и управление резервной копией."""
from time import monotonic
from PySide6.QtWidgets import QCheckBox, QGridLayout, QVBoxLayout
from desktop.build_compatibility import normalize_patch
from widgets import button, label, panel

PARTS = {"runes": "Руны", "spells": "Заклинания призывателя", "items": "Предметы"}


class AutoImport:
    def __init__(self, window):
        self.window = window
        self.settings = window.settings
        self.bar, box = panel("homePanel")
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(7)
        box.addWidget(label("Автоимпорт после выбора чемпиона", "captionStrong"))
        checks = QGridLayout()
        self.toggles = {}
        for key, name in PARTS.items():
            control = QCheckBox(name)
            control.setAccessibleName("Автоимпорт · " + name)
            control.setChecked(self.settings.value("import/" + key, False, type=bool))
            control.toggled.connect(lambda enabled, k=key: self.settings.setValue("import/" + k, enabled))
            self.toggles[key] = control
            i = {"runes": (0, 0, 1, 1), "items": (0, 1, 1, 1), "spells": (1, 0, 1, 2)}[key]
            checks.addWidget(control, *i)
        box.addLayout(checks)
        box.addWidget(label("Один раз после фиксации в Solo/Duo или Flex на EUW. "
                            "Чтобы применить другой вариант, нажмите кнопку импорта.", "caption", wrap=True))
        self.warning, layout = panel("homePanel")
        self.warning.hide()
        self.info = label("", "caption", wrap=True)
        layout.addWidget(self.info)
        buttons = QVBoxLayout()
        self.restore = {}
        for key, title in (("selected", "Вернуть руны сборки"), ("before", "Вернуть прежнюю страницу")):
            action = button(title, lambda _=False, k=key: self.window.import_build(restore=k), "tab")
            self.restore[key] = action
            buttons.addWidget(action)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.waiting = None
        self.last = []
        self.last_key = ""
        self.shop_context = None
        self.shop_priority = None

    def register(self, api):
        for name, widget in self.toggles.items():
            api.add("import_auto_" + name, widget.accessibleName(), widget, "checkbox")
        for name, widget in self.restore.items():
            api.add("restore_runes_" + name, widget.text(), widget, "button")

    def key(self):
        draft = self.window.snapshot.get("draftKey") or []
        if len(draft) == 4 and type(draft[3]) is int and draft[3] > 0:
            return "/".join(map(str, (draft[3], draft[2], draft[1])))
        return ""

    def handled(self):
        return self.settings.value("import/handled/" + self.key(), "", type=str).split()

    def _shop_context(self):
        snap = self.window.snapshot
        if snap.get("phase") == "draft" and snap.get("locked") and not snap.get("draftInterrupted") and self.key():
            return snap.get("flowGeneration"), snap.get("queueId"), tuple(snap["draftKey"])
        return None

    def record(self, parts):
        if "items" in parts:
            self.shop_context = self._shop_context()
            self.shop_priority = None
        if not self.key():
            return
        gid = self.key().split("/")[0]
        if self.settings.value("import/game", "", type=str) != gid:
            self.settings.remove("import/handled")
            self.settings.setValue("import/game", gid)
        self.settings.setValue("import/handled/" + self.key(), " ".join(sorted(set(self.handled()) | set(parts))))
        self.settings.sync()
        self.last_key = self.key()
        self.last = []

    def finish_items(self, report):
        if self.shop_context is not None and self.shop_context == self._shop_context():
            self.shop_priority = report.get("shopPriority")

    def state(self):
        return dict(enabled={part: box.isChecked() for part, box in self.toggles.items()},
                    gamePatch=self.window.snapshot.get("gamePatch"),
                    handled=self.handled() if self.key() else [], pending=self.window.export_job is not None,
                    shopPriority=self.shop_priority if self.shop_context == self._shop_context() else None,
                    results=self.last if self.last_key == self.key() else [], protection=self.window.snapshot.get("runeGuard") or {})

    def refresh(self):
        if self.shop_context != self._shop_context():
            self.shop_context = self.shop_priority = None
        snap = self.window.snapshot
        guard = snap.get("runeGuard") or {}
        remaining = guard.get("changedSlots") or []
        changed = guard.get("state") == "changed"
        before = guard.get("before")
        valid = snap.get("phase") == "draft" and snap.get("locked") and not snap.get("draftInterrupted")
        enabled = self.window.export_job is None and not self.window.role_change_pending
        for check in self.toggles.values():
            check.setEnabled(enabled)
            check.setToolTip("" if enabled else "Дождитесь окончания импорта или смены роли.")
        self.warning.setVisible(bool(valid and (changed or before or guard.get("state") == "unknown")))
        title = "Активные руны изменились." if changed else "Копия до импорта сохранена."
        if guard.get("state") == "unknown":
            title = "Не удалось подтвердить активные руны."
        if remaining:
            title += " Изменены позиции " + ", ".join(map(str, remaining)) + "."
        if before:
            title += " До импорта — " + before["name"]
        self.info.setText(title)
        self.info.setToolTip("Изменение активных рун не запускает повторный импорт.")
        for name, widget in self.restore.items():
            visible = bool(valid and guard.get(name) and (name == "before" or changed))
            widget.setVisible(visible)
            widget.setEnabled(enabled and visible)

    def ready(self, now=None):
        w = self.window
        snap = w.snapshot
        build = w.shown_build or {}
        patch = normalize_patch(snap.get("gamePatch"))
        if (w.export_job or w.role_change_pending or snap.get("phase") != "draft" or not snap.get("locked")
                or not self.key() or not build.get("revision") or snap.get("draftInterrupted")
                or not patch or normalize_patch(build.get("patch")) != patch
                or snap.get("queueId") not in (420, 440)):
            self.waiting = None
            return ()
        parts = (build.get("compatibility") or {}).get("parts", {})
        pending = tuple(k for k, box in self.toggles.items() if box.isChecked() and k not in self.handled()
                        and parts.get(k, {}).get("ok") and (k != "spells" or build.get("spellNames")))
        key = (self.key(), w.choice, build["revision"], pending)
        now = monotonic() if now is None else now
        if not self.waiting or key != self.waiting[0]:
            self.waiting = (key, now)
        return pending if now - self.waiting[1] >= 1.2 else ()
