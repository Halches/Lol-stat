"""Советник отличает живые данные, оценки и ручные допущения."""
import copy
import unittest
from types import SimpleNamespace

from desktop.defense_advice import DefenseAdvisor, default_formula_settings
import core


def game(stats=None, *, me=True, enemies=None, time=900):
    raw = {'activePlayer': {'riotId': 'Me#EUW', 'currentGold': 850,
                            'championStats': stats if stats is not None else
                            {'maxHealth': 3000, 'currentHealth': 50, 'armor': 100, 'magicResist': 30}}}
    return SimpleNamespace(raw=raw, me={'riot': 'Me#EUW'} if me else None, t=time, sr=True,
                           enemies=enemies or [{'c': 'Ahri', 'pos': 'MIDDLE'}, {'c': 'Jinx', 'pos': 'BOTTOM'}])


class AdvisorTests(unittest.TestCase):
    def setUp(self):
        self.builds = {('Ahri', 'MIDDLE'): {'dmg': {'ad': 10, 'ap': 80, 'true': 10}},
                       ('Jinx', 'BOTTOM'): {'dmg': {'ad': 90, 'ap': 10, 'true': 0}}}
        self.app = SimpleNamespace(s={'formulas': default_formula_settings()},
                                   data=SimpleNamespace(role_of_champ=lambda c: 'MIDDLE'),
                                   lola_build=lambda c, r: self.builds.get((c, r)))
        self.advisor = DefenseAdvisor(self.app)

    def test_reads_maximum_health_and_normalized_enemy_profiles(self):
        self.advisor.observe(game())
        snap = self.advisor.snapshot()
        self.assertEqual(snap['status'], 'ready')
        self.assertEqual(snap['stats'], {'hp': 3000, 'armor': 100, 'mr': 30})
        self.assertEqual(snap['coverage'], (2, 2))
        for actual, want in zip(snap['mix'], (.5, .45, .05)):
            self.assertAlmostEqual(actual, want)
        self.assertEqual(self.advisor.gold, 850)

    def test_partial_and_stale_profiles_keep_coverage_visible(self):
        del self.builds[('Jinx', 'BOTTOM')]
        self.builds[('Ahri', 'MIDDLE')]['stale'] = True
        self.advisor.observe(game())
        snap = self.advisor.snapshot()
        self.assertEqual(snap['coverage'], (1, 2))
        self.assertIn('1 из 2', snap['source'])
        self.assertIn('кеш', snap['source'])
        self.assertAlmostEqual(snap['mix'][2], .1)

    def test_missing_unknown_or_corrupt_live_stats_do_not_become_zero(self):
        for bad in [{'maxHealth': 3000, 'armor': 100}, {'maxHealth': 0, 'armor': 100, 'magicResist': 30},
                    {'maxHealth': 3000, 'armor': float('nan'), 'magicResist': 30}]:
            self.advisor.observe(game(bad))
            self.assertIsNone(self.advisor.snapshot()['comparison'])
        self.advisor.observe(game(me=False))
        self.assertIsNone(self.advisor.snapshot()['comparison'])

    def test_no_profile_does_not_invent_fifty_fifty_damage(self):
        self.builds.clear()
        self.advisor.observe(game())
        snap = self.advisor.snapshot()
        self.assertIsNone(snap['comparison'])
        self.assertIsNone(snap['mix'])
        self.assertEqual(snap['coverage'], (0, 2))

    def test_manual_values_survive_live_snapshots_and_staleness(self):
        opts = self.app.s['formulas']
        opts.update(auto_stats=False, auto_damage=False, basis='received')
        opts['stats'] = {'hp': 2000, 'armor': 300, 'mr': 0}
        opts['mix'] = {'physical': 50, 'magic': 50, 'true': 0}
        before = copy.deepcopy(opts)
        self.advisor.observe(game())
        self.advisor.mark_stale()
        snap = self.advisor.snapshot()
        self.assertEqual(snap['status'], 'ready')
        self.assertEqual(snap['basis'], 'received')
        self.assertAlmostEqual(snap['comparison']['baseline'], 5000)
        self.assertEqual(opts, before)
        self.advisor.clear()
        self.assertEqual(self.advisor.snapshot()['status'], 'ready')

    def test_disconnect_end_and_new_game_do_not_reuse_live_stats(self):
        self.advisor.observe(game())
        self.advisor.mark_stale()
        self.assertEqual(self.advisor.snapshot()['status'], 'stale')
        self.assertIsNone(self.advisor.snapshot()['comparison'])
        self.advisor.clear()
        self.assertIsNone(self.advisor.snapshot()['comparison'])
        self.advisor.observe(game({'maxHealth': 1000, 'armor': 30, 'magicResist': 30}, time=1))
        self.assertEqual(self.advisor.snapshot()['stats']['hp'], 1000)
        self.assertEqual(self.app.s['formulas']['stats']['hp'], 3000)

    def test_bad_stat_containers_only_disable_the_recommendation(self):
        for value in ([1], 'bad'):
            self.advisor.observe(game(value))
            self.assertIsNone(self.advisor.snapshot()['comparison'])

    def test_parser_and_legacy_cache_never_turn_missing_damage_into_zero(self):
        def parsed(damage):
            variant = {'runes': {'set': {'pri': [8010, 9111, 9105, 8299], 'sec': [8453, 8473]}},
                       'items': {'core': {'set': [6692]}}}
            return core.parse_lola_full({'header': {'damage': damage}, 'summary': {'pick': variant}})
        partial = parsed({'magic': 30})
        self.assertNotIn('dmg', partial)
        self.builds[('Ahri', 'MIDDLE')] = {'dmg': {'ad': 0, 'ap': 30, 'true': 0}}
        self.advisor.observe(game())
        self.assertEqual(self.advisor.snapshot()['coverage'], (1, 2))
        # Подтверждённый источником ноль допустим, пропущенное поле — нет.
        self.builds[('Ahri', 'MIDDLE')] = parsed({'physical': 0, 'magic': 30, 'true': 0})
        self.advisor.observe(game(enemies=[{'c': 'Ahri', 'pos': 'MIDDLE'}]))
        self.assertEqual(self.advisor.snapshot()['coverage'], (1, 1))
        self.assertEqual(self.advisor.snapshot()['mix'], (0, 1, 0))


if __name__ == '__main__':
    unittest.main()
