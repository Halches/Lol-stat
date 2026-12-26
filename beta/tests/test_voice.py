"""Voice integration checks: fixtures never pretend to be a live match."""
from concurrent.futures import Future
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

# worker sets up shared classic modules for the desktop package.
from desktop import worker
from desktop.voice_audio import ClipPlayer, VoicePack
from desktop.voice_catalog import MATCH_PHRASES, PHRASES, TOPICS, VOICES, setting_key
from desktop.voice_rules import VoiceRules, game_snapshot


CATALOG = {"names": {"Sett": "Сетт", "Darius": "Дариус", "LeeSin": "Ли Син"}, "ids": {},
           "items": {"3340": {"n": "Тотем", "g": 0, "tags": ["Trinket"]},
                     "1001": {"n": "Ботинки", "g": 300, "done": False},
                     "3000": {"n": "Предмет", "g": 3000, "done": True}}}


def snapshot(t=301, gold=500, level=1, enemy_level=1, role="TOP", dead=False, items=()):
    def player(identity, champ, team, lane, lvl, its):
        return {"riotId": identity, "rawChampionName": "game_character_displayname_" + champ,
                "championName": champ, "team": team, "position": lane, "level": lvl, "isDead": False,
                "items": [{"itemID": i, "count": 1} for i in its],
                "scores": {"creepScore": 10, "kills": 0, "deaths": 0, "assists": 0},
                "summonerSpells": {"summonerSpellOne": {"rawDisplayName": "SummonerSmite" if lane == "JUNGLE" else "SummonerFlash"}}}
    me = player("Player#EUW", "Sett", "ORDER", role, level, items)
    me["isDead"] = dead
    return {"activePlayer": {"riotId": "Player#EUW", "currentGold": gold,
                             "abilities": {key: {"abilityLevel": level if key == "Q" else 0} for key in "QWER"}},
            "gameData": {"gameTime": t, "gameMode": "CLASSIC", "mapNumber": 11},
            "allPlayers": [me, player("Enemy#EUW", "Darius", "CHAOS", "TOP", enemy_level, ()),
                           player("Jungler#EUW", "LeeSin", "CHAOS", "JUNGLE", 1, ())],
            "events": {"Events": []}}


def selected(*topics):
    return lambda topic, role: topic.key in topics


class RulesTests(unittest.TestCase):
    def setUp(self):
        self.rules = VoiceRules(CATALOG)

    def test_gold_threshold_cooldown_and_purchase_invalidates_queued_reminder(self):
        on = selected("hoard")
        self.assertEqual(self.rules.tick(snapshot(gold=1999), "TOP", on), [])
        self.assertEqual(self.rules.tick(snapshot(302, gold=2000), "TOP", on), ["hoard"])
        self.assertEqual(self.rules.tick(snapshot(350, gold=2400), "TOP", on), [])
        self.rules.tick(snapshot(351, gold=700), "TOP", on)
        self.assertNotIn("hoard", self.rules.valid_phrases)
        self.assertEqual(self.rules.tick(snapshot(423, gold=2400), "TOP", on), ["hoard"])

    def test_disabled_topics_and_dead_player_are_silent(self):
        self.assertEqual(self.rules.tick(snapshot(gold=2500), "TOP", selected()), [])
        self.assertEqual(self.rules.tick(snapshot(302, gold=2500, dead=True), "TOP", selected("hoard")), [])
        self.assertEqual(self.rules.valid_phrases, set())

    def test_unknown_identity_or_incomplete_data_does_not_become_a_game(self):
        for raw in (None, {}, {"gameData": {"gameTime": 301}}, snapshot()):
            raw = deepcopy(raw)
            if raw and "activePlayer" in raw:
                raw["activePlayer"]["riotId"] = "Spectator#EUW"
            self.assertEqual(self.rules.tick(raw, "TOP", selected("hoard")), [])
            self.assertFalse(self.rules.accepted)

    def test_wrong_map_and_game_end_do_not_produce_hints(self):
        raw = snapshot(gold=2500)
        raw["gameData"]["mapNumber"] = 12
        self.assertEqual(self.rules.tick(raw, "TOP", selected("hoard")), [])
        raw = snapshot(gold=2500)
        raw["events"]["Events"] = [{"EventName": "GameEnd", "EventTime": 301}]
        self.assertEqual(self.rules.tick(raw, "TOP", selected("hoard")), [])

    def test_roles_are_explicit_not_guessed_from_champion(self):
        raw = snapshot(role="")
        for p in raw["allPlayers"]:
            p["position"] = ""
        game = game_snapshot(raw, self.rules.data)
        self.assertEqual(game.role, "")
        self.assertIsNone(game.opp)
        self.assertEqual(self.rules.tick(raw, "", selected("ganks", "levels")), [])

    def test_level_advantage_never_emits_a_signal_including_six_with_item_topic_on(self):
        for first in ("ours", "theirs"):
            with self.subTest(first=first):
                rules = VoiceRules(CATALOG)
                for t, level in enumerate((1, 2, 3, 6, 11, 16), 90):
                    raw = snapshot(t, level=level if first == "ours" else 1,
                                   enemy_level=level if first == "theirs" else 1)
                    self.assertEqual(rules.tick(raw, "TOP", lambda *_: True), [])
                self.assertFalse(rules.engine.fired)

    def test_events_after_purchases_or_kills_do_not_infer_a_tactical_action(self):
        for role in ("TOP", "JUNGLE", "UTILITY"):
            with self.subTest(role=role):
                rules = VoiceRules(CATALOG)
                on = lambda *_: True
                for t in (4, 25, 32, 130, 150, 180, 205):
                    self.assertEqual(rules.tick(snapshot(t, role=role), role, on), [])
                self.assertEqual(rules.tick(snapshot(240, role=role), role, on), ["dragon_60"])
                expected = [] if role == "UTILITY" else ["cs"]
                self.assertEqual(rules.tick(snapshot(301, role=role, gold=1500), role, on), expected)
                raw = snapshot(302, role=role, items=(3340, 3867), gold=400)
                raw["events"]["Events"] = [
                    dict(EventName="ChampionKill", EventTime=302, KillerName="Jungler#EUW", VictimName="Player#EUW"),
                    *[dict(EventName="ChampionKill", EventTime=302, KillerName="Player#EUW", VictimName="Enemy#EUW")
                      for _ in range(3)],
                ]
                self.assertEqual(rules.tick(raw, role, on), [])
                self.assertEqual(rules.tick(snapshot(1170, role=role), role, on), ["baron_30"])
                self.assertEqual([hint.phrase for _, hint in rules.engine.fired], ["dragon_60", "baron_30"])

    def test_spent_skill_points_are_silent_and_no_backlog_on_late_connection(self):
        on = selected("skills")
        self.assertEqual(self.rules.tick(snapshot(level=10), "TOP", on), [])
        raw = snapshot(302, level=11)
        raw["activePlayer"]["abilities"]["Q"]["abilityLevel"] = 10
        self.assertEqual(self.rules.tick(raw, "TOP", on), ["skills"])
        self.assertEqual(self.rules.tick(raw, "TOP", on), [])

    def test_free_point_requires_confirmed_levels_and_an_enabled_topic(self):
        for incomplete in (None, [], {"Q": {"abilityLevel": 0}}, {"W": "некорректно"}):
            raw = snapshot(301, level=2)
            raw["activePlayer"]["abilities"] = incomplete
            self.assertEqual(self.rules.tick(raw, "TOP", selected("skills")), [])
            self.assertNotIn("skills", self.rules.valid_phrases)
        raw = snapshot(302, level=3)
        raw["activePlayer"]["abilities"]["Q"]["abilityLevel"] = 2
        self.assertEqual(self.rules.tick(raw, "TOP", selected("skills")), ["skills"])
        self.assertEqual(self.rules.valid_phrases, {"skills"})
        self.assertEqual(self.rules.tick(raw, "TOP", selected()), [])
        self.assertFalse(self.rules.valid_phrases)

    def test_own_and_enemy_item_and_two_early_deaths_remain_neutral(self):
        on = selected("early_deaths", "enemy_item", "powerspike")
        raw = snapshot(302, items=(3000,))
        raw["allPlayers"][1]["items"] = [{"itemID": 3000}]
        raw["events"]["Events"] = [dict(EventName="ChampionKill", EventTime=t, VictimName="Player#EUW")
                                   for t in (60, 220)]
        self.rules.tick(snapshot(301), "TOP", on)
        self.assertCountEqual(self.rules.tick(raw, "TOP", on), ["early_deaths", "enemy_item", "item"])
        self.assertEqual(self.rules.tick(raw, "TOP", on), [])
        changed = VoiceRules(CATALOG)
        changed.tick(snapshot(301), "TOP", on)
        raw["allPlayers"][1]["riotId"] = "Other#EUW"
        self.assertNotIn("enemy_item", changed.tick(raw, "TOP", on))

    def test_objective_leads_and_no_late_misleading_recording(self):
        on = selected("objectives")
        self.assertEqual(self.rules.tick(snapshot(240), "TOP", on), ["dragon_60"])
        self.assertEqual(self.rules.tick(snapshot(270), "TOP", on), ["dragon_30"])
        late = VoiceRules(CATALOG)
        self.assertEqual(late.tick(snapshot(246), "TOP", on), [])
        normal_polling = VoiceRules(CATALOG)
        self.assertEqual(normal_polling.tick(snapshot(240.9), "TOP", on), ["dragon_60"])

    def test_all_objective_recordings_match_their_event_and_clock(self):
        on = selected("objectives")
        for key, spawn_time in (("dragon", 300), ("grubs", 480), ("herald", 900), ("baron", 1200), ("elder", 1990)):
            with self.subTest(objective=key):
                rules = VoiceRules(CATALOG)
                for lead in (60, 30):
                    raw = snapshot(spawn_time - lead)
                    if key == "elder":
                        raw["events"]["Events"] = [
                            dict(EventName="DragonKill", EventTime=1630, DragonType="Elder")]
                    self.assertEqual(rules.tick(raw, "TOP", on), [f"{key}_{lead}"])
                    self.assertEqual(rules.tick(raw, "TOP", on), [])

    def test_inhibitor_reminder_accepts_normal_polling_delay(self):
        raw = snapshot(840.7)
        raw["events"]["Events"] = [{"EventName": "InhibKilled", "EventTime": 600, "EventID": 1}]
        self.assertEqual(self.rules.tick(raw, "TOP", selected("inhib")), ["inhib"])

    def test_new_match_clock_clears_one_shot_and_cooldown(self):
        on = selected("hoard", "cannon")
        self.assertEqual(self.rules.tick(snapshot(gold=2500), "TOP", on), ["hoard"])
        self.assertEqual(self.rules.tick(snapshot(87), "TOP", on), ["cannon"])
        self.assertTrue(self.rules.reset_detected)

    def test_raw_and_compact_item_catalogs_both_detect_completed_item(self):
        for catalog in (CATALOG, {**CATALOG, "items": {"3000": {"name": "Предмет", "gold": {"total": 3000}, "from": ["1001"]}}}):
            rules = VoiceRules(catalog)
            on = selected("powerspike")
            rules.tick(snapshot(301), "TOP", on)
            self.assertEqual(rules.tick(snapshot(302, items=(3000,)), "TOP", on), ["item"])

    def test_cs_goal_is_explicit_and_silent_for_support(self):
        on = selected("cs_norm")
        self.assertEqual(self.rules.tick(snapshot(300), "TOP", on, 7), ["cs"])
        other = VoiceRules(CATALOG)
        self.assertEqual(other.tick(snapshot(300, role="UTILITY"), "UTILITY", on, 7), [])


class PlaybackTests(unittest.TestCase):
    def test_spending_point_finishes_current_phrase_but_drops_obsolete_queue(self):
        started = Event()
        class Backend:
            def play(self, path, volume, stop):
                started.set()
                stop.wait(2)
        player = ClipPlayer(Backend)
        self.addCleanup(player.close)
        player.submit("skills.mp3", "skills", 70)
        self.assertTrue(started.wait(1))
        player.submit("hoard.mp3", "hoard", 70)
        player.retain(set())
        self.assertFalse(player.pending)
        self.assertFalse(player.cancelled.is_set())
        player.stop()
        self.assertTrue(player.cancelled.is_set())

    def test_stop_cancels_active_and_discards_pending(self):
        started, cancelled = Event(), Event()
        played = []
        class Backend:
            def play(self, path, volume, stop):
                played.append(path.name)
                started.set()
                if stop.wait(2):
                    cancelled.set()
        player = ClipPlayer(Backend)
        try:
            player.submit("one.wav", "one", 70)
            self.assertTrue(started.wait(1))
            player.submit("two.wav", "two", 70)
            player.stop()
            self.assertTrue(cancelled.wait(1))
        finally:
            player.close()
        self.assertEqual(played, ["one.wav"])
        self.assertFalse(player.thread.is_alive())

    def test_queue_is_bounded_prioritized_and_deduplicated(self):
        started = Event()
        class Backend:
            def play(self, path, volume, stop):
                started.set()
                stop.wait(2)
        player = ClipPlayer(Backend)
        try:
            player.submit("active.wav", "active", 70)
            self.assertTrue(started.wait(1))
            for i in range(12):
                player.submit(f"{i}.wav", str(i), 70, priority=i)
            player.submit("same.wav", "11", 70, priority=100)
            with player.condition:
                self.assertEqual([p.phrase for p in player.pending], ["11", "10"])
            player.retain({"10"})
            with player.condition:
                self.assertLessEqual(len(player.pending), 1)
        finally:
            player.close()

    def test_expired_message_is_not_played(self):
        delivered = Event()
        backend = Mock()
        backend.play.side_effect = lambda *args: delivered.set()
        player = ClipPlayer(lambda: backend)
        try:
            player.submit("old.wav", "old", 70, ttl=-1)
            player.submit("new.wav", "new", 70)
            self.assertTrue(delivered.wait(1))
            self.assertEqual(backend.play.call_args.args[0], Path("new.wav"))
            self.assertEqual(backend.play.call_count, 1)
        finally:
            player.close()

    def test_missing_or_broken_pack_is_not_advertised_as_ready(self):
        with TemporaryDirectory() as folder:
            self.assertEqual(VoicePack(folder).voices, {})
            Path(folder, "manifest.json").write_text("bad json")
            self.assertEqual(VoicePack(folder).voices, {})

    def test_pack_has_only_current_recordings_for_all_five_voices(self):
        pack = VoicePack()
        self.assertEqual(set(pack.voices), set(VOICES))
        self.assertEqual(len(pack.voices), 5)
        self.assertEqual(MATCH_PHRASES, PHRASES.keys() - {"sample"})
        for voice in VOICES:
            self.assertEqual(set(pack.manifest["voices"][voice]), set(PHRASES))
            for phrase in PHRASES:
                self.assertIsNotNone(pack.clip(voice, phrase), (voice, phrase))
            self.assertIsNone(pack.clip(voice, "gank"))

    def test_stale_text_and_swapped_recording_of_same_size_are_rejected(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "svetlana" / "hoard.mp3"
            path.parent.mkdir()
            path.write_bytes(b"A" * 1800)
            entry = dict(textHash=sha256("Старая запись".encode()).hexdigest(), bytes=1800,
                         sha256=sha256(path.read_bytes()).hexdigest())
            manifest = dict(voices=dict(svetlana=dict(hoard=entry, gank=entry)))
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            pack = VoicePack(root)
            self.assertIsNone(pack.clip("svetlana", "hoard"))
            self.assertIsNone(pack.clip("svetlana", "gank"))
            pack.manifest["voices"]["svetlana"]["hoard"]["textHash"] = sha256(PHRASES["hoard"].encode()).hexdigest()
            self.assertEqual(pack.clip("svetlana", "hoard"), path)
            path.write_bytes(b"B" * 1800)
            self.assertIsNone(pack.clip("svetlana", "hoard"))

    def test_every_topic_has_an_actual_finite_phrase(self):
        for topic in TOPICS:
            self.assertTrue(topic.phrases)
            self.assertTrue(all(p in PHRASES for p in topic.phrases))


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        from PySide6.QtCore import QSettings
        from desktop.voice_assistant import Assistant
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        settings = QSettings(str(Path(self.temp.name) / "settings.ini"), QSettings.Format.IniFormat)
        self.context = SimpleNamespace(catalog=CATALOG, voice_context={})
        self.player = Mock()
        pack = SimpleNamespace(voices={"svetlana": {"name": "Голос"}}, clip=lambda *args: Path("clip.mp3"))
        self.assistant = Assistant(settings, self.context, running=False, pack=pack, player=self.player)
        self.addCleanup(self.assistant.close)
        self.assistant.executor.shutdown(wait=True)
        self.assistant.executor = Mock()
        self.assistant.executor.submit.side_effect = lambda *args: Future()
        settings.setValue("assistant/enabled", True)

    def enter(self, game=1):
        self.context.voice_context = {"gameId": game, "active": True, "generation": 0,
                                      "observedAt": time.monotonic(), "role": "TOP"}
        self.assistant.poll()

    def deliver(self, raw):
        self.assistant.job[1].set_result(raw)
        self.assistant.poll()

    def test_legacy_flags_or_preview_cannot_restore_retired_signals_in_any_channel(self):
        retired = {"jungler_early", "jungler_farm", "jungler_normal", "trinket", "ward_lane", "ward_support",
                   "ward_jungle", "crab", "gank", "jg_seen", "level_2", "level_3", "level_6",
                   "enemy_level_2", "enemy_level_3", "enemy_level_6", "control", "lens", "tp",
                   "baron_jungle", "fight_won"}
        self.assertFalse(retired & PHRASES.keys())
        settings = self.assistant.settings
        for key in retired | {"hoard"}:
            settings.setValue(f"assistant/phrases/{key}", True)
            for channel in ("voice", "sound", "text"):
                settings.setValue(f"assistant/phrase_output/{key}/{channel}", True)
        for topic in ("ganks", "levels", "jungler", "early_ward", "jg_seen"):
            settings.setValue(setting_key(topic, "TOP"), True)
        self.enter()
        with patch("desktop.voice_assistant.QApplication.beep") as beep:
            for phrase in retired:
                self.assistant.deliver_phrase(phrase)
                self.assistant.preview(phrase)
            for t, level in ((25, 1), (130, 2), (150, 3), (180, 6)):
                self.deliver(snapshot(t, level=level))
                self.assistant.after = 0
                self.assistant.poll()
            beep.assert_not_called()
            self.player.submit.assert_not_called()
            self.assertFalse(self.assistant.text_message)
            self.assertEqual(self.assistant.last_phrase, "Подсказок ещё не было")
            self.deliver(snapshot(302, gold=2100))
            beep.assert_called_once()
            self.player.submit.assert_called_once()
            self.assertEqual(self.player.submit.call_args.args[1], "hoard")
            self.assertEqual(self.assistant.text_message, "Две тысячи золота или больше.")
            self.assertEqual(self.assistant.last_phrase, self.assistant.text_message)

    def test_each_current_phrase_reaches_its_own_text_tone_and_recording(self):
        self.assistant.pack = VoicePack()
        for phrase in MATCH_PHRASES:
            with self.subTest(phrase=phrase), patch("desktop.voice_assistant.QApplication.beep") as beep:
                for channel in ("voice", "sound", "text"):
                    self.assistant.settings.setValue(f"assistant/phrase_output/{phrase}/{channel}", True)
                self.player.reset_mock()
                self.assistant.deliver_phrase(phrase)
                beep.assert_called_once()
                self.player.submit.assert_called_once()
                path, key, volume = self.player.submit.call_args.args
                self.assertEqual((path.stem, key, volume), (phrase, phrase, 70))
                self.assertEqual(self.assistant.text_message, PHRASES[phrase])

    def test_late_live_response_cannot_speak_in_a_different_match(self):
        self.enter(1)
        old = self.assistant.job[1]
        self.enter(2)
        old.set_result(snapshot(gold=2500))
        self.assistant.poll()
        self.player.submit.assert_not_called()

    def test_disconnect_stops_speech_without_rearming_match_hints(self):
        self.enter()
        self.deliver(snapshot(gold=2500))
        self.assertTrue(self.player.submit.called)
        rules = self.assistant.rules
        self.context.voice_context["active"] = False
        self.assistant.poll()
        self.assertIs(self.assistant.rules, rules)
        self.assertIsNone(self.assistant.rules.engine.prev)
        self.assertIn("hoard", rules.last_phrase)

    def test_disabling_and_changing_voice_cancel_in_flight_read(self):
        self.enter()
        job = self.assistant.job[1]
        self.assistant.configure("assistant/enabled", False)
        job.set_result(snapshot(gold=2500))
        self.assistant.poll()
        self.player.submit.assert_not_called()
        self.player.stop.assert_called()

    def test_settings_for_each_lane_and_common_are_independent(self):
        topic = next(t for t in TOPICS if t.key == "enemy_item")
        self.assistant.configure(setting_key("enemy_item", "TOP"), False)
        self.assertFalse(self.assistant.enabled(topic, "TOP"))
        self.assertTrue(self.assistant.enabled(topic, "MIDDLE"))
        self.assertFalse(self.assistant.enabled(topic, "JUNGLE"))
        common = next(t for t in TOPICS if t.key == "hoard")
        self.assistant.configure(setting_key("hoard"), False)
        self.assertFalse(self.assistant.enabled(common, "TOP"))
        self.assertFalse(self.assistant.enabled(common, "UTILITY"))

    def test_removed_voice_in_saved_settings_falls_back_to_svetlana(self):
        for removed in ("eugene", "dmitry"):
            with self.subTest(voice=removed):
                self.assistant.settings.setValue("assistant/voice", removed)
                self.assertEqual(self.assistant.voice, "svetlana")
                self.player.reset_mock()
                self.assistant.preview()
                self.player.submit.assert_called_once()

    def test_invalid_or_finished_live_data_stops_current_speech(self):
        self.enter()
        self.deliver(snapshot(gold=2500))
        self.assistant.after = 0
        self.assistant.poll()
        self.player.reset_mock()
        self.deliver({"gameData": {}})
        self.player.stop.assert_called()
        self.player.submit.assert_not_called()

    def test_one_lost_live_response_does_not_cut_speech_but_outage_stops_it(self):
        self.enter()
        self.deliver(snapshot(gold=2500))
        self.player.reset_mock()
        for missed in range(2):
            self.assistant.after = 0
            self.assistant.poll()
            self.deliver(None)
            self.player.submit.assert_not_called()
            if not missed:
                self.player.retain.assert_called_once_with(set())
                self.player.stop.assert_not_called()
        self.player.stop.assert_called_once()

    def test_practice_does_not_repeat_unspent_point_every_twenty_seconds(self):
        rules = VoiceRules(CATALOG)
        raw = snapshot(t=50, level=2)
        raw["gameData"]["gameMode"] = "PRACTICETOOL"
        raw["activePlayer"]["abilities"]["Q"]["abilityLevel"] = 1
        self.assertEqual(rules.tick(raw, "TOP", selected("skills")), ["skills"])
        raw["gameData"]["gameTime"] = 71
        self.assertEqual(rules.tick(raw, "TOP", selected("skills")), [])

    def test_changing_voice_rejects_an_already_running_live_request(self):
        self.enter()
        request = self.assistant.job[1]
        self.assistant.configure("assistant/voice", "svetlana")
        request.set_result(snapshot(gold=2500))
        self.assistant.poll()
        self.player.submit.assert_not_called()

    def test_frozen_game_clock_stops_speech_even_when_endpoint_responds(self):
        clock = [100.0]
        with patch("desktop.voice_assistant.monotonic", side_effect=lambda: clock[0]):
            self.enter()
            self.context.voice_context["observedAt"] = clock[0]
            self.deliver(snapshot(gold=2500))
            for second in range(1, 5):
                clock[0] = 100.0 + second
                self.context.voice_context["observedAt"] = clock[0]
                self.assistant.after = 0
                self.assistant.poll()
                self.deliver(snapshot(gold=2500))
            self.assertFalse(self.assistant.watching)
            self.player.stop.assert_called()


class ContextTests(unittest.TestCase):
    def test_gameflow_must_confirm_id_and_disconnect_cannot_reuse_old_permission(self):
        from test_desktop import gameflow
        client = Mock(port=1234)
        client.region.return_value = "EUW"
        with patch.object(worker, "read_catalog", return_value=CATALOG), patch.object(worker.Companion, "update_catalog", return_value=CATALOG):
            companion = worker.Companion(client)
        self.addCleanup(companion.close)
        now = [100.0]
        with patch.object(worker.time, "monotonic", side_effect=lambda: now[0]):
            client.call.return_value = gameflow("InProgress", 123, 420)
            companion.snapshot()
            self.assertTrue(companion.voice_context["active"])
            self.assertEqual(companion.voice_context["gameId"], 123)
            now[0] += 2
            client.call.return_value = gameflow("GameStart", None, 420)
            companion.snapshot()
            self.assertFalse(companion.voice_context["active"])
            now[0] += 2
            client.call.return_value = None
            companion.snapshot()
            self.assertFalse(companion.voice_context["active"])


if __name__ == "__main__":
    unittest.main()
