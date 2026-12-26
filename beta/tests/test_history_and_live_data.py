"""Потерянные поля клиента, ремейки и частично загруженный состав."""
from copy import deepcopy
from datetime import datetime
import unittest
from unittest.mock import Mock

import test_desktop_audit  # noqa: F401 — окружение Qt и пути desktop
from draft import match_facts
import test_voice as voice
from desktop.draft_analysis import describe_profile
from desktop.home_data import read_home
from desktop.live_overlays import live_cards
from desktop.voice_rules import VoiceRules
from home import filter_matches, summarize_matches
from lcu import LCU


class HistoryTests(unittest.TestCase):
    def test_remake_real_zero_and_unknown_have_distinct_meanings(self):
        now = datetime.now().astimezone()
        client = LCU()
        client.me = Mock(return_value={"riot": "Тест", "puuid": "self"})
        client.ranked_overview = Mock(return_value={})
        client.champion_mastery = Mock(return_value=[])

        def match(mid, **stats):
            return dict(queueId=420, gameId=mid, gameDuration=1200, gameCreation=int(now.timestamp()*1000)-mid*1000,
                        participantIdentities=[dict(participantId=1, player={"puuid": "self"})],
                        participants=[dict(participantId=1, championId=103, stats=stats)])

        data = [match(1, win=True, totalMinionsKilled=145, neutralMinionsKilled=None),
                match(2, win=False, gameEndedInEarlySurrender=True, kills=10, deaths=1, assists=10,
                      totalMinionsKilled=99, neutralMinionsKilled=10),
                match(3, win=True, kills=0, deaths=0, assists=0, totalDamageDealtToChampions=0,
                      totalMinionsKilled=0, neutralMinionsKilled=0),
                match(4, win=False, kills=True, deaths=-1, assists=1, totalDamageDealtToChampions=-1)]
        client.call = Mock(return_value={"games": {"games": data}})
        profile = read_home(client, dict(voice.CATALOG, patch="16.24"), Mock(), now)
        rows = profile["matches"]
        self.assertEqual(profile["weekly"]["solo"], {"wins": 2, "games": 3, "complete": True})
        self.assertEqual(len(filter_matches(rows, result="loss")), 1)
        self.assertIsNone(rows[1]["win"])
        self.assertEqual(rows[0]["kda"], [None, None, None])
        self.assertIsNone(rows[0]["cs"])
        self.assertIsNone(rows[0]["damage"])
        self.assertEqual(rows[2]["damage"], 0)
        self.assertEqual(rows[3]["kda"], [None, None, 1])
        summary = summarize_matches(rows)
        self.assertEqual((summary["games"], summary["resultGames"], summary["wins"]), (4, 3, 2))
        self.assertEqual((summary["kdaGames"], summary["csGames"], summary["csPerMinuteGames"]), (1, 1, 1))
        self.assertEqual((summary["kda"], summary["cs"], summary["csPerMinute"]), (0, 0, 0))
        self.assertEqual(sum(day["games"] for day in summary["trends"]["games"]), 4)
        self.assertEqual(summary["trends"]["win"], [False, True, None, True])
        self.assertFalse(filter_matches([dict(rows[1], win=False)], result="loss"))
        raw = client.history("self")
        self.assertEqual(describe_profile(("Тест", raw, None), 103, "TOP")["kda"], 0)
        self.assertIsNone(describe_profile(("Тест", raw[:1]*6, None), 103, "TOP")["kda"])
        facts = match_facts("EUW1_1", describe_profile(("Тест", raw, None), 103, "TOP")["evidence"]["EUW1_1"])
        self.assertIn("— / — / —", facts)


class LiveDataTests(unittest.TestCase):
    def test_ranked_comparison_requires_five_distinct_players_on_each_team(self):
        raw = voice.snapshot(items=[1001])
        players = raw["allPlayers"]
        for i in range(7):
            players.append(dict(deepcopy(players[0]), riotId=f"p{i}#EUW", team="ORDER" if i < 4 else "CHAOS",
                                championName=f"c{i}", rawChampionName=f"game_character_displayname_c{i}"))
        for queue in (420, 440):
            def cards():
                return live_cards(raw, voice.CATALOG, options={"queue": queue})

            self.assertEqual(cards()["tab"]["visual"]["gold"], [1500, 900])
            last = players.pop()
            self.assertNotIn("tab", cards())
            self.assertEqual(len(cards()["standings"]["visual"]["rows"]), 9)
            players.append(players[1])
            self.assertNotIn("tab", cards())
            players[-1] = dict(last, team="ORDER")
            self.assertNotIn("tab", cards())
            players[-1] = last
            self.assertIn("tab", cards())

    def test_unknown_slot_does_not_trigger_a_purchase(self):
        for item in (None, -1, 0, True, "1001"):
            rules = VoiceRules(voice.CATALOG)
            enabled = voice.selected("powerspike")
            for t, items in [(300, [item]), (301, [3000]), (302, []), (303, [3000])]:
                phrases = rules.tick(voice.snapshot(t=t, items=items), "TOP", enabled)
                self.assertEqual(phrases, ["item"] if t == 303 else [], (item, t))
