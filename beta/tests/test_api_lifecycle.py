"""Привязка живых элементов API к сеансу, спискам и окнам Qt без настоящего LCU."""
import json
from time import time
import unittest
from unittest.mock import patch

import test_connection_ux as ux
import test_coach_details as samples
from test_match_privacy import old_profile
from desktop.champion_stats import parse_tiers
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog


class JournalAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ux.ConnectionUXTests.setUpClass()
        cls.app = ux.ConnectionUXTests.app

    setUp = ux.ConnectionUXTests.setUp
    call = ux.ConnectionUXTests.call

    def rejected(self, code, **request):
        response = self.window.automation.dispatch(request)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], code)

    def show_profile(self, profile, generation=1):
        w = self.window
        w.companion.flow_generation = generation
        w.companion.home_profile = profile
        w.companion.profile_cached = False
        public = {k: v for k, v in profile.items() if k != "_accountKey"}
        w.snapshot = dict(phase="Lobby", home=True, flowGeneration=generation, homeProfile=public)
        w.paint_snapshot()
        self.app.processEvents()

    def test_reconnect_clears_old_models_before_next_lobby_and_rebinds_only_the_right_goal(self):
        w = self.window
        games = samples.base.rows(int(time() * 1000) - 60_000)
        first = dict(old_profile(), _accountKey="first", matches=games)
        other = dict(first, _accountKey="other", profile={"riot": "Other#EUW"},
                     matches=[dict(games[0], id="EUW1_800")])
        self.show_profile(first)
        self.call("click", control="menu_coach")
        self.call("click", control="coach_start")
        saved = w.settings.value("coach/goal/first")
        self.assertTrue(saved)
        self.assertEqual(self.call("read", model="coach")["data"]["match"], "EUW1_60")

        w.snapshot = dict(phase="game", home=False, flowGeneration=1)
        w.paint_snapshot()
        self.assertTrue(self.call("read", model="coach")["data"]["goal"])
        self.rejected("control_disabled", method="click", control="coach_stop", allowHidden=True)
        for profile, generation in ((None, 2), (other, 2), (first, 3)):
            w.companion.flow_generation = generation
            w.companion.home_profile = profile
            w.snapshot = dict(phase="game", home=False, flowGeneration=generation,
                              connection={"profileCached": profile is None, "clientDetected": True})
            w.paint_snapshot()
            self.assertIsNone(self.call("read", model="coach")["data"]["match"])
            self.assertNotIn("EUW1_60", str(self.call("state")))
            self.assertNotIn("EUW1_60", str(self.call("describe")))
            self.rejected("control_disabled", method="click", control="coach_start", allowHidden=True)
            w.coach.stop_goal()
            w.coach.start_goal()
            self.assertEqual(w.settings.value("coach/goal/first"), saved)
            self.assertFalse(w.settings.contains("coach/goal/other"))
        self.show_profile(other, 4)
        coach = self.call("read", model="coach")["data"]
        self.assertEqual(coach["match"], "EUW1_800")
        self.assertFalse(coach["goal"])
        self.show_profile(first, 5)
        self.assertTrue(self.call("read", model="coach")["data"]["goal"])
        self.call("click", control="coach_stop")
        self.assertFalse(w.settings.contains("coach/goal/first"))

    def test_goal_actions_check_the_worker_even_before_qt_gets_the_new_snapshot(self):
        w = self.window
        first = dict(old_profile(), matches=samples.base.rows(int(time() * 1000) - 60_000))
        self.show_profile(first)
        self.assertTrue(w.coach.start.isEnabled())
        w.companion.home_profile = dict(first, _accountKey="other")
        self.rejected("control_disabled", method="click", control="coach_start", allowHidden=True)
        w.coach.start_goal()
        self.assertFalse(w.settings.contains("coach/goal/account"))
        w.companion.home_profile = first
        w.coach.start_goal()
        self.assertTrue(w.settings.contains("coach/goal/account"))
        w.companion.flow_generation += 1
        self.rejected("control_disabled", method="click", control="coach_stop", allowHidden=True)
        w.coach.stop_goal()
        self.assertTrue(w.settings.contains("coach/goal/account"))

    def test_grouped_queues_and_exact_champion_only_for_card_navigation(self):
        games = [("Vi", 420), ("Viktor", 420), ("Ahri", 1700), ("Ahri", 1710), ("Ahri", 420)]
        profile = old_profile()
        profile["matches"] = [dict(profile["matches"][1], id=f"EUW1_{i}", portrait=key, champion=key, queue=q)
                              for i, (key, q) in enumerate(games, 1)]
        self.show_profile(profile)
        self.call("select", control="menu_champions_section", value="ranked")
        self.call("click", control="champion_vi_matches")
        data = self.call("read", model="history")["data"]
        self.assertEqual(data["filters"]["exactChampion"], "Vi")
        self.assertEqual([item["portrait"] for item in data["filteredMatches"]], ["Vi"])
        self.assertEqual(len(self.window.match_history.rows), 1)
        self.call("set", control="history_filter_champion", value="Vi")
        data = self.call("read", model="history")["data"]
        self.assertIsNone(data["filters"]["exactChampion"])
        self.assertEqual([item["portrait"] for item in data["filteredMatches"]], ["Vi", "Viktor"])
        self.call("select", control="menu_champions_section", value="arena")
        self.call("click", control="champion_ahri_matches")
        data = self.call("read", model="history")["data"]
        self.assertEqual(data["filters"]["queue"], "mode:arena")
        self.assertEqual(data["filters"]["queueIds"], [1700, 1710, 1740])
        self.assertEqual([item["queue"] for item in data["filteredMatches"]], [1700, 1710])
        self.assertEqual(len(self.window.match_history.rows), 2)
        self.rejected("invalid_value", method="select", control="history_filter_queue", value="mode:wrong")
        self.call("select", control="history_filter_queue", value=1700)
        self.assertEqual(self.call("read", model="history")["data"]["filteredSummary"]["games"], 1)
        self.call("select", control="history_filter_queue", value="all")
        self.assertEqual(self.call("read", model="history")["data"]["filteredSummary"]["games"], 3)

    def test_special_sections_discard_champion_actions_even_before_delete_later(self):
        w = self.window
        self.show_profile(old_profile())
        self.assertTrue(self.call("read", control="champion_ahri_matches")["data"]["stableId"])
        for section in ("mastery", "synergy"):
            self.call("select", control="menu_champions_section", value=section)
            self.rejected("unknown_control", method="click", control="champion_ahri_matches", allowHidden=True)
            self.call("select", control="champions_section", value="all")
        self.call("select", control="champions_section", value="mastery")
        w.snapshot = dict(phase="offline", home=True, homeProfile=None)
        w.paint_snapshot()
        self.rejected("unknown_control", method="click", control="champion_ahri_matches", allowHidden=True)
        w.open_champion_history("Ahri")
        self.assertEqual(w.home_page, "champions")

    def test_close_retires_popup_controls_and_reopen_has_a_new_window_id(self):
        w = self.window
        profile = samples.describe_profile(("Открытый", samples.history(), None), 875, "TOP", now=samples.NOW)
        roster = dict(gameId=55, allies=[dict(role="TOP", name="Сетт", profile=profile)])
        w.snapshot = dict(phase="draft", queueId=420, draftKey=["Sett", "TOP", 875, 55], draft=roster)
        w.paint_snapshot()
        self.app.processEvents()
        key = "draft_evidence_top_cs"
        self.call("click", control="draft_comments_top")
        wid = self.call("read", control=key)["data"]["scope"]
        self.call("window", window=wid, operation="close")
        QTest.qWait(180)
        self.rejected("unknown_window", method="window", window=wid, operation="restore")
        self.rejected("unknown_control", method="read", control=key)
        self.rejected("unknown_control", method="select", control=key, value="EUW1_70", allowHidden=True)
        self.call("click", control="draft_comments_top")
        self.assertNotEqual(wid, self.call("read", control=key)["data"]["scope"])
        self.call("select", control=key, value="EUW1_70")
        w.draft_screen.cards["allies"][0].comment_popup.reject()
        self.rejected("unknown_control", method="read", control=key)

    def test_semantic_commands_obey_modal_window_and_roots_are_fresh_per_read(self):
        w = self.window
        registry = w.automation.registry
        with patch.object(registry, "roots", wraps=registry.roots) as roots:
            self.call("state")
            self.assertEqual(roots.call_count, 1)
            dialog = QDialog(w)
            dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
            dialog.show()
            self.addCleanup(dialog.close)
            self.app.processEvents()
            windows = self.call("describe")["windows"]
            self.assertEqual(roots.call_count, 2)
        wid = next(item["id"] for item in windows if item["id"].startswith("dialog_"))
        self.assertEqual(self.call("window", window="main", operation="read")["window"]["actions"], ["read"])
        self.assertFalse(self.call("read", control="menu_coach")["data"]["enabled"])
        initial = w.size()
        pos = w.overlays.cards["build"].position
        self.rejected("modal_open", method="overlay_position", overlay="build", x=.2, y=.7)
        self.rejected("modal_open", method="match_panel", action="hide")
        self.rejected("modal_open", method="window", window="main", operation="resize", width=1160, height=770)
        self.assertEqual(w.overlays.cards["build"].position, pos)
        self.assertEqual(w.size(), initial)
        self.call("window", window=wid, operation="resize", width=400, height=260)
        self.assertEqual(dialog.width(), 400)
        dialog.close()
        self.call("overlay_position", overlay="build", x=.2, y=.7)
        self.assertEqual(w.overlays.cards["build"].position, (.2, .7))

    def test_ranking_keeps_distinct_lanes_in_tier_order(self):
        catalog = {"ids": {"103": "Ahri", "99": "Lux"}, "names": {"Ahri": "Ари", "Lux": "Люкс"}}
        objects = ["tierlist", "ranked", "all", "16.24", 103, 2, 151, 51.7, 8.9,
                   {"tier": "5", "games": "6", "wr": "7", "pr": "8", "lane": "c"},
                   {"page": "0", "modeName": "1", "mode": "1", "tier": "d", "region": "2", "patch": "3"},
                   {"cid": "4", "row": "9"}, "middle", "emerald_plus", 14, "support", 99, 5,
                   {"tier": "e", "games": "6", "wr": "7", "pr": "8", "lane": "f"}, {"cid": "4", "row": "i"},
                   {"tier": "h", "games": "6", "wr": "7", "pr": "8", "lane": "f"}, {"cid": "g", "row": "k"},
                   {"cid": "4", "row": "i"}]
        page = '<script type="qwik/json">' + json.dumps({"objs": objects}) + '</script>'
        self.window.tier_list.cache["ranked"] = parse_tiers(page, "ranked", catalog)
        self.call("click", control="menu_tiers")
        rows = self.call("read", model="tierList")["data"]["rows"]
        self.assertEqual([(row["champion"], row["tier"], row["lane"]) for row in rows],
                         [("Ahri", "S", "middle"), ("Lux", "A", "support"), ("Ahri", "D", "support")])
