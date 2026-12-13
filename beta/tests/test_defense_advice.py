"""Калькулятор использует только ручные значения, включая миграцию прежних настроек."""
import copy
import json
import unittest
from unittest.mock import Mock

from desktop.defense_advice import clean_settings, default_formula_settings, manual_comparison
from desktop.formula_host import FormulaSettings


class ManualDefenseTests(unittest.TestCase):
    def test_default_is_manual_with_no_access_to_live_profile_fields(self):
        options = default_formula_settings()
        self.assertEqual(set(options), {"stats", "mix", "basis", "section", "calculators", "budget"})
        self.assertEqual(manual_comparison(options)["mode"], "manual")

    def test_legacy_auto_flags_and_match_data_cannot_be_reactivated(self):
        old = dict(default_formula_settings(), auto_stats=True, auto_damage=True, gold=888,
                   live_stats={"hp": 5000}, estimated_mix=[0, 1, 0], stats={"hp": 1940}, budget=731)
        source = Mock()
        source.value.return_value = json.dumps(old)
        model = FormulaSettings(source)
        model.save()
        saved = json.loads(source.setValue.call_args.args[1])
        for field in ("gold", "live_stats", "estimated_mix", "auto_stats", "auto_damage"):
            self.assertNotIn(field, saved)
        result = manual_comparison(saved)
        self.assertEqual(result["stats"]["hp"], 1940)
        self.assertEqual(result["budget"], 731)
        self.assertEqual(result["mix"], (0.6, 0.4, 0))

    def test_sections_and_other_calculators_survive_migration(self):
        old = {"section":"haste", "calculators":{"haste":{"ability":45}}, "basis":"received"}
        saved = clean_settings(old)
        self.assertEqual(saved["calculators"], old["calculators"])
        self.assertEqual(saved["section"], "haste")
        self.assertEqual(saved["basis"], "received")
        old["calculators"]["haste"]["ability"] = 5
        self.assertEqual(saved["calculators"]["haste"]["ability"], 45)

    def test_corrupt_settings_are_not_interpreted_as_measurements(self):
        for value in (None, [], {"stats":"bad", "basis":{}, "section":[], "budget":True},
                      {"mix":{"physical":float("nan")}, "stats":{"armor":float("inf")}}):
            self.assertEqual(clean_settings(value), default_formula_settings())

    def test_all_three_results_are_in_fixed_order_without_a_winner(self):
        for hp in (1000, 2000, 3000, 5000):
            options = default_formula_settings()
            options["stats"]["hp"] = hp
            data = manual_comparison(options)["comparison"]
            self.assertEqual([r["key"] for r in data["rows"]], ["hp", "armor", "mr"])
            self.assertNotIn("winners", data)
            for item in data["rows"]:
                self.assertAlmostEqual(item["gain"], item["ehp"]/data["baseline"] - 1)

    def test_zero_budget_compares_equal_gains(self):
        result = manual_comparison(dict(default_formula_settings(), budget=0))
        self.assertEqual([row["gain"] for row in result["comparison"]["rows"]], [0, 0, 0])

    def test_zero_total_damage_shows_error_instead_of_guessing(self):
        options = dict(default_formula_settings(), mix={"physical":0, "magic":0, "true":0})
        model = manual_comparison(options)
        self.assertEqual(model["status"], "invalid")
        self.assertIsNone(model["comparison"])

    def test_basis_does_not_modify_manual_fields(self):
        options = dict(default_formula_settings(), basis="received")
        original = copy.deepcopy(options)
        result = manual_comparison(options)
        self.assertEqual(options, original)
        self.assertNotEqual(result["comparison"]["mix"], result["mix"])
