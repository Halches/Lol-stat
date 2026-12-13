"""Локальные проверки истории, кеша и видимости в драфте без подключения к LoL."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, call, patch

from desktop.draft_analysis import DraftProfiles, read_profile, visible_ally
from desktop.home_data import read_home
from desktop.profile_memory import ProfileMemory
from desktop.worker import Companion, draft_roster
from lcu import LCU


NOW = datetime(2026, 12, 14, 15).astimezone()
STAMP = int(NOW.timestamp() * 1000)
CATALOG = dict(ids={"103": "Ahri", "112": "Viktor"}, names={"Ahri": "Ари", "Viktor": "Виктор"},
               patch="16.23.1")


def game(gid, queue, **extra):
    return dict(gameId=gid, queueId=queue, gameDuration=1350, gameCreation=STAMP - gid,
                participantIdentities=[dict(participantId=1, player={"puuid": "self"})],
                participants=[dict(participantId=1, teamId=100, championId=103, stats=dict(win=True)),
                              dict(participantId=2, teamId=100, championId=112)], **extra)


def old_profile():
    own = dict(id="EUW1_5", queue=420, champion="Ари", portrait="Ahri", allies=["Viktor"],
               playedAt=STAMP - 100, win=True, duration=1200, kda=[4, 2, 5])
    custom = dict(own, id="EUW1_99", queue=0, champion="Не показывать", portrait="Private",
                  playedAt=STAMP - 1, win=False, review={"secret": "custom"})
    return dict(_accountKey="account", profile={"riot": "Demo#EUW"}, ranks={}, weekly={}, trend={},
                month=dict(year=NOW.year, month=NOW.month, today=NOW.day, days={NOW.day: 2},
                           available=True, complete=True, firstKnownDay=1),
                range=[1, STAMP], historyAvailable=True, historyHasMore=False, historyInterrupted=False,
                matches=[custom, own])


class MatchPrivacyTests(unittest.TestCase):
    def test_parser_rejects_custom_or_unconfirmed_queue_but_preserves_raw_page_length(self):
        invalid = [game(1, q) for q in (0, "0", -1, None, False, True)]
        invalid.extend([game(2, 420, gameType="CUSTOM_GAME"), game(3, 440, isCustomGame=True)])
        page = invalid + [game(4, 420), game(5, 450), game(6, 1750)]
        client = LCU()
        client.call = Mock(return_value={"games": {"games": page}})
        rows, more = client.history_page("self", n=len(page))
        self.assertTrue(more)
        self.assertEqual([row["q"] for row in rows], [420, 450, 1750])
        self.assertEqual([row["allies"] for row in rows], [[112], [112], []])
        self.assertEqual(client.history("self"), rows)
        client.call.side_effect = [invalid[0], invalid[-1], page[-1]]
        self.assertIsNone(client.game(1))
        self.assertIsNone(client.game(3))
        self.assertEqual(client.game(6), page[-1])

    def test_filtered_empty_page_continues_to_ranked_and_other_modes(self):
        client = Mock()
        client.me.return_value = dict(riot="Demo#EUW", puuid="self")
        client.ranked_overview.return_value = {}
        client.history_page.side_effect = [
            ([dict(gid=1, q=0, t=STAMP, win=True)], True),
            ([dict(gid=2, q=420, t=STAMP, win=True), dict(gid=3, q=450, t=STAMP, win=False),
              dict(gid=4, q=440, t=STAMP, win=False, gameType="CUSTOM_GAME")], False)]
        profile = read_home(client, CATALOG, Mock(record=Mock(return_value={})), NOW)
        self.assertEqual([row["queue"] for row in profile["matches"]], [420, 450])
        self.assertEqual(profile["month"]["days"], {NOW.day: 2})
        self.assertEqual(profile["weekly"]["flex"]["games"], 0)
        self.assertEqual(profile["weekly"]["solo"]["wins"], 1)
        self.assertFalse(profile["historyHasMore"])
        self.assertEqual(client.history_page.call_args_list,
                         [call("self", n=20, offset=0), call("self", n=20, offset=20)])

    def test_old_cache_is_filtered_without_rewriting_and_new_cache_has_no_custom_data(self):
        with TemporaryDirectory() as temp:
            stored = old_profile()
            path = Path(temp) / "old.json"
            raw = json.dumps(dict(version=1, savedAt=1, data=stored))
            path.write_text(raw, encoding="utf-8")
            memory = ProfileMemory(path)
            loaded = memory.load()
            self.assertEqual(loaded["matches"], stored["matches"][1:])
            self.assertEqual(loaded["month"]["days"], {NOW.day: 1})
            self.assertEqual(path.read_text(encoding="utf-8"), raw)
            with (patch("desktop.worker.read_catalog", return_value=CATALOG),
                  patch.object(Companion, "update_catalog", return_value=CATALOG)):
                worker = Companion(Mock(port=None), profile_memory=memory)
                self.addCleanup(worker.close)
                worker.catalog_job.result(timeout=2)
            self.assertEqual(worker.latest_match["id"], "EUW1_5")
            worker.apply_home_profile(dict(stored, historyInterrupted=True))
            self.assertEqual(worker.home_profile["matches"], loaded["matches"])
            self.assertNotIn("EUW1_99", path.read_text(encoding="utf-8"))
            memory.save(stored)
            self.assertEqual(len(stored["matches"]), 2)
            self.assertEqual(stored["month"]["days"], {NOW.day: 2})
            self.assertEqual(memory.load()["matches"], loaded["matches"])
            self.assertNotIn("secret", path.read_text(encoding="utf-8"))
            memory.save(dict(stored, matches=stored["matches"][:1]))
            self.assertEqual(memory.load()["matches"], [])
            self.assertEqual(memory.load()["month"]["days"], {})


class DraftPrivacyTests(unittest.TestCase):
    ally = dict(cellId=1, puuid="ally-id", gameName="Друг", tagLine="EUW", nameVisibilityType="VISIBLE",
                summonerInfo={"privacy": "PUBLIC"})

    def test_profile_cannot_continue_or_return_data_from_a_reconnected_client(self):
        identity = visible_ally(self.ally)
        for step in ("start", "me", "history", "rank"):
            with self.subTest(step=step):
                client = Mock(port=1, token="demo")

                def interrupt(*args, **kwargs):
                    if step == "history":
                        client.port = None
                    else:
                        client.token = "changed"
                    return dict(puuid="other", riot="other#EUW")

                if step == "start":
                    client.port = None
                else:
                    getattr(client, step).side_effect = interrupt
                self.assertIsNone(read_profile(client, None if step == "me" else identity, Event()))
                if step in ("start", "me"):
                    client.history.assert_not_called()
                if step != "rank":
                    client.rank.assert_not_called()
                else:
                    client.rank.assert_called_once_with("ally-id")

    def test_ambiguity_blocks_even_initial_history_and_rank_queries(self):
        self.assertEqual(visible_ally(self.ally), ("ally-id", "Друг#EUW"))
        nested = dict(nameVisibilityType="VISIBLE", summonerInfo=dict(privacy="PUBLIC", puuid="ally-id",
                                                                     gameName="Друг", tagLine="EUW"))
        self.assertEqual(visible_ally(nested), visible_ally(self.ally))
        for change in (dict(nameVisibilityType="HIDDEN"), dict(nameVisibilityType=None),
                       dict(summonerInfo=None), dict(summonerInfo={}), dict(summonerInfo=[]),
                       dict(summonerInfo={"privacy": "PRIVATE"}), dict(privacy="PRIVATE"),
                       dict(summonerInfo={"privacy": "PUBLIC", "nameVisibilityType": "HIDDEN"}),
                       dict(summonerInfo={"privacy": "PUBLIC", "puuid": "conflict"}),
                       dict(summonerInfo={"privacy": "PUBLIC", "gameName": "Другой"}),
                       dict(obfuscatedPuuid="ally-id"), dict(puuid="0000-0000"), dict(puuid=" "),
                       dict(puuid=[]), dict(gameName=None), dict(tagLine=" ")):
            with self.subTest(change=change):
                member = dict(self.ally, **change)
                draft = dict(localPlayerCellId=0, gameId=42, myTeam=[member])
                roster = draft_roster(draft, CATALOG)
                executor = Mock()
                DraftProfiles().apply(roster, draft, Mock(port=1, token="demo"), executor, 5, {})
                executor.submit.assert_not_called()
                self.assertNotIn("profile", roster["allies"][0])

    def test_visibility_revoked_during_history_discards_work_without_rank_query(self):
        started, finish = Event(), Event()
        def history(*args, **kwargs):
            started.set()
            self.assertTrue(finish.wait(3))
            return []
        client = Mock(port=1, token="demo")
        client.__copy__ = Mock(return_value=client)
        client.history.side_effect = history
        member = dict(self.ally)
        draft = dict(localPlayerCellId=0, gameId=42, myTeam=[member])
        roster = draft_roster(draft, CATALOG)
        profiles = DraftProfiles()
        with ThreadPoolExecutor(max_workers=1) as executor:
            profiles.apply(roster, draft, client, executor, 1, {})
            pending = profiles.pending[2]
            try:
                self.assertTrue(started.wait(2))
                self.assertIn("profile", roster["allies"][0])
                member.pop("summonerInfo")
                profiles.apply(roster, draft, client, executor, 2, {})
            finally:
                finish.set()
            self.assertIsNone(pending.result(timeout=2))
        self.assertIsNone(profiles.pending)
        self.assertFalse(profiles.cache)
        self.assertNotIn("profile", roster["allies"][0])
        client.rank.assert_not_called()

    def test_interrupted_draft_hides_ally_preserving_local_profile_and_build(self):
        with (patch("desktop.worker.read_catalog", return_value=CATALOG),
              patch.object(Companion, "update_catalog", return_value=CATALOG)):
            worker = Companion(Mock(port=1))
            self.addCleanup(worker.close)
            worker.catalog_job.result(timeout=2)
        worker.status = dict(phase="draft", build={"champion": "Ари"}, draft={"allies": [
            dict(local=True, profile={"name": "Я"}), dict(local=False, profile={"name": "Друг"})]})
        worker.draft_seen = 1
        worker.draft_profiles.cache[("ally-id", "Друг#EUW")] = (30, None)
        paused = worker.paused_draft(2)
        self.assertTrue(paused["draftInterrupted"])
        self.assertEqual(paused["build"]["champion"], "Ари")
        self.assertEqual(paused["draft"]["allies"][0]["profile"]["name"], "Я")
        self.assertNotIn("profile", paused["draft"]["allies"][1])
        self.assertFalse(worker.draft_profiles.cache)
