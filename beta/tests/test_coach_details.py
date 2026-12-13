"""Сравниваем только фактически измеренные показатели однородных матчей."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_coach_import as base
from desktop.coach_data import review, insights, matchup, comparison_points
from desktop.draft_analysis import DraftProfiles, describe_profile, visible_ally
from desktop.worker import draft_roster
from desktop.overlay_data import purchase_card
from desktop.match_tools import MatchTools
import overlay_samples


NOW = 1800000000000


def history():
    return [dict(gid=70-i, champ=875, q=420, k=3, d=i+1, a=7, lane="TOP", role="SOLO", dur=1800,
                 dmg=32000, cs=239 if i else 171, vis=24, t=NOW-2400000-i*3000000-(12000000 if i>=2 else 0),
                 win=i<3) for i in range(7)]


def support():
    game, tl, cat = base.fixture()
    game["participants"][0]["teamPosition"] = "UTILITY"
    game["participants"][4]["teamPosition"] = "TOP"
    tl["frames"][10]["events"] = [dict(type="WARD_PLACED", creatorId=1, timestamp=599000)]
    tl["frames"][11]["events"] = [dict(type="WARD_PLACED", creatorId=1, timestamp=604000),
                                  dict(type="WARD_KILL", killerId=1, timestamp=606000)]
    tl["frames"][15]["participantFrames"]["1"]["visionScore"] = 18
    return game, tl, cat


class DetailsTests(unittest.TestCase):
    def test_partial_or_missing_events_never_become_zero(self):
        g, tl, cat = support()
        points = review(g, tl, "user", cat)["points"]
        self.assertEqual([points[t]["wards"] for t in ("10", "15")], [1, 2])
        self.assertEqual(points["10"]["deaths"], 1)
        self.assertEqual(points["15"]["cleared"], 1)
        self.assertEqual(points["15"]["vision"], 18)
        self.assertIsNone(points["10"]["vision"])
        tl["frames"][12].pop("events")
        points = review(g, tl, "user", cat)["points"]
        self.assertIsNone(points["15"]["wards"])
        self.assertIsNone(points["15"]["deaths"])
        self.assertEqual(points["10"]["wards"], 1)
        tl["frames"].pop(3)
        self.assertIsNone(review(g, tl, "user", cat)["points"]["10"]["deaths"])

    def test_different_samples_for_role_and_metric(self):
        g, tl, cat = support()
        rows = [dict(r, review=review(g, tl, "user", cat)) for r in base.rows(NOW)]
        rows[1]["review"]["points"]["15"]["deaths"] = None
        rows[2]["queue"] = 440
        data = insights(rows[::-1], rows[0], NOW)["benchmarks"]["15"]
        self.assertEqual(data["deaths"], dict(count=9, median=1))
        self.assertEqual(data["vision"], dict(count=10, median=18))
        self.assertEqual(data["wards"], dict(count=10, median=2))

    def test_sparse_weeks_never_mix_roles_or_reuse_matches(self):
        rows = base.rows(NOW-2000000000)[:7]
        rows[3]["queue"] = 440
        rows[4]["remake"] = True
        week = insights(rows[::-1], rows[0], NOW)["week"]
        self.assertEqual((week["mode"], week["recent"], week["previous"]), ("matches", 2, 2))
        self.assertEqual(week["recentIds"], ["EUW1_60", "EUW1_59"])
        self.assertEqual(week["previousIds"], ["EUW1_58", "EUW1_55"])
        self.assertFalse(insights(rows[:5], rows[0], NOW)["week"])

    def test_object_examples_only_comparable_older_games(self):
        data = base.rows(NOW)[:7]
        for i, override in enumerate([dict(name="Дракон"), dict(end=1300), dict(sec=400)], 2):
            rep = data[i]["review"]
            data[i]["review"] = dict(rep, objects=[dict(rep["objects"][0], **override)])
        data[5]["queue"] = 440
        summary = insights(data, data[1], NOW)["objectComparisons"][0]
        self.assertEqual([r["id"] for r in summary["examples"]], [data[6]["id"]])
        self.assertEqual(summary["medianTowers"], 1)
        self.assertFalse(insights(data, data[-1], NOW)["objectComparisons"][0]["examples"])

    def test_evidence_and_session_only_for_qualified_matches(self):
        games = history()
        raw = ("Test", [dict(games[0], q=440), dict(games[1], remake=True)] + games, None)
        result = describe_profile(raw, 875, "TOP", now=NOW)
        self.assertEqual(result["n"], 7)
        self.assertEqual(result["session"]["current"]["matches"], ["EUW1_70", "EUW1_69"])
        self.assertEqual(result["session"]["usual"]["count"], 5)
        for tag in result["tags"]:
            self.assertTrue(tag["matches"])
            self.assertTrue(all(mid in result["evidence"] for mid in tag["matches"]))
        tags = {tag["key"]: tag for tag in result["tags"]}
        self.assertEqual(len(tags["G1"]["matches"]), 3)
        self.assertNotIn("EUW1_70", tags["cs"]["passed"])
        self.assertNotIn("session", describe_profile(raw, 875, "TOP", now=NOW+10000000))
        self.assertIsNone(visible_ally(dict(nameVisibilityType="HIDDEN", puuid="hidden", gameName="A", tagLine="B")))

    def test_live_checkpoint_with_legacy_or_missing_metrics(self):
        tool = MatchTools()
        self.addCleanup(tool.close)
        prefs = Mock()
        prefs.guide.currentData.return_value = 0
        cards = {"metrics": {"visual": {"cs": "—", "checkpointDeaths": 0, "checkpointVision": 16}}}
        stats = {"10": {"deaths": dict(median=1, count=5), "vision": dict(median=13, count=4)}}
        for stamp in (600, 601):
            tool.observe((1, 2), 420, {"gameData": {"gameTime": stamp}}, cards, prefs, stats)
        self.assertEqual(len(tool.log), 1)
        self.assertIn("0 смерт.", tool.log[0]["text"])
        self.assertIn("16 обзор", tool.log[0]["text"])
        self.assertNotIn(" CS", tool.log[0]["text"])
        self.assertEqual(len(tool.pending), 1)
        self.assertIn("обзор +3", tool.notification()["text"])
        self.assertEqual(tool.notification()["title"], "Личная норма")


class DetailUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base.PanelTests.setUpClass()
        cls.app = base.PanelTests.app

    setUp = base.PanelTests.setUp
    call = base.PanelTests.call

    def test_coach_example_and_invalid_target(self):
        self.call("click", control="menu_coach")
        self.window.coach.populate({"matches":base.rows(NOW)}, "user")
        self.call("select", control="coach_object_match", value="EUW1_59")
        self.assertEqual(self.call("read", model="coach")["data"]["match"], "EUW1_59")
        result = self.window.automation.dispatch(dict(method="select", control="coach_object_match", value="EUW1_60"))
        self.assertFalse(result["ok"])

    def test_draft_drilldowns_close_on_hidden_profile(self):
        w = self.window
        profile = describe_profile(("Открытый", history(), None), 875, "TOP", now=NOW)
        roster = dict(gameId=55, personal=matchup(base.rows(NOW), "Sett", "Darius", 420, "TOP"),
                      versus="Дариус", allies=[dict(role="TOP", name="Сетт", profile=profile)])
        w.snapshot = dict(phase="draft", locked=True, queueId=420, draftKey=["Sett", "TOP", 875, 55],
                          flowGeneration=1, draft=roster)
        w.paint_snapshot()
        self.app.processEvents()
        self.call("select", control="draft_duel", value="EUW1_59")
        self.assertIn("Смертей до 14 мин", w.draft_screen.duel_detail.text())
        self.call("click", control="draft_comments_top")
        self.app.processEvents()
        self.call("select", control="draft_evidence_top_cs", value="EUW1_70")
        result = w.automation.dispatch(dict(method="select", control="draft_evidence_top_cs", value="EUW1_73"))
        self.assertFalse(result["ok"])
        self.assertTrue(w.draft_screen.cards["allies"][0].comment_popup.isVisible())
        w.snapshot["draft"] = dict(gameId=56, allies=[dict(role="TOP")])
        w.paint_snapshot()
        self.app.processEvents()
        card = w.draft_screen.cards["allies"][0]
        self.assertIsNone(card.comment_popup)
        for field in (card.player_name, card.player_stats, *card.comment_labels, card.more_comments):
            self.assertEqual(field.text(), "")
            self.assertEqual(field.toolTip(), "")
        self.assertNotIn("profile", self.call("read", model="draft")["data"]["allies"][0])
        self.assertFalse(w.draft_screen.duel.isVisible())
        self.assertFalse(w.automation.dispatch(dict(method="select", control="draft_evidence_top_cs", value="EUW1_70"))["ok"])

    def test_revoked_ally_during_refresh_removes_popup_and_all_api_evidence(self):
        w = self.window
        started, finish = Event(), Event()
        def rank(puuid):
            started.set()
            self.assertTrue(finish.wait(8))
            return {"tier": "GOLD", "div": "II", "lp": 33}
        client = Mock(port=1, token="demo")
        client.__copy__ = Mock(return_value=client)
        client.history.return_value = history()
        client.rank.side_effect = rank
        ally = dict(cellId=1, assignedPosition="top", gameName="БылОткрыт", tagLine="EUW",
                    puuid="ally-id", nameVisibilityType="VISIBLE", summonerInfo={"privacy": "PUBLIC"})
        draft = dict(gameId=55, localPlayerCellId=0, myTeam=[ally])
        profiles = DraftProfiles()
        profiles.session = (1, "demo", 55, 0)
        profiles.cache[visible_ally(ally)] = 1, ("БылОткрыт#EUW", history(), None)
        with ThreadPoolExecutor(max_workers=1) as executor:
            def refresh(now):
                roster = draft_roster(draft, w.companion.catalog)
                profiles.apply(roster, draft, client, executor, now, {})
                w.snapshot = dict(phase="draft", locked=True, queueId=420, draftKey=["Sett", "TOP", 875, 55],
                                  flowGeneration=1, draft=roster)
                w.paint_snapshot()
                self.app.processEvents()
            try:
                refresh(2)
                job = profiles.pending[2]
                self.assertTrue(started.wait(2))
                self.call("click", control="draft_comments_top")
                self.call("select", control="draft_evidence_top_cs", value="EUW1_70")
                self.assertIn("БылОткрыт", str(self.call("read", model="draft")["data"]))
                ally["summonerInfo"]["privacy"] = "PRIVATE"
                refresh(3)
                self.assertFalse(profiles.cache)
                self.assertIsNone(w.draft_screen.cards["allies"][0].comment_popup)
                self.assertNotIn("profile", self.call("read", model="draft")["data"]["allies"][0])
            finally:
                finish.set()
            self.assertIsNone(job.result(timeout=2))
            refresh(4)
        client.history.assert_called_once_with("ally-id", n=20)
        client.rank.assert_called_once_with("ally-id")
        for output in (self.call("read", model="draft"), self.call("read", scope="draft"),
                       self.call("describe", scope="draft"), self.call("state")):
            for old in ("БылОткрыт", "EUW1_70", "draft_evidence_top_cs"):
                self.assertNotIn(old, str(output))
        self.assertFalse(w.automation.dispatch(dict(method="select", control="draft_evidence_top_cs",
                                                    value="EUW1_70", allowHidden=True))["ok"])

    def test_exact_provider_in_painted_card_and_unknown_patch(self):
        game = SimpleNamespace(role="TOP", me=dict(c="Sett", items=[]), gold=300)
        catalog = dict(patch="16.24.1", items={"123": dict(g=400, n="Предмет")})
        build = dict(patch="16.24.1", championKey="Sett", role="TOP", source="Lolalytics · EUW",
                     compatibility=dict(parts=dict(items=dict(ok=True))), items=[{"id":123}])
        self.assertIsNone(purchase_card(game, catalog, build, None, "draft", "16.23.2"))
        card = purchase_card(game, catalog, build, None, "draft", "16.24.1")
        with patch.object(overlay_samples, "text") as draw:
            overlay_samples.SampleCard.draw_purchase(Mock(), Mock(), card["visual"])
        self.assertIn(build["source"], [c.args[1] for c in draw.call_args_list])
        sample = overlay_samples.SampleCard(self.window.artwork, {}, kind="purchase")
        card["visual"].update(components=["Меч"], provider="Клиент Riot · последний подходящий Solo/Duo")
        sample.set_content(card)
        full = sample.sizeHint().height()
        sample.set_compact(True)
        self.assertEqual(full - sample.sizeHint().height(), 21)
        self.assertGreater(sample.sizeHint().height(), sample.dimensions["purchase"][1])
