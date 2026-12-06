"""Численные контрпримеры к неверному сравнению защитных характеристик."""
import math
import unittest

from desktop import game_formulas as f


class DefenseMathTests(unittest.TestCase):
    def test_equal_budget_mixed_damage_and_winner_changes(self):
        result = f.compare_defenses(3000, 100, 30, (60, 40, 0))
        self.assertAlmostEqual(result['baseline'], 4936.708860759493)
        rows = {r['key']: r for r in result['rows']}
        self.assertAlmostEqual(rows['hp']['gain'], .15)
        self.assertAlmostEqual(rows['armor']['gain'], .12857142857142856)
        self.assertAlmostEqual(rows['mr']['gain'], .19032513877874702)
        self.assertEqual(result['winners'], ['mr'])
        self.assertEqual(f.compare_defenses(2000, 100, 30, (60, 40, 0))['winners'], ['hp'])
        self.assertEqual(f.compare_defenses(3000, 100, 30, (90, 10, 0))['winners'], ['armor'])

    def test_true_damage_ties_and_zero_budget(self):
        result = f.compare_defenses(2000, 100, 100, (0, 0, 100))
        self.assertEqual([r['gain'] for r in result['rows']], [.225, 0, 0])
        self.assertEqual(f.compare_defenses(2000, 100, 100, (50, 50, 0), 0)['winners'], ['hp', 'armor', 'mr'])
        self.assertAlmostEqual(f.effective_health(2000, 100, 100, (50, 50, 0)), 4000)

    def test_received_damage_uses_relative_mitigation(self):
        result = f.compare_defenses(3000, 100, 100, (50, 50, 0), 2000, basis='received')
        self.assertAlmostEqual(result['rows'][1]['gain'], .2)
        # При исходных 300 брони и 0 MR полученные доли 50/50
        # соответствуют исходному составу 80/20.
        result = f.compare_defenses(2000, 300, 0, (50, 50, 0), 1200, basis='received')
        self.assertAlmostEqual(result['baseline'], 5000)
        self.assertAlmostEqual(result['rows'][1]['gain'], 1 / (.5 * 400 / 460 + .5) - 1)

    def test_negative_resists_and_penetration_order(self):
        self.assertEqual(f.resistance_multiplier(-100), 1.5)
        self.assertAlmostEqual(f.effective_health(2000, -100, 0, (1, 0, 0)), 1333.3333333333)
        self.assertEqual(f.penetrated_resistance(100, percent_pen=40, flat_pen=20), 40)
        self.assertEqual(f.penetrated_resistance(100, flat_reduction=20, percent_reduction=25, percent_pen=50, flat_pen=10), 20)
        self.assertEqual(f.penetrated_resistance(10, flat_pen=50), 0)
        self.assertEqual(f.penetrated_resistance(10, flat_reduction=30, percent_pen=50, flat_pen=20), -20)

    def test_invalid_inputs_never_produce_a_recommendation(self):
        for args in [(0, 100, 30, (60, 40, 0)), (2000, math.nan, 30, (60, 40, 0)),
                     (2000, 100, None, (60, 40, 0)), (2000, 100, 30, (0, 0, 0)),
                     (2000, 100, 30, (-10, 110, 0)), (True, 100, 30, (60, 40, 0))]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                f.compare_defenses(*args)
        with self.assertRaises(ValueError):
            f.compare_defenses(2000, 100, 30, (60, 40, 0), basis='wrong')

    def test_share_edit_keeps_other_proportions_and_total(self):
        self.assertEqual(f.rebalance_mix((60, 40, 0), 0, 90), (90, 10, 0))
        self.assertEqual(f.rebalance_mix((60, 40, 0), 2, 100), (0, 0, 100))
        self.assertEqual(f.rebalance_mix((100, 0, 0), 0, 60), (60, 20, 20))
        self.assertEqual(f.rebalance_mix((0, 0, 0), 0, 60), (60, 20, 20))


class OtherFormulaTests(unittest.TestCase):
    def test_crit_spell_scaling_and_damage_types_are_independent(self):
        result = f.attack_output(ad=200, ap=100, base=100, ad_ratio=.5, ap_ratio=.6,
                                 attack_speed=2, crit_chance=50, crit_multiplier=2,
                                 armor=100, mr=50, damage_type='magic')
        self.assertAlmostEqual(result['attack'], 150)
        self.assertAlmostEqual(result['dps'], 300)
        self.assertAlmostEqual(result['spell'], 260 / 1.5)

    def test_haste_frequency_and_cap(self):
        self.assertEqual(f.haste_output(10, 100)['cooldown'], 5)
        self.assertAlmostEqual(f.haste_output(10, 40, 20)['cooldown'], 6.25)
        self.assertAlmostEqual(f.haste_output(12, 500, 500)['cooldown'], 2)

    def test_movement_caps_and_slow_resistance(self):
        for raw, want in [(180, 200), (400, 400), (415, 415), (490, 475), (600, 530)]:
            self.assertAlmostEqual(f.movement_output(raw)['speed'], want)
        self.assertEqual(f.movement_output(400, slow=40, slow_resist=50)['speed'], 320)

    def test_heal_power_does_not_increase_vamp_regen_or_wound_shields(self):
        result = f.restoration_output(base_regen=10, regen_bonus=100, seconds=10, damage=300,
                                      lifesteal=10, omnivamp=10, heal=200, shield=200, power=20, wounds=40)
        self.assertAlmostEqual(result['regen'], 24)
        self.assertAlmostEqual(result['life'], 18)
        self.assertAlmostEqual(result['omni'], 18)
        self.assertAlmostEqual(result['heal'], 144)
        self.assertAlmostEqual(result['shield'], 240)
        self.assertAlmostEqual(f.restoration_output(damage=300, omnivamp=10, aoe_nonchamp=True)['omni'], 10)


if __name__ == '__main__':
    unittest.main()
