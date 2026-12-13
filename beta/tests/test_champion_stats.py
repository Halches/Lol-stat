"""Проверки источников без сети и игрового клиента."""
import json
import unittest

from desktop.champion_stats import mastery_rows, parse_tiers, personal_tiers, synergy_rows


CATALOG = {"ids": {"103": "Ahri", "99": "Lux"}, "names": {"Ahri": "Ари", "Lux": "Люкс"}}


class ChampionStatsTests(unittest.TestCase):
    def test_personal_results_skip_remakes_unknown_results_and_other_queues(self):
        game = dict(champion="Ари", portrait="Ahri", win=True, allies=["Lux", "Lux"], queue=1750)
        games = [game, dict(game, win=None), dict(game, remake=True), dict(game, queue=1700, allies=[])]
        tier, = personal_tiers(games, "arena3")
        self.assertEqual((tier["winrate"], tier["score"], tier["games"]), (100, 60, 1))
        pair, = synergy_rows(games)
        self.assertEqual((pair["ally"], pair["games"], pair["wins"]), ("Lux", 1, 1))
        self.assertEqual(personal_tiers(games, "classic"), [])

    def test_mastery_keeps_only_champion_points_and_level(self):
        row = dict(championId=103, championPoints=3400, championLevel=5, puuid="private")
        self.assertEqual(mastery_rows([row, None, dict(row, championId=99999)], CATALOG),
                         [dict(champion="Ahri", name="Ари", points=3400, level=5)])
        self.assertIsNone(mastery_rows({}, CATALOG))

    def test_lolalytics_checks_game_mode_and_patch_and_maps_champion_by_id(self):
        objects = ["tierlist", "aram", "all", "16.24", 103, 2, 151, 51.7, 8.9,
                   {"tier": "5", "games": "6", "wr": "7", "pr": "8"},
                   {"page": "0", "modeName": "1", "mode": "1", "tier": "2", "region": "2", "patch": "3"},
                   {"cid": "4", "row": "9"}]
        page = '<script type="qwik/json">' + json.dumps({"objs": objects}) + '</script>'
        stamp, rows = parse_tiers(page, "aram", CATALOG)
        self.assertEqual(stamp, "Патч 16.24")
        self.assertEqual((rows[0]["name"], rows[0]["winrate"], rows[0]["tier"]), ("Ари", 51.7, "S"))
        with self.assertRaises(ValueError):
            parse_tiers(page, "arena", CATALOG)

    def test_opgg_ranks_and_missing_winrate_are_distinct(self):
        page = ('<title>LoL ARAM: Mayhem Tier List Patch 16.24</title>'
                '{"image_url":"a","id":103,"tier":2,"rank":5}'
                '{"image_url":"b","id":99,"tier":1,"rank":2}')
        _, rows = parse_tiers(page, "mayhem", CATALOG)
        self.assertEqual([r["champion"] for r in rows], ["Lux", "Ahri"])
        self.assertNotIn("winrate", rows[0])
        with self.assertRaises(ValueError):
            parse_tiers(page, "urf", CATALOG)
        urf = page.replace("ARAM: Mayhem", "Ultra Rapid Fire").replace('"tier":', '"win_rate":0.5,"pick_rate":0.03,"tier":')
        self.assertEqual(parse_tiers(urf, "urf", CATALOG)[1][0]["pickrate"], 3)

    def test_classic_shows_source_date(self):
        page = ('League Classic Tier List<time datetime="2026-10-11"></time>'
                '<section class="tier-band" aria-labelledby="tier-T2"><a href="/builds/ahri">'
                '<small>Win rate</small><strong>52%</strong><small>Pick rate</small><strong>12.5%</strong>'
                '</a></section>')
        stamp, rows = parse_tiers(page, "classic", CATALOG)
        self.assertEqual((stamp, rows[0]["tier"], rows[0]["winrate"]), ("11.10.2026", "T2", 52))
