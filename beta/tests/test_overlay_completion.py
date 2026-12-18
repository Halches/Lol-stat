"""Пункты 10–20. Локальные снимки, настоящие виджеты и диспетчер API без клиента."""

from concurrent.futures import Future
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import Mock, patch

import test_connection_ux as ux
import test_desktop as desktop
import test_voice as voice
import overlays
from overlay_samples import metric_rows
from desktop.live_overlays import live_cards, overlay_context
from desktop.match_tools import reference
from desktop.overlay_geometry import free_side, game_layout, near_map, regions
from desktop.worker import Companion


class CardsTests(unittest.TestCase):
    def test_role_rows_require_confirmed_scores(self):
        raw = voice.snapshot(role="UTILITY")
        me = raw["allPlayers"][0]

        def rows():
            return metric_rows(live_cards(raw, voice.CATALOG)["metrics"]["visual"], True)

        self.assertEqual(rows()[0][0], "KDA")
        me["scores"].update(wardScore=7.2, kills=1, assists=2)
        self.assertEqual(rows()[0][:2], ("Обзор", "7,2"))
        self.assertNotEqual(rows()[1][0], "Участие")
        for i in range(4):
            ally = dict(deepcopy(me), riotId=f"Ally{i}#EUW", position="MIDDLE")
            raw["allPlayers"].append(ally)
        self.assertEqual(rows()[1][:2], ("Участие", "60%"))
        raw["gameData"]["gameMode"] = "PRACTICETOOL"
        self.assertNotEqual(rows()[1][0], "Участие")
        raw["gameData"]["gameMode"] = "CLASSIC"
        del ally["scores"]["kills"]
        self.assertNotEqual(rows()[1][0], "Участие")
        me["scores"]["wardScore"] = -1
        self.assertEqual(rows()[0][0], "KDA")

    def test_nearest_outside_alert_and_opponent_without_prices(self):
        raw = voice.snapshot(t=10, role="JUNGLE")
        raw["allPlayers"][2]["items"] = None
        cards = live_cards(raw, voice.CATALOG)
        self.assertNotIn("lane", cards)
        metrics = cards["metrics"]["visual"]
        self.assertEqual(metrics["opponent"], "LeeSin")
        self.assertEqual(metric_rows(metrics, True)[0][:2], ("Дракон", "4:50"))
        self.assertIsNone(cards["objectives"]["visual"]["alert"])
        raw["allPlayers"] = raw["allPlayers"][:1]
        cards = live_cards(raw, voice.CATALOG)
        self.assertNotIn("opponent", cards["metrics"]["visual"])
        self.assertNotIn("tab", cards)

    def test_reference_pair_is_version_bound(self):
        def page(key):
            spell = dict(name="Умение", description="Описание", cooldownBurn="10")
            return dict(
                version="16.24.1",
                data={
                    key: dict(
                        name=key, id=key, spells=[spell] * 4,
                        stats=dict(attackrange=125 if key == "Sett" else 175,
                                   movespeed=340 if key == "Sett" else 335),
                        enemytips=["Отойди"], allytips=["Дави"]
                    )
                },
            )

        with patch("desktop.match_tools.get_json", side_effect=[page("Darius"), page("Sett")]):
            result = reference("16.24.1", "Darius", "Sett")
            self.assertEqual(result["matchup"]["count"], 2)
            self.assertEqual(result["title"], "Sett · Darius")
            self.assertEqual(result["lines"][8:], ["Дальность атаки · 125 против 175",
                                                  "Базовая скорость · 340 против 335"])
        with patch(
            "desktop.match_tools.get_json", side_effect=[page("Darius"), dict(page("Sett"), version="16.23.1")]
        ):
            result = reference("16.24.1", "Darius", "Sett")
            self.assertIsNone(result["matchup"])
            self.assertEqual(len(result["lines"]), 8)
            self.assertNotIn("Отойди", result["lines"])
        with patch("desktop.match_tools.get_json", return_value=page("Sett")) as request:
            result = reference("16.24.1", "Sett", "Sett")
            self.assertEqual(len(result["lines"]), 8)
            self.assertNotIn("Дави", result["lines"])
            self.assertIsNone(reference("16.24.1", "../Darius"))
            request.assert_called_once()

    def test_file_and_side_geometry(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = root / "Config/game.cfg"
            cfg.parent.mkdir()
            cfg.write_text(
                "[General]\nWidth=3440\nHeight=1440\n[HUD]\nGlobalScale=.64\nMinimapScale=1.25\nFlipMiniMap=1\n",
                encoding="utf-8",
            )
            config = game_layout([root])
            self.assertEqual(config, dict(display=(3440, 1440), hud=64, map=125, left=True))
            cfg.write_text("ошибка", encoding="utf-8")
            self.assertEqual(game_layout([root]), {})
            cfg.write_text("[HUD]\nMinimapScale=nan\nGlobalScale=7", encoding="utf-8")
            self.assertEqual(game_layout([root]), {})
        boxes = regions(1366, 768, config, [20, 190, 960, 675, 98])
        self.assertEqual(boxes["Tab"].width(), 940)
        self.assertEqual(boxes["Карта"].left(), 0)
        self.assertEqual(free_side(1366, 768, 330, 400, [boxes["Карта"], boxes["Tab"]])[0], "right")
        self.assertIsNone(free_side(640, 480, 650, 300, []))
        self.assertIsNone(near_map(640, 480, 640, 451, config))

    def test_only_normal_euw_games_get_a_separate_read_only_context(self):
        client = Mock(port=1234, token="test")
        client.region.return_value = "EUW"
        with (
            patch("desktop.worker.read_catalog", return_value={}),
            patch.object(Companion, "update_catalog", return_value={}),
        ):
            companion = Companion(client)
            self.addCleanup(companion.close)
            for queue, mode, game_id, expected in (
                (400, "InProgress", 77, True),
                (400, "EndOfGame", 77, False),
                (490, "InProgress", 22, True),
                (450, "InProgress", 33, False),
                (430, "InProgress", 0, False),
                (430, "ChampSelect", 77, False),
            ):
                client.call.return_value = desktop.gameflow(mode, game_id, queue)
                companion.last_read = 0
                companion.snapshot()
                self.assertEqual(bool(overlay_context(companion).get("limited")), expected)
                self.assertFalse(companion.voice_context["active"])
                self.assertIsNone(companion.game)
        raw = voice.snapshot()
        comparison = Mock()
        self.assertEqual(
            set(live_cards(raw, voice.CATALOG, options={"limited": True}, comparison=comparison)),
            {"metrics", "standings", "objectives"},
        )
        comparison.assert_not_called()
        raw["gameData"]["mapNumber"] = 12
        self.assertFalse(live_cards(raw, voice.CATALOG, options={"limited": True}))


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ux.ConnectionUXTests.setUpClass()
        cls.app = ux.ConnectionUXTests.app

    call = ux.ConnectionUXTests.call

    def setUp(self):
        self.area = dict(x=0, y=0, width=1920, height=1080)
        for guard in (
            patch("overlays.native.IS_WIN", False),
            patch("overlay_preferences.game_layout", return_value={}),
            patch("overlays.foreground_game", return_value=self.area),
            patch("desktop.live_overlays.foreground_game", return_value=None),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        ux.ConnectionUXTests.setUp(self)
        self.ctrl = self.window.overlays
        self.prefs = self.ctrl.preferences_model
        self.window.live_feed.timer.stop()
        self.call("click", control="menu_overlays")
        self.prefs.guide.setCurrentIndex(0)

    def read(self):
        return self.call("read", model="overlays")["data"]

    def rejected(self, method, **params):
        self.assertFalse(self.window.automation.dispatch(dict(method=method, **params))["ok"])

    def tick(self, t, tip=None, queue=420, role="TOP", game=1, cs=10):
        raw = voice.snapshot(t=t, role=role)
        raw["allPlayers"][0]["scores"]["creepScore"] = cs
        cards = live_cards(raw, voice.CATALOG, options=self.prefs.options())
        if tip:
            cards["advice"] = dict(title="Помощник", lines=[tip])
        self.ctrl.tools.observe((1, game), queue, raw, cards, self.prefs, {"10": {"median": 60, "count": 5}})
        self.ctrl.update_match(True, cards)
        return self.read()

    def test_flex_full_roster_on_ultrawide_with_tab_and_focus_change(self):
        self.area.update(width=3440, height=1440)
        raw = voice.snapshot(t=318, role="BOTTOM", gold=1543)
        players = []
        for team in ("ORDER", "CHAOS"):
            for role in ("BOTTOM", "MIDDLE", "TOP", "JUNGLE", "UTILITY"):
                row = deepcopy(raw["allPlayers"][0])
                if players:
                    row["riotId"] = f"Player{len(players)}#EUW"
                row.update(team=team, position=role)
                players.append(row)
        players[0]["items"] = [{"itemID": 1001}]
        raw["allPlayers"] = players
        session = (1, 77)
        self.window.snapshot = dict(phase="game", queueId=440, flowGeneration=1)
        self.window.companion.voice_context = dict(generation=1, gameId=77, observedAt=monotonic(),
                                                   role="BOTTOM", active=True)
        feed = self.window.live_feed
        feed.session = session
        feed.contents = live_cards(raw, voice.CATALOG, options=self.prefs.options())
        feed.raw_snapshot = raw
        self.window.update_live_cards(feed.contents)
        m = self.read()
        self.assertTrue(m["visible"]["metrics"] and m["visible"]["standings"] and m["visible"]["lane"])
        self.assertEqual(len(m["live"]["standings"]["visual"]["rows"]), 10)
        self.assertEqual(m["live"]["metrics"]["visual"]["gold"], 1543)
        self.assertEqual(m["live"]["tab"]["visual"]["differences"][3], 300)
        self.assertTrue(m["tab"]["dataAvailable"])
        with patch("overlays.foreground_game", return_value=None):
            self.ctrl.sync()
            self.assertFalse(any(self.read()["visible"].values()))

    def test_single_notice_priority_expiry_history_and_new_game(self):
        m = self.tick(247, voice.PHRASES["skills"])
        self.assertEqual(m["tools"]["notice"]["kind"], "objectives")
        self.assertFalse(m["visible"]["advice"])
        self.call("set", control="overlay_objectives", value=False)
        self.assertTrue(self.read()["visible"]["advice"])
        self.call("set", control="overlay_objectives", value=True)
        self.tick(248, voice.PHRASES["skills"])
        self.call("match_panel", action="history")
        m = self.read()
        self.assertFalse(m["visible"]["advice"] or m["visible"]["objectives"])
        self.assertEqual(len(m["tools"]["card"]["lines"]), 2)
        self.call("match_panel", action="hide")
        m = self.tick(250, voice.PHRASES["skills"])
        self.assertTrue(m["visible"]["advice"])
        self.assertTrue(self.ctrl.cards["advice"].content["single"])
        self.assertIsNone(self.tick(256)["tools"]["notice"])
        m = self.tick(600, voice.PHRASES["hoard"])
        self.assertEqual(m["tools"]["notice"]["title"], "Личная норма")
        self.assertFalse(self.tick(5, game=2)["tools"]["log"])

    def test_retired_text_cannot_reach_pending_notifications_or_history(self):
        for t, stale in enumerate(("Купи тотем.", "Возможен ганк, проверь миникарту и обзор.",
                                   "У оппонента второй уровень, отойди.", "Собран предмет, пик силы."), 300):
            m = self.tick(t, stale)
            self.assertFalse(m["tools"]["pending"])
            self.assertFalse(m["tools"]["log"])
            self.assertIsNone(m["tools"]["notice"])
        self.call("match_panel", action="history")
        self.assertEqual(self.read()["tools"]["card"]["lines"], ["Пока нет событий"])
        self.call("match_panel", action="hide")
        m = self.tick(304, voice.PHRASES["item"])
        self.assertEqual(m["tools"]["notice"]["text"], "Собран предмет.")
        self.call("match_panel", action="history")
        self.assertEqual(self.read()["tools"]["card"]["lines"], ["5:04  Собран предмет."])

    def test_preset_remembers_manual_profile_and_keeps_other_values(self):
        self.rejected("click", control="overlay_role_preset")
        self.call("select", control="overlay_profile", value="UTILITY")
        self.call("select", control="overlay_card", value="metrics")
        self.call("set", control="overlay_card_opacity", value=76)
        self.call("overlay_position", overlay="metrics", x=0.22, y=0.11)
        self.call("click", control="overlay_role_preset")
        m = self.read()
        self.assertEqual(m["settings"]["cards"]["metrics"]["opacity"], 76)
        self.assertEqual(m["positions"]["metrics"], (0.22, 0.11))
        self.assertTrue(m["settings"]["profiles"]["UTILITY"])
        self.assertFalse(m["settings"]["cards"]["purchase"]["enabled"])
        self.assertEqual(self.tick(15, role="")["settings"]["profile"], "UTILITY")
        self.rejected("click", control="overlay_role_preset")
        self.assertEqual(self.tick(20, role="TOP")["settings"]["profile"], "common")
        self.ctrl.update_match(False, {})
        self.assertEqual(self.read()["settings"]["profile"], "UTILITY")

    def test_stale_notice_and_wrong_patch_do_not_leak_into_the_overlay(self):
        self.tick(120, "Пора в магазин")
        self.prefs.guide.setCurrentIndex(self.prefs.guide.findData(119))
        raw = voice.snapshot(t=121)
        cards = live_cards(raw, dict(voice.CATALOG, patch="16.23.1"), options={"gamePatch": "16.24"})
        self.assertFalse(cards["metrics"]["visual"]["guideCompatible"])
        with patch.object(self.ctrl.tools.executor, "submit") as request:
            self.ctrl.tools.observe((1, 1), 420, raw, cards, self.prefs)
            request.assert_not_called()
        stale = {"advice": dict(title="Подсказка", lines=["Предыдущее сообщение"])}
        self.ctrl.tools.observe((1, 1), 420, None, stale, self.prefs)
        self.ctrl.update_match(True, stale)
        m = self.read()
        self.assertFalse(m["visible"]["advice"])
        self.assertFalse(m["tools"]["pending"])

    def test_game_settings_auto_manual_fallback_conflict_and_undo(self):
        with patch(
            "overlay_preferences.game_layout", return_value=dict(display=(3440, 1440), hud=45, map=145, left=True)
        ):
            self.call("click", control="overlay_layout_refresh")
        geometry = self.read()["settings"]["layout"]["geometry"]
        self.assertEqual(geometry["source"], "game.cfg")
        self.assertEqual(geometry["hud"], 45)
        self.rejected("set", control="overlay_hud_scale", value=60)
        self.call("set", control="overlay_hud_auto", value=False)
        self.call("set", control="overlay_hud_scale", value=60)
        self.call("set", control="overlay_map_scale", value=110)
        self.call("set", control="overlay_map_left", value=True)
        self.rejected("set", control="overlay_map_scale", value=301)
        self.call("overlay_position", overlay="purchase", x=0.005, y=0.995)
        layout = self.read()["settings"]["layout"]
        self.assertEqual(layout["geometry"]["hud"], 60)
        self.assertTrue(any("Карта" in issue for issue in layout["issues"]))
        self.call("click", control="overlay_undo")
        self.assertIsNone(self.read()["positions"]["purchase"])

    def test_actual_samples_and_per_card_readability_with_input_validation(self):
        for width, height in ((1570, 940), (1160, 770)):
            self.window.resize(width, height)
            self.app.processEvents()
            self.assertEqual(self.window.scroll.horizontalScrollBar().maximum(), 0)
        self.call("select", control="overlay_display", value="3440x1440")
        self.call("set", control="overlay_sample_size", value=True)
        self.call("select", control="overlay_card", value="metrics")
        preview = self.prefs.preview
        preview.animate()
        default = preview.sample.toImage()
        field = self.call("read", control="overlay_card_font")["data"]
        self.assertEqual((field["minimum"], field["maximum"]), (85, 125))
        self.call("set", control="overlay_card_font", value=125)
        preview.animate()
        large = preview.sample.toImage()
        self.assertNotEqual(default, large)
        self.assertEqual(default.size(), large.size())
        self.call("set", control="overlay_card_background", value=40)
        preview.animate()
        light_background = preview.sample.toImage()
        self.assertNotEqual(large, light_background)
        self.assertLess(light_background.pixelColor(9, 11).alpha(), large.pixelColor(9, 11).alpha())
        self.assertEqual(self.read()["settings"]["readability"]["metrics"], dict(background=40, font=125))
        self.rejected("set", control="overlay_card_background", value=39)
        self.rejected("set", control="overlay_card_font", value=126)
        dark = preview.grab().toImage()
        self.call("set", control="overlay_light", value=True)
        self.assertNotEqual(dark, preview.grab().toImage())
        self.call("select", control="overlay_card", value="build")
        self.rejected("set", control="overlay_card_font", value=110)
        for name in self.ctrl.samples:
            self.call("select", control="overlay_card", value=name)
            preview.animate()
            self.assertFalse(preview.sample.isNull())
        self.assertEqual(self.read()["settings"]["readability"]["tab"], dict(background=100, font=100))

    def test_exercise_hotkey_restart_unknown_cs_and_focus_loss(self):
        self.tick(16, queue=3140, cs=3)
        with patch.object(overlays.native, "detail_key", side_effect=lambda k: k == 117):
            self.tick(40, queue=3140, cs=7)
            self.assertEqual(self.tick(65, queue=3140, cs=12)["tools"]["exercise"]["count"], 5)
        self.tick(66, queue=3140, cs=None)
        self.rejected("match_panel", action="restart")
        self.assertFalse(self.ctrl.detail.isVisible())
        self.tick(70, queue=3140, cs=14)
        self.call("match_panel", action="restart")
        self.assertEqual(self.read()["tools"]["exercise"]["initial"], 14)
        with patch("overlays.foreground_game", return_value=None):
            self.ctrl.sync()
            self.assertFalse(self.ctrl.detail.isVisible())
            self.assertEqual(self.read()["tools"]["diagnostics"]["cards"]["metrics"]["reason"], "focus")

    def test_compatible_countdown_pin_and_no_alt_in_combat(self):
        self.call("set", control="overlay_compatible", value=True)
        self.call("set", control="overlay_map_left", value=True)
        self.call("select", control="overlay_pin_key", value=120)
        with patch.object(overlays.native, "overlay_edit_key", return_value=True):
            self.tick(120)
            self.assertFalse(self.ctrl.editing)
        card = self.ctrl.cards["objectives"]
        self.assertEqual(card.content["visual"]["countdown"]["seconds"], 180)
        self.assertLess(card.x(), 100)
        self.assertLess(card.y() + card.height(), 1080 * 0.73)
        self.call("match_panel", action="pin")
        m = self.read()
        self.assertTrue(m["tools"]["visible"])
        self.assertFalse(m["visible"]["metrics"])
        self.assertTrue(m["visible"]["standings"])
        self.call("match_panel", action="hide")
        self.assertTrue(self.read()["visible"]["metrics"])
        self.call("set", control="overlay_alert_only", value=True)
        self.assertFalse(self.tick(130)["visible"]["objectives"])
        self.assertTrue(self.tick(240)["visible"]["objectives"])

    def test_guide_api_displays_only_current_patch_stats_and_spells(self):
        def page(key, name, stats):
            spells = [dict(name=f"Умение {letter}", description="Описание", cooldownBurn="8")
                      for letter in "QWER"]
            return dict(version="16.24.1", data={key: dict(name=name, id=key, spells=spells, stats=stats,
                                                           enemytips=["Отойди"], allytips=["Дави"])})

        def immediate(task, *args):
            future = Future()
            future.set_result(task(*args))
            return future

        enemy = page("Darius", "Дариус", dict(attackrange=175, hp=620))
        mine = page("Sett", "Сетт", dict(attackrange=125, hp=670))
        self.call("select", control="overlay_guide_key", value=119)
        with (patch.dict(voice.CATALOG, patch="16.24.1"),
              patch("desktop.match_tools.get_json", side_effect=[enemy, mine]) as fetch,
              patch.object(self.ctrl.tools.executor, "submit", side_effect=immediate)):
            self.tick(100)
            self.tick(101)
            self.assertEqual(fetch.call_count, 2)
        self.call("match_panel", action="guide")
        model = self.read()["tools"]
        self.assertEqual(model["guide"]["matchup"], dict(me="Sett", enemy="Darius", count=2))
        self.assertEqual(model["card"]["title"], "Сетт · Дариус")
        self.assertEqual(model["card"]["lines"][8:],
                         ["Дальность атаки · 125 против 175", "Здоровье, ур. 1 · 670 против 620"])
        self.assertTrue(self.ctrl.detail.isVisible())

    def test_guide_avoids_scoreboard_and_reports_no_space(self):
        self.tick(30)
        self.prefs.guide.setCurrentIndex(self.prefs.guide.findData(119))
        self.ctrl.tools.guide = dict(title="Тест", lines=["Способность", "Длинное описание умения " * 20] * 4)
        self.area.update(width=1366, height=768)
        self.call("set", control="overlay_standings", value=False)
        self.call("set", control="overlay_metrics", value=False)
        self.call("set", control="overlay_lane", value=False)
        self.call("set", control="overlay_purchase", value=False)
        self.call("match_panel", action="guide")
        self.assertTrue(self.read()["tools"]["placement"]["compact"])
        self.assertTrue(self.ctrl.detail.isVisible())
        self.prefs.frame = [0, 160, 1060, 740, 70]
        self.ctrl.show_details(overlays.QRect(0, 0, 1366, 768), self.ctrl.tools.guide, True, self.prefs.geometry())
        self.assertEqual(self.ctrl.placement["side"], "right")
        self.prefs.frame = [0, 160, 1366, 740, 70]
        self.ctrl.show_details(overlays.QRect(0, 0, 1366, 768), self.ctrl.tools.guide, True, self.prefs.geometry())
        self.assertEqual(self.ctrl.placement["reason"], "no_space")
        self.assertFalse(self.ctrl.detail.isVisible())

    def test_limited_feed_no_shop_or_import_and_unsupported_mode_diagnostics(self):
        w, feed = self.window, self.window.live_feed
        w.snapshot.update(phase="InProgress", queueId=400)
        w.companion.catalog = voice.CATALOG
        w.companion.overlay_context = dict(
            limited=True, active=True, observedAt=monotonic(), generation=1, gameId=42, queue=400
        )
        feed.session = (1, 42)
        future = Future()
        future.set_result(voice.snapshot())
        feed.job = (feed.session, future)
        with (
            patch.object(feed.executor, "submit", return_value=Future()),
            patch.object(feed.quick_buy, "poll", return_value={}) as shop,
        ):
            feed.poll()
        shop.assert_called_once_with(None, (1, 42), voice.CATALOG)
        self.assertEqual(set(feed.contents), {"metrics", "objectives", "standings"})
        m = self.read()["tools"]["diagnostics"]
        self.assertEqual(m["mode"], "limited")
        self.assertTrue(m["cards"]["metrics"]["visible"])
        self.assertEqual(m["cards"]["purchase"]["reason"], "mode")
        self.rejected("match_panel", action="guide")
        w.companion.overlay_context = {}
        w.snapshot["queueId"] = 450
        feed.poll()
        m = self.read()["tools"]["diagnostics"]
        self.assertEqual(m["name"], "ARAM")
        self.assertFalse(m["active"])
        self.assertFalse(any(self.read()["visible"].values()))
