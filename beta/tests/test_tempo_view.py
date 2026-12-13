"""Проверка двух видов темпа по данным матча в тех же виджетах, что и в EXE."""
import unittest
from unittest.mock import patch

import test_connection_ux as ux
import test_voice as voice
from PySide6.QtCore import QRectF, QSize
from desktop.live_overlays import live_cards
from desktop.overlay_geometry import nearest_gap, regions
import overlays
from tempo_view import example, tempo_model, tempo_size


class TempoDataTests(unittest.TestCase):
    def test_missing_scores_do_not_create_zeros_or_spurious_comparisons(self):
        raw = voice.snapshot(t=0, role="UTILITY", gold=0)
        raw["allPlayers"][0]["scores"] = {}
        data = live_cards(raw, voice.CATALOG, options={"limited": True})["metrics"]["visual"]
        for view in ("strip", "table"):
            model = tempo_model(data, view)
            self.assertEqual(model["score"], "")
            self.assertEqual([(r["key"], r["value"]) for r in model["rows"]], [("gold", "0")])
        raw["allPlayers"][0]["scores"].update(kills=0, deaths=0, assists=0, wardScore=0)
        data = live_cards(raw, voice.CATALOG, options={"limited": True})["metrics"]["visual"]
        self.assertEqual([r["key"] for r in tempo_model(data, "strip")["rows"]],
                         ["vision", "kdaRatio", "gold"])
        self.assertNotIn("participation", data)

    def test_broken_score_does_not_hide_standings_or_compare_unknown_kda(self):
        rank = dict(state="ready", name="Изумруд", kda=2.8, gold=12800, cs=165, games=80)
        for field in ("kills", "assists", "deaths"):
            for value in (None, -1, "7", False):
                with self.subTest(field=field, value=value):
                    raw = voice.snapshot(t=600, gold=1660)
                    scores = raw["allPlayers"][0]["scores"]
                    scores.update(kills=2, deaths=1, assists=5, creepScore=74)
                    scores[field] = value
                    cards = live_cards(raw, voice.CATALOG, comparison=lambda *_: rank)
                    self.assertIn("standings", cards)
                    data = cards["metrics"]["visual"]
                    self.assertFalse(data["scoreKnown"])
                    for key in ("kda", "kdaRatio", "kdaDelta"):
                        self.assertIsNone(data[key])
                    self.assertIn("KDA: —", cards["metrics"]["lines"])
                    self.assertEqual(overlays.metric_rows(data, False)[-1][1], "—")
                    rows = tempo_model(data, "table")["rows"]
                    self.assertEqual([r["key"] for r in rows], ["csMinute", "cs", "gold"])

    def test_alternative_sources_and_role_limits(self):
        jungle = example("JUNGLE")
        rows = tempo_model(jungle, "table")["rows"]
        self.assertEqual(next(r["value"] for r in rows if r["key"] == "next"), "1:05")
        game = dict(jungle, next=None, csMinute=None, cs="—", rank={"state": "unavailable", "name": "Алмаз"})
        model = tempo_model(game, "table")
        self.assertIn("нет данных", model["rankNote"])
        self.assertEqual([r["key"] for r in model["rows"]], ["kdaRatio", "gold"])
        support = example("UTILITY")
        self.assertEqual([r["key"] for r in tempo_model(support, "strip")["rows"]],
                         ["vision", "participation", "kdaRatio"])
        self.assertNotIn("csMinute", [r["key"] for r in tempo_model(support, "table")["rows"]])
        rank = dict(state="ready", name="Изумруд", kda=2.8, gold=12800, cs=165)
        ranked = tempo_model(dict(jungle, rank=rank, kdaDelta=4.2), "table")
        self.assertIn("за матч", ranked["rankNote"])
        self.assertEqual({r["key"]:r["delta"] for r in ranked["rows"] if r["delta"] is not None},
                         {"csMinute": -0.6, "kdaRatio": 4.2})

    def test_placement_keeps_anchor_or_moves_without_overlapping(self):
        self.assertEqual(nearest_gap(1920, 1080, 250, 80, (.31,.49), []), (.31,.49))
        self.assertIsNone(nearest_gap(250, 120, 251, 80, (0,0), []))
        self.assertIsNone(nearest_gap(250, 120, 250, 80, (0,0), [QRectF(0,0,250,120)]))
        for width, height in ((1280,720), (1920,1080), (3440,1440)):
            for ratio in (1, 1.25, 1.5):
                w,h = round(264*ratio), round(158*ratio)
                zones = regions(width,height,dict(map=80,hud=75,left=True))
                blocked = [zones["Tab"],zones["Карта"],QRectF(width-320,40,320,180)]
                slot = nearest_gap(width,height,w,h,(.5,.5),blocked)
                if slot is None:
                    self.assertLessEqual(width,1280)
                    continue
                rect = QRectF(round((width-w)*slot[0]),round((height-h)*slot[1]),w,h)
                self.assertTrue(QRectF(0,0,width,height).contains(rect))
                self.assertFalse(any(r.intersects(rect) for r in blocked))


class TempoWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ux.ConnectionUXTests.setUpClass()
        cls.app = ux.ConnectionUXTests.app

    call = ux.ConnectionUXTests.call

    def setUp(self):
        self.area = dict(x=35, y=20, width=1920, height=1080)
        self.tab = False
        self.focus = True
        for guard in (
            patch("overlays.native.IS_WIN", False),
            patch("overlay_preferences.game_layout", return_value={}),
            patch("overlays.foreground_game", side_effect=lambda: self.area if self.focus else None),
            patch("overlays.native.scoreboard_key", side_effect=lambda: self.tab),
            patch("desktop.live_overlays.foreground_game", return_value=None),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        ux.ConnectionUXTests.setUp(self)
        self.window.live_feed.timer.stop()
        self.ctrl = self.window.overlays
        self.ctrl.preferences_model.guide.setCurrentIndex(0)
        self.ctrl.tab_finder.update = lambda *args: None
        self.surface = self.ctrl.cards["metrics"]
        self.call("click", control="menu_overlays")

    def read(self):
        return self.call("read", model="overlays")["data"]

    def choose(self, view="adaptive"):
        self.call("select", control="overlay_tempo_view", value=view)

    def game(self, role="TOP"):
        raw = voice.snapshot(t=600, gold=1660, role=role, level=11)
        raw["allPlayers"][0]["scores"].update(kills=2, assists=5, deaths=1, creepScore=74, wardScore=18)
        cards = live_cards(raw, voice.CATALOG, options={"csTarget":8})
        self.ctrl.tools.observe((1,11),420,raw,cards,self.ctrl.preferences_model)
        self.ctrl.update_match(True, cards)
        self.app.processEvents()

    def test_default_table_does_not_require_tab_or_depend_on_compact(self):
        self.assertFalse(self.window.settings.contains("overlays/tempo_view"))
        self.assertEqual(self.read()["settings"]["tempoView"], "table")
        self.assertEqual(self.read()["tools"]["tempoExample"]["view"], "table")
        self.assertEqual(self.ctrl.gallery.previews["metrics"].sample.sizeHint(), QSize(264, 158))
        self.call("set", control="overlay_compact", value=True)
        self.game()
        for down in (False, True, False):
            self.tab = down
            self.ctrl.sync()
            live = self.read()
            self.assertTrue(live["visible"]["metrics"])
            view = live["tools"]["tempo"]
            self.assertEqual(view["view"], "table")
            self.assertFalse(view["compact"])
            self.assertEqual([r["key"] for r in view["rows"]], ["csMinute", "cs", "kdaRatio", "gold"])
            self.assertEqual(self.surface.size(), QSize(264, 158))
        self.call("set", control="overlay_metrics", value=False)
        self.tab = True
        self.ctrl.sync()
        self.assertFalse(self.read()["visible"]["metrics"])

    def test_existing_role_profile_respects_hidden_card_and_explicit_view_on_reload(self):
        settings = self.window.settings
        prefix = "overlays/profiles/UTILITY/metrics/"
        settings.setValue("overlays/manual_profile", "UTILITY")
        settings.setValue("overlays/profiles/UTILITY/automatic", True)
        settings.setValue(prefix + "position", [.31, .74])
        settings.setValue(prefix + "enabled", False)
        settings.setValue(prefix + "scale", 120)
        settings.setValue("overlays/compact", True)
        settings.setValue("overlays/reset_key", 120)
        for saved in (None, "classic", "strip", "adaptive", "table"):
            with self.subTest(saved=saved):
                if saved:
                    settings.setValue("overlays/tempo_view", saved)
                ctrl = overlays.OverlayControls(self.window, settings, self.ctrl.artwork,
                                                self.ctrl.cards["build"].card.catalog)
                try:
                    prefs = ctrl.preferences_model
                    prefs.follow("UTILITY")
                    state = prefs.state()
                    self.assertEqual(state["tempoView"], saved or "table")
                    self.assertFalse(state["cards"]["metrics"]["enabled"])
                    self.assertEqual(state["cards"]["metrics"]["scale"], 120)
                    self.assertEqual(state["hotkeys"]["reset"], 120)
                    self.assertTrue(state["compact"])
                    self.assertEqual(ctrl.cards["metrics"].position, (.31, .74))
                    self.assertEqual(settings.value("overlays/tempo_view"), saved)
                finally:
                    ctrl.close()

    def test_local_api_preview_and_settings_survive_switching(self):
        field = self.call("read",control="overlay_tempo_view")["data"]
        self.assertEqual(field["value"], "table")
        blocked = self.window.automation.dispatch(dict(method="set", control="overlay_tempo_sample", value=True))
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["error"]["code"], "control_disabled")
        self.assertIn("adaptive",[o["value"] for o in field["options"]])
        self.assertTrue(field["stableId"])
        self.call("select",control="overlay_card",value="metrics")
        self.call("set",control="overlay_sample_size",value=True)
        self.call("set",control="overlay_card_inherit",value=False)
        self.call("set",control="overlay_card_scale",value=140)
        self.call("set",control="overlay_card_font",value=125)
        self.call("overlay_position",overlay="metrics",x=.51,y=.48)
        old = self.read()["settings"]
        self.choose()
        model=self.read()
        self.assertEqual(model["settings"]["tempoView"],"adaptive")
        for k in ("cards","hotkeys","readability","profile","compact","tier"):
            self.assertEqual(old[k],model["settings"][k])
        self.assertEqual(self.window.settings.value("overlays/tempo_view"),"adaptive")
        self.assertIsNone(model["tools"]["tempo"])
        preview=self.ctrl.preferences_model.preview
        preview.animate()
        self.assertFalse(preview.sample.isNull())
        self.assertEqual(preview.sample.deviceIndependentSize().toSize(),QSize(338,78)*1.4)
        self.assertEqual(self.ctrl.gallery.previews["metrics"].sample.sizeHint(),QSize(338,78))
        self.call("set", control="overlay_tempo_sample", value=True)
        preview.animate()
        self.assertEqual(self.read()["tools"]["tempoExample"]["view"], "table")
        self.assertEqual(preview.sample.deviceIndependentSize().toSize(), QSize(264,158)*1.4)
        self.assertFalse(self.window.automation.dispatch(dict(method="select",control="overlay_tempo_view",
                                                             value="unknown"))["ok"])
        self.assertEqual(self.read()["settings"]["tempoView"],"adaptive")
        self.call("select",control="overlay_profile",value="UTILITY")
        self.call("click", control="overlay_laboratory")
        self.call("set",control="overlay_preview",value=True)
        self.assertEqual(self.read()["tools"]["tempo"]["role"],"UTILITY")
        self.assertEqual(self.read()["tools"]["tempo"]["view"], "strip")
        self.call("set",control="overlay_preview",value=False)
        self.choose("classic")
        self.assertEqual(self.ctrl.gallery.previews["metrics"].sample.sizeHint(),QSize(235,134))
        self.assertFalse(self.read()["settings"]["tempoSample"])

    def test_fixed_views_and_adaptive_share_one_layout_and_avoid_tab(self):
        choices = self.call("read", control="overlay_tempo_view")["data"]["options"]
        self.assertEqual([o["value"] for o in choices], ["classic", "strip", "table", "adaptive"])
        self.call("overlay_position", overlay="metrics", x=.51, y=.48)
        self.call("set", control="overlay_compact", value=True)
        self.game()
        original = self.read()["settings"]
        self.choose()
        self.call("set", control="overlay_tempo_sample", value=True)
        for view in ("strip", "table"):
            with self.subTest(view=view):
                self.choose(view)
                self.assertEqual(self.window.settings.value("overlays/tempo_view"), view)
                self.assertFalse(self.read()["settings"]["tempoSample"])
                self.assertFalse(self.ctrl.preferences_model.tempo_sample.isEnabled())
                self.assertEqual(self.read()["tools"]["tempoExample"]["view"], view)
                for down in (False, True, False):
                    self.tab = down
                    self.ctrl.sync()
                    data = self.read()
                    self.assertEqual(data["tools"]["tempo"]["view"], view)
                    self.assertEqual(data["tools"]["tempo"]["compact"], view == "strip" and not down)
                    self.assertEqual(data["tools"]["tempoPlacement"]["moved"], down)
                    self.assertTrue(data["visible"]["metrics"])
                    self.assertEqual(self.surface.position, (.51, .48))
                    self.assertEqual(data["settings"]["cards"], original["cards"])
        self.choose("table")
        self.assertEqual(self.read()["settings"], original)

    def test_game_tab_focus_missing_data_and_classic_restore(self):
        self.choose()
        self.call("overlay_position",overlay="metrics",x=.51,y=.48)
        self.game()
        saved=self.surface.position
        self.assertEqual(saved,(.51,.48))
        for down in (False,True,False):
            self.tab=down
            self.ctrl.sync()
            data=self.read()
            tempo=data["tools"]["tempo"]
            self.assertEqual(tempo["view"], "table" if down else "strip")
            self.assertEqual(tempo["rows"][0],dict(key="csMinute",label="CS/мин",value="7,4",hint="Цель 8,0",delta=-.6))
            self.assertTrue(data["visible"]["metrics"])
            self.assertEqual(self.surface.size(),tempo_size(tempo))
            self.assertFalse(self.surface.card.grab().isNull())
            self.assertEqual(self.surface.position,saved)
            self.assertEqual(data["tools"]["tempoPlacement"]["moved"],down)
            if down:
                self.focus=False
                self.ctrl.sync()
                self.assertFalse(self.surface.isVisible())
                self.assertEqual(self.read()["tools"]["tempo"]["view"],"strip")
                self.focus=True
        self.ctrl.update_match(True,{})
        self.assertFalse(self.surface.isVisible())
        self.assertIsNone(self.read()["tools"]["tempo"])
        self.game("UTILITY")
        self.assertTrue(self.surface.isVisible())
        self.assertEqual(self.read()["tools"]["tempo"]["rows"][0]["key"],"vision")
        self.choose("classic")
        self.assertIsNone(self.read()["tools"]["tempo"])
        self.assertEqual(self.surface.position,saved)

    def test_scaled_tab_overlay_fits_actual_frame_and_siblings_or_hides(self):
        self.choose()
        self.call("set",control="overlay_scale",value=140)
        self.call("set",control="overlay_card_font",value=125)
        self.call("set",control="overlay_compact",value=True)
        self.game()
        self.assertTrue(self.surface.card.compact)
        self.tab=True
        frame=(327,264,1531,920,194)
        self.ctrl.tab_finder.update=lambda *args:dict(frame=frame,confidence=.97,teams=["ORDER","CHAOS"],
                                                      columns=[["Sett"],["Darius"]])
        self.ctrl.sync()
        self.assertTrue(self.ctrl.scoreboard.isVisible())
        self.assertTrue(self.surface.isVisible())
        self.assertFalse(self.surface.card.compact)
        box=QRectF(*overlays.native.geometry(self.surface))
        self.assertTrue(QRectF(35,20,1920,1080).contains(box))
        for w in (*self.ctrl.cards.values(),self.ctrl.scoreboard):
            if w is not self.surface and w.isVisible():
                self.assertFalse(box.intersects(QRectF(*overlays.native.geometry(w))))
        self.area.update(width=230,height=120)
        self.ctrl.tab_finder.update=lambda *args:None
        self.ctrl.sync()
        self.assertFalse(self.surface.isVisible())
        self.assertEqual(self.read()["tools"]["tempoPlacement"]["reason"],"no_space")
        self.area.update(width=1920,height=1080)
        self.tab=False
        self.ctrl.sync()
        self.assertTrue(self.surface.isVisible())
        self.assertTrue(self.surface.card.compact)
