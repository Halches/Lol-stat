import json
import unittest

from desktop.build_compatibility import check_build
from desktop.riot_recommendations import from_pages
from lcu import LCU


PERKS = [8005, 9111, 9104, 8014, 8139, 8106]
SHARDS = [5005, 5008, 5011]


def catalog():
    return {
        "patch": "16.23.1", "ids": {"112": "Viktor"}, "names": {"Viktor": "Виктор"},
        "items": {"1056": {"maps": {"11": True, "12": False}}, "3340": {"maps": {"11": True}}},
    }


def recommended_page(**changes):
    return {
        "recommendationChampionId": 112, "position": "MIDDLE", "mapId": 11,
        "primaryPerkStyleId": 8000, "secondaryPerkStyleId": 8100,
        "perks": [{"id": rune} for rune in PERKS + SHARDS], "summonerSpellIds": [4, 12],
        **changes,
    }


def build(**changes):
    return {
        "championKey": "Viktor", "role": "мид", "patch": "16.23", "mapId": 11,
        "variant": {"prim": 8000, "sec": 8100, "perks": PERKS, "shards": SHARDS},
        "runes": PERKS, "shards": SHARDS,
        "sets": [("Виктор", [("Старт", [1056]), ("Тотемы", [3340])])],
        "spells": [4, 12], "spellIds": [4, 12], **changes,
    }


class ReadOnlyClient(LCU):
    def __init__(self, response):
        super().__init__()
        self.response = response
        self.requests = []

    def call(self, path, method="GET", body=None):
        self.requests.append((path, method, body))
        return self.response


class RiotClientTests(unittest.TestCase):
    def test_live_release_branch_must_match_numeric_version(self):
        version = "16.24.8469498+branch.releases-16-24.code.public.content.release.anticheat.vanguard"
        self.assertEqual(ReadOnlyClient(version).game_version(), "16.24")
        for bad in (version.replace("16-24", "16-23"), version + "\n", "16.24+garbage",
                    "16.24.8+branch.unknown", "16.24.8+branch.releases-16-24/other"):
            with self.subTest(bad=bad):
                self.assertIsNone(ReadOnlyClient(bad).game_version())

    def test_pages_read_the_requested_champion_position_and_map(self):
        client = ReadOnlyClient([recommended_page()])
        self.assertEqual(client.recommended_pages(112, "MIDDLE"), [recommended_page()])
        self.assertEqual(client.requests, [
            ("/lol-perks/v1/recommended-pages/champion/112/position/MIDDLE/map/11", "GET", None),
        ])

    def test_pages_refuse_bad_context_without_request(self):
        client = ReadOnlyClient([recommended_page()])
        for args in ((True, "MIDDLE", 11), (112, "MIDDLE", 12), (112, "ARAM", 11),
                     (112, "MIDDLE/unsafe", 11), (112, "MIDDLE", True), (112, "MIDDLE", 30)):
            with self.subTest(args=args):
                self.assertEqual(client.recommended_pages(*args), [])
        self.assertFalse(client.requests)

    def test_aram_uses_no_position_and_unexpected_response_is_empty(self):
        client = ReadOnlyClient({"pages": [recommended_page()]})
        self.assertEqual(client.recommended_pages(112, "ARAM", 12), [])
        self.assertEqual(client.requests, [
            ("/lol-perks/v1/recommended-pages/champion/112/position/NONE/map/12", "GET", None),
        ])

    def test_game_version_uses_the_installed_game_and_supports_missing_response(self):
        client = ReadOnlyClient("16.23.543.1234")
        self.assertEqual(client.game_version(), "16.23")
        self.assertEqual(client.requests, [("/lol-patch/v1/game-version", "GET", None)])
        for response in (None, {"version": "16.23"}, "unknown", "16"):
            with self.subTest(response=response):
                client.response = response
                self.assertIsNone(client.game_version())


class RiotRecommendationsTests(unittest.TestCase):
    def convert(self, pages, **kwargs):
        return from_pages(pages, catalog(), "Viktor", "MIDDLE", 112, **kwargs)

    def test_exports_only_confirmed_runes_and_spells_as_riot_variant(self):
        builds = self.convert([recommended_page()], patch="16.23")
        self.assertEqual(set(builds), {"riot"})
        recommendation = builds["riot"]
        self.assertEqual(recommendation["source"], "Riot")
        self.assertEqual(recommendation["championKey"], "Viktor")
        self.assertEqual(recommendation["champion"], "Виктор")
        self.assertEqual(recommendation["role"], "мид")
        self.assertEqual(recommendation["variant"],
                         {"prim": 8000, "sec": 8100, "perks": PERKS, "shards": SHARDS})
        self.assertEqual(recommendation["runes"], PERKS)
        self.assertEqual(recommendation["shards"], SHARDS)
        self.assertEqual(recommendation["spells"], [4, 12])
        self.assertEqual(recommendation["spellIds"], [4, 12])
        self.assertEqual(recommendation["spellNames"], ["Скачок", "Телепорт"])
        self.assertTrue(recommendation["canImportRunes"])
        self.assertFalse(recommendation["canImportItems"])
        self.assertEqual(recommendation["sets"], [])
        self.assertEqual(recommendation["items"], [])
        self.assertEqual(recommendation["patch"], "16.23")
        self.assertEqual(recommendation["assetVersion"], "16.23.1")
        self.assertEqual(recommendation["mapId"], 11)
        self.assertNotIn("winRate", recommendation)
        self.assertNotIn("sample", recommendation)

    def test_refuses_pages_with_explicitly_different_context(self):
        for metadata in ({"recommendationChampionId": 17}, {"position": "TOP"}, {"mapId": 12}):
            with self.subTest(metadata=metadata):
                self.assertEqual(self.convert([recommended_page(**metadata)]), {})

    def test_refuses_champion_id_inconsistent_with_catalog_key(self):
        self.assertEqual(from_pages([recommended_page()], catalog(), "Teemo", "MIDDLE", 112), {})

    def test_skips_incomplete_or_invalid_rune_pages(self):
        for perks in (PERKS + SHARDS[:2], PERKS + [5008, 5008, 0], PERKS[:4] + [8139, 8139] + SHARDS):
            with self.subTest(perks=perks):
                bad = recommended_page(perks=[{"id": rune} for rune in perks])
                self.assertEqual(self.convert([bad]), {})
                self.assertIn("riot", self.convert([bad, recommended_page()]))

    def test_valid_runes_remain_available_when_spells_are_unconfirmed(self):
        for spells in ([4, 999], [4, 4], [4, True], [4, "12"], None):
            with self.subTest(spells=spells):
                recommendation = self.convert([recommended_page(summonerSpellIds=spells)])["riot"]
                self.assertTrue(recommendation["canImportRunes"])
                self.assertEqual(recommendation["spells"], [])
                self.assertEqual(recommendation["spellIds"], [])
                self.assertEqual(recommendation["spellNames"], [])
                self.assertIsNone(recommendation["patch"])


class BuildCompatibilityTests(unittest.TestCase):
    def check(self, assembly, **kwargs):
        return check_build(catalog(), assembly, champion="Viktor", role="MIDDLE", **kwargs)

    def test_matches_game_and_public_versions_and_russian_role(self):
        for patch in ("16.23", "16.23.1", "26.23", "2026.23"):
            with self.subTest(patch=patch):
                result = self.check(build(patch=patch))
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["errors"], [])
                self.assertTrue(all(part["ok"] for part in result["parts"].values()))
                self.assertEqual(json.loads(json.dumps(result)), result)

    def test_accepts_v3_localized_role_labels(self):
        for role, label in (("TOP", "Верх"), ("JUNGLE", "Лес"), ("MIDDLE", "Центр"),
                            ("BOTTOM", "Низ"), ("UTILITY", "Поддержка")):
            with self.subTest(role=role):
                result = check_build(catalog(), build(role=label), champion="Viktor", role=role)
                self.assertTrue(result["ok"], result)

    def test_wrong_global_context_disables_every_part(self):
        for metadata in ({"patch": "26.22"}, {"championKey": "Teemo"}, {"role": "топ"},
                         {"mapId": 12}, {"mode": "ARAM"}, {"mapId": None, "queueId": 1700},
                         {"map_id": 30}, {"gameMode": "CHERRY"}, {"queue": {"id": 1700}}):
            with self.subTest(metadata=metadata):
                result = self.check(build(**metadata))
                self.assertFalse(result["ok"])
                self.assertTrue(result["errors"])
                self.assertTrue(all(not part["ok"] for part in result["parts"].values()), result)

    def test_unknown_patch_and_mode_warn_without_using_asset_patch_as_evidence(self):
        result = self.check(build(patch=None, assetVersion="26.22", mapId=None, queueId=9999))
        self.assertTrue(result["ok"], result)
        self.assertTrue(any("патч" in message.lower() for message in result["warnings"]))
        self.assertTrue(any("режим" in message.lower() for message in result["warnings"]))

    def test_checks_all_exported_sets_including_non_core_blocks(self):
        result = self.check(build(sets=[
            ("Первый", [("Основа", [1056])]),
            ("Второй", [("Основа", [1056]), ("Тотемы", [9876])]),
        ]))
        self.assertFalse(result["ok"])
        self.assertFalse(result["parts"]["items"]["ok"])
        self.assertTrue(any("9876" in message for message in result["parts"]["items"]["errors"]))
        self.assertTrue(result["parts"]["runes"]["ok"])
        self.assertTrue(result["parts"]["spells"]["ok"])

    def test_refuses_empty_or_invalid_exported_sets(self):
        for sets in ([], [("Пусто", [("Основа", [])])], [("Ошибка", [("Основа", ["1056"])])],
                     [("Ошибка", [("Основа", True)])], [("Ошибка", {"Основа": [1056]})]):
            with self.subTest(sets=sets):
                self.assertFalse(self.check(build(sets=sets), parts=("items",))["ok"])

    def test_uses_explicit_catalog_map_availability(self):
        assembly = build(role="ARAM", mapId=12, sets=[("Виктор", [("Основа", [1056])])])
        result = check_build(catalog(), assembly, champion="Viktor", role="ARAM", map_id=12, parts=("items",))
        self.assertFalse(result["ok"])
        self.assertTrue(any("1056" in message and "карте" in message for message in result["errors"]))

    def test_warns_when_item_map_availability_is_missing(self):
        current_catalog = catalog()
        current_catalog["items"]["1056"] = {"n": "Кольцо Дорана"}
        result = check_build(current_catalog, build(), champion="Viktor", role="MIDDLE", parts=("items",))
        self.assertTrue(result["ok"], result)
        self.assertTrue(any("1056" in message and "карте" in message for message in result["warnings"]))

    def test_rejects_incomplete_runes_and_a_different_visible_page(self):
        for assembly in (build(variant={}), build(variant={**build()["variant"], "shards": []}),
                         build(runes=PERKS[:3] + [8017] + PERKS[4:]), build(canImportRunes=False)):
            with self.subTest(assembly=assembly):
                result = self.check(assembly, parts=("runes",))
                self.assertFalse(result["ok"])
                self.assertEqual(set(result["parts"]), {"runes"})

    def test_rejects_unknown_duplicate_or_inconsistent_spell_ids(self):
        for spell_ids, spells in (([4, 999], [4, 999]), ([4, 4], [4, 4]), ([4, True], [4, True]),
                                 ([4, 12], None), ([4, 12], [12, 4]), ([4, 999], [4, 12])):
            with self.subTest(spell_ids=spell_ids, spells=spells):
                result = self.check(build(spellIds=spell_ids, spells=spells), parts=("spells",))
                self.assertFalse(result["ok"])
                self.assertEqual(set(result["parts"]), {"spells"})

    def test_riot_has_independent_importable_parts(self):
        assembly = from_pages([recommended_page()], catalog(), "Viktor", "MIDDLE", 112)["riot"]
        result = self.check(assembly)
        self.assertFalse(result["ok"])
        self.assertTrue(result["parts"]["runes"]["ok"])
        self.assertTrue(result["parts"]["spells"]["ok"])
        self.assertFalse(result["parts"]["items"]["ok"])
        self.assertTrue(any("Riot" in message for message in result["parts"]["items"]["errors"]))
        self.assertTrue(self.check(assembly, parts=("runes", "spells"))["ok"])

    def test_rejects_an_unknown_requested_part(self):
        self.assertFalse(self.check(build(), parts=("skills",))["ok"])
