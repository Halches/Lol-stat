"""Ручные формулы, сохранение значений и недоступность в матче."""
import json
import unittest
from unittest.mock import patch

import test_desktop_audit as checks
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

    def call(self, method, **kwargs):
        result = self.window.automation.dispatch(dict(method=method, **kwargs))
        self.assertTrue(result["ok"], result)
        return result["result"]

    def test_navigation_manual_comparison_and_chart_changes(self):
        self.assertTrue(self.page.isVisible())
        self.assertIn('formulas', self.window.nav_buttons)
        self.assertTrue(self.page.summary.chart.isVisible())
        self.assertEqual(self.page.controls.fields['hp'].value(), 3000)
        before = list(self.page.summary.chart.bars)
        self.call('set', control='formula_defense_hp', value=2000)
        data = self.call('read', model='formulas')['data']
        self.assertEqual(data['mode'], 'manual')
        self.assertNotIn('winners', data['comparison'])
        self.assertEqual(data['stats']['hp'], 2000)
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
                self.assertTrue(section.chart.bars or section.chart.curves)
                self.assertFalse(section.grab().isNull())
        for key in ('hp', 'armor', 'mr', 'ad', 'ap', 'attack_speed', 'haste', 'movement',
                    'tenacity', 'adaptive', 'crit', 'mana', 'regen', 'lifesteal', 'penetration', 'heal_power'):
            self.assertFalse(self.host.icons.label('stat', key, 22).pixmap().isNull(), key)

    def test_live_snapshot_does_not_change_manual_values_or_start_profile_requests(self):
        self.call('set', control='formula_defense_hp', value=1700)
        before = self.page.summary.snapshot
        self.window.live_feed.raw_snapshot = {
            'activePlayer': {'currentGold': 888, 'championStats': {'maxHealth': 4950, 'armor': 301, 'magicResist': 75}}}
        with patch('desktop.worker.read_build_response') as network:
            for queue in (420, 440, 3140, 400):
                self.window.snapshot = dict(phase='game', home=False, queueId=queue)
                self.window.paint_snapshot()
                self.window.update_live_cards({})
                self.assertFalse(self.page.isVisible())
                self.assertFalse(hasattr(self.window, 'defense_summary'))
                self.assertFalse(hasattr(self.host, 'observe'))
                self.assertEqual(self.page.summary.snapshot, before)
            network.assert_not_called()
        self.assertEqual(json.loads(self.window.settings.value('formulas/state'))['stats']['hp'], 1700)

    def test_api_cannot_edit_during_match_or_draft_even_with_allow_hidden(self):
        for phase in ('game', 'draft', 'pick', 'ended'):
            self.window.snapshot = dict(phase=phase, home=False, queueId=420)
            self.window.paint_snapshot()
            self.app.processEvents()
            result = self.window.automation.dispatch(dict(method='set', control='formula_defense_hp',
                                                          value=2000, allowHidden=True))
            self.assertFalse(result['ok'], result)
            model = self.call('read', model='formulas')['data']
            self.assertFalse(model['available'])
            self.assertIsNone(model['comparison'])
            self.assertFalse(self.page.isVisible())
        self.window.snapshot = dict(phase='Lobby', home=True)
        self.window.paint_snapshot()
        self.window.show_home_page('formulas')
        self.app.processEvents()
        self.assertTrue(self.page.isVisible())
        self.assertEqual(self.call('read', model='formulas')['data']['stats']['hp'], 3000)

    def test_manual_fields_rebalance_and_persist_in_lobby(self):
        self.call('select', control='formula_section', value='defense')
        self.call('set', control='formula_defense_physical', value=70)
        self.call('set', control='formula_defense_true', value=10)
        self.call('set', control='formula_defense_budget', value=1800)
        self.call('select', control='formula_defense_basis', value='received')
        data = self.call('read', model='formulas')['data']
        self.assertAlmostEqual(sum(data['mix']), 1)
        self.assertEqual(data['basis'], 'received')
        self.assertEqual(data['budget'], 1800)
        self.assertEqual(json.loads(self.window.settings.value('formulas/state'))['budget'], 1800)

    def test_invalid_input_rejected_and_no_match_dialog(self):
        self.assertFalse(self.window.automation.dispatch(dict(method='set', control='formula_defense_budget',
                                                              value=-100))['ok'])
        self.assertFalse(hasattr(self.host, 'open_formulas'))
        self.assertFalse(hasattr(self.page.controls, 'auto_damage'))
        self.assertFalse(hasattr(self.page.controls, 'auto_stats'))
        self.assertFalse(hasattr(self.page.controls, 'gold'))
        self.assertFalse(hasattr(self.page.summary, 'winner'))
