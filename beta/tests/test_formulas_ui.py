"""Проверка формул в действующем окне и с настоящими снимками Live Client Data."""
import json
import unittest
from concurrent.futures import Future
from unittest.mock import patch

import test_desktop_audit as checks
import test_voice as voice
from desktop.formula_host import damage_profile
from desktop.defense_advice import SECTIONS


class FormulaWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        checks.DesktopAuditTests.setUpClass()
        cls.app = checks.QApplication.instance()

    def setUp(self):
        self.window = checks.DesktopAuditTests.window(self)
        self.window.live_feed.timer.stop()
        self.host = self.window.formulas
        self.page = self.window.formulas_page
        self.window.show()
        self.window.show_home_page('formulas')
        self.app.processEvents()

    def manual(self):
        self.page.controls.auto_stats.setChecked(False)
        self.page.controls.auto_damage.setChecked(False)

    def raw(self, hp=3000):
        raw = voice.snapshot()
        raw['activePlayer']['championStats'] = dict(maxHealth=hp, currentHealth=10, armor=100, magicResist=30)
        return raw

    def test_navigation_manual_comparison_and_live_chart_changes(self):
        self.assertTrue(self.page.isVisible())
        self.assertIn('formulas', self.window.nav_buttons)
        self.assertIsNone(self.page.summary.snapshot['comparison'])
        self.assertTrue(self.page.summary.chart.isHidden())
        self.assertEqual(self.page.controls.fields['hp'].text(), '—')
        self.manual()
        self.assertTrue(self.page.summary.chart.isVisible())
        self.assertEqual(self.page.summary.snapshot['comparison']['winners'], ['mr'])
        before = list(self.page.summary.chart.bars)
        self.page.controls.fields['hp'].setValue(2000)
        self.assertEqual(self.page.summary.snapshot['comparison']['winners'], ['hp'])
        self.assertNotEqual(self.page.summary.chart.bars, before)
        self.assertIn('2000', self.page.expression.text().replace(' ', ''))

    def test_short_calculator_does_not_reserve_space_for_hidden_sections(self):
        self.window.resize(1570, 940)
        heights = []
        for section in ('damage', 'haste', 'defense'):
            self.page.section.setCurrentIndex(self.page.section.findData(section))
            for _ in range(8):
                self.app.processEvents()
            self.assertEqual([k for k, w in self.page.sections.items() if w.isVisible()], [section])
            heights.append(self.page.height())
        self.assertGreater(heights[0], max(heights[1:]) + 100)

    def test_every_section_has_a_graph_and_game_icons(self):
        for key in SECTIONS:
            with self.subTest(section=key):
                self.page.section.setCurrentIndex(self.page.section.findData(key))
                self.app.processEvents()
                section = self.page.sections[key]
                if key == 'defense':
                    self.manual()
                self.assertTrue(section.chart.bars or section.chart.curves)
                self.assertFalse(section.grab().isNull())
        for key in ('hp', 'armor', 'mr', 'ad', 'ap', 'attack_speed', 'haste', 'movement',
                    'tenacity', 'adaptive', 'crit', 'mana', 'regen', 'lifesteal', 'penetration', 'heal_power'):
            self.assertFalse(self.host.icons.label('stat', key, 22).pixmap().isNull(), key)

    def test_live_match_stale_end_and_manual_state_are_separate(self):
        profiles = dict(dmg=dict(ad=60, ap=40, true=0), damage_schema=1)
        with patch.object(self.host, 'lola_build', return_value=profiles):
            self.host.observe(self.raw(), active=True, session=(1, 42))
        self.assertEqual(self.page.summary.snapshot['stats']['hp'], 3000)
        self.assertEqual(self.page.summary.snapshot['coverage'], (2, 2))
        self.assertEqual(self.page.summary.snapshot['comparison']['winners'], ['mr'])
        self.host.observe(None, active=True, session=(1, 42))
        self.assertEqual(self.page.summary.snapshot['status'], 'stale')
        self.assertIsNone(self.page.summary.snapshot['comparison'])
        self.manual()
        self.page.controls.fields['hp'].setValue(1700)
        self.host.observe(self.raw(5000), active=True, session=(2, 43))
        self.assertEqual(self.page.summary.snapshot['stats']['hp'], 1700)
        self.host.observe(None, active=False, session=(2, 43))
        self.assertIsNone(self.host.defense_advisor.live_stats)
        self.assertEqual(self.page.summary.snapshot['status'], 'ready')
        self.assertEqual(json.loads(self.window.settings.value('formulas/state'))['stats']['hp'], 1700)

    def test_formulas_can_open_in_match_twice_then_return_to_navigation(self):
        self.window.snapshot = dict(phase='game', home=False)
        self.window.paint_snapshot()
        self.assertTrue(self.window.defense_summary.isVisible())
        for action in ('reject', 'accept', 'close', 'reject'):
            self.host.open_formulas()
            self.app.processEvents()
            self.assertTrue(self.page.isVisible())
            self.assertTrue(self.host.dialog.isVisible())
            getattr(self.host.dialog, action)()
            self.app.processEvents()
            self.assertIsNone(self.host.dialog.scroll.widget())
        self.window.snapshot = dict(phase='offline', home=True)
        self.window.paint_snapshot()
        self.host.open_formulas()
        self.app.processEvents()
        self.assertTrue(self.page.isVisible())
        self.assertFalse(self.host.dialog.isVisible())

    def test_profiles_are_loaded_in_background_and_retried_with_delay(self):
        self.window.companion.catalog.update(patch='16.23.1', ids={'122': 'Darius'})
        job = Future()
        with patch.object(self.host.executor, 'submit', return_value=job) as submit:
            self.assertIsNone(self.host.lola_build('Darius', 'ALL'))
            self.assertIsNone(self.host.lola_build('Darius', 'ALL'))
            submit.assert_called_once()
            job.set_result(None)
            self.assertIsNone(self.host.lola_build('Darius', 'ALL'))
            self.assertIsNone(self.host.lola_build('Darius', 'ALL'))
            submit.assert_called_once()


class DamageProfileTests(unittest.TestCase):
    def test_missing_components_are_not_zero_but_confirmed_zero_is_valid(self):
        for damage, valid in (({'magic': 50}, False), ({'physical': 0, 'magic': 50, 'true': 0}, True),
                              ({'physical': 1, 'magic': float('nan'), 'true': 0}, False)):
            with patch('desktop.formula_host.read_build_response', return_value={'header': {'damage': damage}}):
                result = damage_profile({}, 'Ahri', 'ALL', 103)
            self.assertEqual(result is not None, valid)
