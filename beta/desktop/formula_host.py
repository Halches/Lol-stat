"""Локальные настройки калькуляторов. Источником данных служат поля формы."""
import json

from .defense_advice import clean_settings
from .formula_widgets import StatIcons


class FormulaSettings(dict):
    def __init__(self, settings):
        self.settings = settings
        try:
            saved = json.loads(settings.value('formulas/state', '{}', type=str))
        except (ValueError, TypeError):
            saved = {}
        super().__init__(formulas=clean_settings(saved))

    def save(self):
        self.settings.setValue('formulas/state', json.dumps(self['formulas'], ensure_ascii=False))


class FormulaHost:
    def __init__(self, window):
        self.s = FormulaSettings(window.settings)
        self.icons = StatIcons()
        self.page = None

    @staticmethod
    def fs(value):
        return value

    def refresh_defense(self):
        if self.page is not None:
            self.page.refresh_defense()
