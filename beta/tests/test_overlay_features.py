"""Проверки оверлеев v3 и восстановления после неполных ответов клиента."""
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import test_connection_ux as ux
import test_voice as voice
from desktop.live_overlays import live_cards, LiveFeed
from desktop.overlay_data import tier_stats
from desktop.quick_buy import QuickBuyReader, load_templates
import lcu
import overlays


def ready(value):
    job = Future()
    job.set_result(value)
    return job


class MatchDataTests(unittest.TestCase):
    def test_one_unknown_inventory_keeps_other_players_visible_and_recovers(self):
        raw = voice.snapshot(items=(3000,))
        players = raw["allPlayers"]
        for missing in (None, [None], [{"itemID": 999999}], [{}]):
            players[2]["items"] = missing
            cards = live_cards(raw, voice.CATALOG)
            values = cards["standings"]["visual"]
            self.assertEqual(values["unknown"], ["LeeSin"])
            self.assertEqual([row[2] for row in values["rows"]], [3000, 0, None])
            self.assertNotIn("tab", cards)
            self.assertIn("lane", cards)
            self.assertIs(players[2]["items"], missing)
        players[2]["items"] = [{"itemID": 1001}]
        cards = live_cards(raw, voice.CATALOG)
        self.assertEqual([row[2] for row in cards["standings"]["visual"]["rows"]], [3000, 300, 0])
        self.assertEqual(cards["tab"]["visual"]["gold"], [3000, 300])

    def test_one_alert_per_spawn_and_clock_in_practice(self):
        for mode in ("CLASSIC", "PRACTICETOOL"):
            def alert(time, events=(), **options):
                raw = voice.snapshot(t=time)
                raw["gameData"]["gameMode"] = mode
                raw["events"]["Events"] = list(events)
                return live_cards(raw, voice.CATALOG, options=options)["objectives"]["visual"]["alert"]
            self.assertIsNone(alert(239.99))
            self.assertEqual(alert(240)["seconds"], 60)
            self.assertEqual(alert(249.7)["seconds"], 51)
            self.assertIsNone(alert(250))
            self.assertIsNone(alert(290))
            self.assertIsNone(alert(240, advance=0))
            self.assertEqual(alert(271, advance=30, duration=5)["seconds"], 29)
            self.assertIsNone(alert(275, advance=30, duration=5))
            self.assertEqual(alert(420)["kind"], "grubs")
            self.assertEqual(alert(550, [{"EventTime": 310, "EventName": "DragonKill"}])["spawn"], 610)
            self.assertIsNone(alert(1450, [{"EventTime": stamp, "EventName": "DragonKill"}
                                          for stamp in (300, 600, 900, 1210)]))

    def test_tab_lane_and_incomplete_information(self):
        raw = voice.snapshot(items=(3000,), level=8, enemy_level=10)
        raw["allPlayers"][0]["scores"]["creepScore"] = 63
        visual = live_cards(raw, voice.CATALOG)["tab"]["visual"]
        detected = {"teams": ["CHAOS", "ORDER"], "columns": [["LeeSin", "Darius"], ["Sett", None]]}
        data = overlays.tab_values(visual, detected)
        self.assertEqual(data["gold"], [0, 3000])
        self.assertEqual(data["lane"]["delta"], {"level": -2, "cs": 53, "items": 3000})
        detected["columns"][0][1] = None
        self.assertIsNone(overlays.tab_values(visual, detected)["lane"])
        raw["allPlayers"][1]["scores"].pop("creepScore")
        self.assertIsNone(live_cards(raw, voice.CATALOG)["tab"]["visual"]["lane"]["delta"]["cs"])
        raw["allPlayers"][2]["position"] = "TOP"
        self.assertIsNone(live_cards(raw, voice.CATALOG)["tab"]["visual"]["lane"])
        raw["allPlayers"][1]["items"] = [{"itemID": 123456}]
        self.assertNotIn("tab", live_cards(raw, voice.CATALOG))
        raw["allPlayers"] = raw["allPlayers"][:1]
        self.assertNotIn("tab", live_cards(raw, voice.CATALOG))

    def test_draft_price_accounts_for_components_and_fractional_gold(self):
        catalog = dict(voice.CATALOG, patch="16.24.1")
        catalog["items"] = dict(catalog["items"], **{"3001": {"g": 900, "from": ["1001"]}})
        raw = voice.snapshot(gold=599.99, items=(3000, 1001))
        build = dict(championKey="Sett", role="топ", patch="16.24",
                     compatibility={"parts": {"items": {"ok": True}}}, items=[{"id": 3000}, {"id": 3001}])
        def cards(**changes):
            return live_cards(raw, catalog, build=dict(build, **changes), options={"purchaseSource": "draft"})
        purchase = cards()["purchase"]["visual"]
        self.assertEqual((purchase["item"], purchase["remaining"], purchase["price"]), (3001, 600, 1))
        self.assertLess(purchase["progress"], 1)
        raw["activePlayer"]["currentGold"] = 600
        self.assertEqual(cards()["purchase"]["visual"]["price"], 0)
        for changes in (dict(championKey="Lux"), dict(patch="16.23"), dict(compatibility={}),
                        dict(role="лес"), dict(itemHeading="Предметы на конец матча")):
            self.assertNotIn("purchase", cards(**changes))
        raw["allPlayers"][0]["items"].append({"itemID": 3001})
        self.assertNotIn("purchase", cards())
        self.assertNotIn("purchase", live_cards(raw, catalog, build=build))

    def test_goals_and_rank_averages_do_not_fabricate_minute_rates(self):
        stats = dict(kills=5, assists=10, deaths=5, gold=14100, minions=210, jungleCS=7)
        source = {"response": {"valid": True}, "header": dict(n=123, patch="16.24", queue=420, lane="top", cid=875),
                  "sidebar": {"stats": {"stats": [[k, 0, v] for k, v in stats.items()]}}}
        def result(role):
            return tier_stats(source, "16.24", "875", role, "DIAMOND")
        self.assertIsNone(result("BOTTOM"))
        rank = result("TOP")
        self.assertEqual((rank["cs"], rank["kda"], rank["games"]), (217, 3, 123))
        raw = voice.snapshot(t=120, gold=5000)
        m = live_cards(raw, voice.CATALOG, options={"csTarget": 6.5},
                       comparison=lambda *_: rank)["metrics"]["visual"]
        self.assertEqual((m["csDelta"], m["kdaDelta"]), (-1.5, -3))
        self.assertIsNone(m["goldMinute"])
        source["header"]["patch"] = "16.23"
        self.assertIsNone(result("TOP"))


class RecoveryTests(unittest.TestCase):
    def test_unknown_credentials_trigger_rediscovery_without_retrying_write(self):
        client = lcu.LCU()
        client.port, client.token = "1", "old"
        def rediscover():
            client.port, client.token = "2", "new"
            return True
        with patch("lcu._req", side_effect=[HTTPError(None, 401, "expired", {}, None), {}]) as request, \
                patch.object(client, "find", side_effect=rediscover) as find:
            with self.assertRaises(HTTPError):
                client.call("/test", "PUT", {})
            self.assertEqual(request.call_count, 1)
            self.assertIsNone(client.port)
            self.assertEqual(client.call("/test"), {})
            find.assert_called_once()
            self.assertEqual(request.call_args.args[3], "new")

    def test_damaged_item_metadata_is_not_reused(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "16.24.1"
            root.mkdir()
            for content in (b"{", b"[]", b'{"version":"16.24.1","data":{}}'):
                path = root / "items.json"
                path.write_bytes(content)
                with self.assertRaises(ValueError):
                    load_templates("16.24.1", [], tmp)
                self.assertFalse(path.exists())

    def test_expired_shop_observation_must_be_confirmed_again(self):
        reader = QuickBuyReader()
        self.addCleanup(reader.close)
        reader.executor = Mock()
        reader.templates, reader.version = {}, "16.24.1"
        ctx = (0, 0, 1920, 1080), (0, 1), reader.version
        for now, expected in ((100, "searching"), (105, "searching"), (106, "ready")):
            reader.job = ctx, "capture", ready({"item": 3000})
            with patch("desktop.quick_buy.monotonic", return_value=now):
                state = reader.poll(ctx[0], ctx[1], {"patch": reader.version})
            self.assertEqual(state["state"], expected)

    def test_stalled_tab_detection_hides_and_reconfirms_frame(self):
        from overlay_tab import TabFrameFinder
        finder = TabFrameFinder()
        self.addCleanup(finder.close)
        rect, frame = (0, 0, 1920, 1080), (100, 120, 1600, 900, 80)
        with patch("overlay_tab.monotonic", return_value=10):
            finder.update(rect)
            finder.accept_observation(frame, 10)
            finder.accept_observation(frame, 10.2)
            self.assertIsNotNone(finder.frame)
        finder.started_at = 10
        finder.job = finder.revision, Future()
        with patch("overlay_tab.monotonic", return_value=12):
            self.assertIsNone(finder.update(rect))
        finder.accept_observation(frame, 12.1)
        self.assertIsNone(finder.frame)
        finder.accept_observation(frame, 12.2)
        self.assertEqual(finder.frame, frame)

    def test_late_snapshot_cannot_revive_a_card(self):
        ux.ConnectionUXTests.setUpClass()
        companion = SimpleNamespace(catalog=voice.CATALOG, voice_context=dict(active=True, observedAt=11,
                                                                            generation=1, gameId=42))
        feed = LiveFeed(companion)
        self.addCleanup(feed.close)
        feed.timer.stop()
        feed.executor = Mock()
        feed.executor.submit.return_value = Future()
        feed.session = (1, 42)
        feed.requested_at = 5
        feed.job = feed.session, ready(voice.snapshot())
        with patch("desktop.live_overlays.monotonic", return_value=11):
            feed.poll()
            self.assertFalse(feed.contents)
            feed.job[1].set_result(voice.snapshot())
            feed.poll()
            self.assertIn("metrics", feed.contents)
            companion.voice_context["active"] = False
            feed.poll()
            self.assertIsNone(feed.raw_snapshot)
            self.assertIsNone(feed.job)

    def test_brief_gap_only_retains_marked_standings_for_the_same_game(self):
        ux.ConnectionUXTests.setUpClass()
        ctx = dict(active=True, generation=1, gameId=42)
        feed = LiveFeed(SimpleNamespace(catalog=voice.CATALOG, voice_context=ctx))
        self.addCleanup(feed.close)
        feed.timer.stop()
        feed.executor = Mock()
        feed.executor.submit.side_effect = lambda *args: Future()
        def tick(now, value):
            ctx["observedAt"] = now
            with patch("desktop.live_overlays.monotonic", return_value=now):
                if feed.job:
                    feed.job[1].set_result(value)
                feed.poll()
        tick(10, None)
        tick(11, voice.snapshot())
        tick(12, None)
        self.assertEqual(list(feed.contents), ["standings"])
        self.assertTrue(feed.contents["standings"]["visual"]["stale"])
        self.assertIsNone(feed.raw_snapshot)
        tick(13, voice.snapshot(t=303))
        self.assertFalse(feed.contents["standings"]["visual"]["stale"])
        for t in (14, 15, 16):
            tick(t, None)
        self.assertFalse(feed.contents)
        tick(17, voice.snapshot(t=307))
        ctx["gameId"] = 43
        tick(18, None)
        self.assertFalse(feed.contents)


class PreferencesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ux.ConnectionUXTests.setUpClass()
        cls.app = ux.ConnectionUXTests.app

    setUp = ux.ConnectionUXTests.setUp
    call = ux.ConnectionUXTests.call

    def test_classic_switches_on_tab_and_paints_missing_prices_without_dropping_rows(self):
        self.call("click", control="menu_overlays")
        self.call("select", control="overlay_tempo_view", value="classic")
        controls = self.window.overlays
        controls.preferences_model.compact.setChecked(True)
        controls.preferences_model.alert_only.setChecked(True)
        raw = voice.snapshot(t=280)
        raw["allPlayers"][1]["items"] = [{"itemID": 999999}]
        cards = live_cards(raw, voice.CATALOG)
        area = {"x": 0, "y": 0, "width": 1920, "height": 1080}
        with patch.object(overlays, "foreground_game", return_value=area), patch.object(overlays.native, "IS_WIN", False):
            for down in (False, True, False):
                with patch.object(overlays.native, "scoreboard_key", return_value=down):
                    controls.update_match(True, cards)
                    self.app.processEvents()
                    self.assertEqual(controls.cards["metrics"].card.compact, not down)
                    self.assertEqual(controls.cards["objectives"].isVisible(), down)
                    self.assertTrue(controls.cards["standings"].isVisible())
                    self.assertFalse(controls.cards["standings"].card.grab().isNull())
            controls.update_match(False, {})
            self.assertFalse(controls.cards["standings"].isVisible())

    def test_roles_and_card_style_roundtrip(self):
        self.call("click", control="menu_overlays")
        self.call("select", control="overlay_profile", value="TOP")
        self.call("set", control="overlay_profile_auto", value=True)
        self.call("select", control="overlay_card", value="metrics")
        self.call("set", control="overlay_card_inherit", value=False)
        self.call("set", control="overlay_card_scale", value=115)
        self.call("set", control="overlay_card_opacity", value=73)
        self.call("set", control="overlay_standings", value=False)
        self.call("overlay_position", overlay="metrics", x=.32, y=.77)
        self.call("select", control="overlay_profile", value="common")
        controls = self.window.overlays
        def settings():
            return self.call("read", model="overlays")["data"]["settings"]
        self.assertTrue(settings()["cards"]["metrics"]["inherit"])
        controls.update_match(True, live_cards(voice.snapshot(), voice.CATALOG))
        self.assertEqual(settings()["profile"], "TOP")
        self.assertEqual(settings()["cards"]["metrics"], dict(enabled=True, opacity=73, scale=115, inherit=False))
        self.assertEqual(controls.cards["metrics"].position, (.32, .77))
        self.assertFalse(controls.in_game["standings"].isChecked())
        self.assertFalse(self.window.automation.dispatch(dict(method="select", control="overlay_profile", value="BOTTOM"))["ok"])
        controls.update_match(True, {})
        self.assertEqual(settings()["profile"], "TOP")
        controls.update_match(False, {})
        self.assertEqual(settings()["profile"], "common")
        self.assertIsNone(controls.cards["metrics"].position)
        self.assertTrue(controls.in_game["standings"].isChecked())

    def test_controls_validate_options(self):
        self.call("click", control="menu_overlays")
        for control, value in (("tier", "EMERALD"), ("purchase_source", "draft"), ("alert_duration", 15),
                               ("alert_advance", 45)):
            self.call("select", control="overlay_" + control, value=value)
        for key in ("compact", "alert_only"):
            self.call("set", control="overlay_" + key, value=True)
        model = self.call("read", model="overlays")["data"]["settings"]
        self.assertEqual((model["purchaseSource"], model["tier"], model["duration"], model["advance"]),
                         ("draft", "EMERALD", 15, 45))
        self.assertTrue(model["alertsOnly"] and model["compact"])
        self.call("select", control="overlay_alert_advance", value=0)
        for method, key, value in (("select", "alert_duration", 5), ("select", "tier", "fake"),
                                   ("set", "card_scale", 117), ("set", "card_opacity", 0)):
            self.assertFalse(self.window.automation.dispatch(
                dict(method=method, control="overlay_" + key, value=value))["ok"])
