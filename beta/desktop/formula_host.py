"""Связь калькуляторов с настройками и общим источником текущего матча."""
import json
from math import isfinite
from time import monotonic

from PySide6.QtWidgets import QDialog, QScrollArea, QVBoxLayout
from .defense_advice import DefenseAdvisor
from .formula_widgets import StatIcons
from .task_queue import QueueExecutor
from .voice_rules import Catalog, game_snapshot
from .worker import read_build_response


class FormulaSettings(dict):
    def __init__(self, settings):
        self.settings = settings
        try:
            saved = json.loads(settings.value('formulas/state', '{}', type=str))
        except (ValueError, TypeError):
            saved = {}
        super().__init__(formulas=saved)

    def save(self):
        self.settings.setValue('formulas/state', json.dumps(self['formulas'], ensure_ascii=False))


def damage_profile(catalog, champion, role, cid):
    raw = read_build_response(catalog, champion, None if role == 'ALL' else role, cid)
    damage = (raw or {}).get('header', {}).get('damage') or {}
    values = [damage.get(key) for key in ('physical', 'magic', 'true')]
    if not all(type(v) in (int, float) and isfinite(v) and v >= 0 for v in values) or not any(values):
        return None
    return dict(dmg=dict(zip(('ad', 'ap', 'true'), values)), damage_schema=1)


class FormulaHost:
    def __init__(self, window):
        self.window = window
        self.s = FormulaSettings(window.settings)
        self.icons = StatIcons()
        self.data = Catalog(window.companion.catalog)
        self.defense_advisor = DefenseAdvisor(self)
        self.executor = QueueExecutor(max_workers=2, priority=70)
        self.profiles = {}
        self.epoch = None
        self.session = None
        self.page = self.summary = self.dialog = None

    @staticmethod
    def fs(value):
        return value

    def lola_build(self, champion, role):
        if not self.defense_advisor.options['auto_damage']:
            return None
        catalog = self.window.companion.catalog
        epoch = catalog.get('patch')
        if epoch != self.epoch:
            for job, _, _ in self.profiles.values():
                if job:
                    job.cancel()
            self.profiles.clear()
            self.epoch = epoch
        key = champion, role
        job, profile, retry = self.profiles.get(key, (None, None, 0))
        if job is not None and job.done():
            try:
                profile = job.result()
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
                profile = None
            job, retry = None, monotonic() + (300 if profile else 60)
        if job is None and monotonic() >= retry:
            cid = next((key for key, value in catalog.get('ids', {}).items() if value == champion), None)
            if cid is not None and epoch:
                job = self.executor.submit(damage_profile, catalog, champion, role, cid)
            else:
                retry = monotonic() + 60
        self.profiles[key] = job, profile, retry
        return profile

    def observe(self, raw, *, active, session=None, role=''):
        if session != self.session:
            self.defense_advisor.clear()
            self.session = session
        if not active:
            self.defense_advisor.clear()
            if self.dialog is not None and self.dialog.isVisible():
                self.dialog.close()
        else:
            self.data = Catalog(self.window.companion.catalog)
            game = game_snapshot(raw, self.data, role)
            if game is None:
                self.defense_advisor.mark_stale()
            else:
                self.defense_advisor.observe(game)
        self.refresh_defense()

    def refresh_defense(self):
        if self.page is not None:
            self.page.refresh_live()
        if self.summary is not None:
            self.summary.refresh()

    def open_formulas(self):
        self.page.section.setCurrentIndex(self.page.section.findData('defense'))
        if self.window.is_home():
            self.window.show_home_page('formulas')
            return
        # Та же вкладка остаётся доступна из матча без смены игрового экрана.
        if self.dialog is None:
            host = self

            class FormulaDialog(QDialog):
                def done(self, result):
                    if self.scroll.widget() is host.page:
                        self.scroll.takeWidget()
                        host.window.workspace.layout().addWidget(host.page)
                        host.page.hide()
                    super().done(result)

            self.dialog = FormulaDialog(self.window)
            self.dialog.setWindowTitle('LoL Helper · Формулы')
            self.dialog.resize(850, 760)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            self.dialog.scroll = scroll
            layout = QVBoxLayout(self.dialog)
            layout.addWidget(scroll)
        if self.dialog.scroll.widget() is not self.page:
            self.dialog.scroll.setWidget(self.page)
        self.page.show()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def close(self):
        if self.dialog is not None:
            self.dialog.close()
        self.executor.shutdown(wait=False, cancel_futures=True)
