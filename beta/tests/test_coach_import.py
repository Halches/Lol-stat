"""Сценарии v3 на изолированных данных, без записей в клиент LoL."""
import time
from pathlib import Path
from concurrent.futures import Future
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import test_build_reliability as reliability
import test_connection_ux as ux
from test_desktop_audit import overlays
from desktop.coach_data import review, eligible, insights, evaluate_goal
from desktop.match_tools import MatchTools, reference
from desktop.rune_guard import RuneGuard


def fixture():
    players = [{"participantId": i, "teamId": 100 if i <= 5 else 200, "championId": 100 + i,
                "teamPosition": ("TOP","MIDDLE","JUNGLE","BOTTOM","UTILITY")[(i-1) % 5]}
               for i in range(1, 11)]
    game = dict(gameId=50, gameDuration=1800, queueId=420, participants=players,
                participantIdentities=[dict(participantId=1, player=dict(puuid="user"))])
    frames = []
    for m in range(31):
        gold = [0, 60, 80, 50, 9, 130, 210, 300, 400, 490, 540, 620, 590, 700, 680, 810, 950, 300, -200,
                -350, -40, 360, 1200, 850, 730, 970, 1140, 1250, 1150, 1550, 1670][m]
        participants = {str(i): dict(totalGold=500+350*m+(gold if i==1 else 0),
                                    minionsKilled=7*m if i==1 else 6*m, jungleMinionsKilled=0) for i in range(1,11)}
        events = []
        if m == 5:
            events.append(dict(type="CHAMPION_KILL", victimId=1, timestamp=285000))
        if m == 17:
            events.append(dict(type="BUILDING_KILL", buildingType="TOWER_BUILDING", teamId=100, timestamp=998000))
        if m == 21:
            events.append(dict(type="ELITE_MONSTER_KILL", monsterType="BARON_NASHOR", killerId=2, timestamp=1240000))
        if m == 22:
            events.append(dict(type="BUILDING_KILL", buildingType="TOWER_BUILDING", teamId=200, timestamp=1300000))
        frames.append(dict(timestamp=m*60000, events=events, participantFrames=participants))
    return game, {"frames":frames}, {"ids":{"106":"Darius"}, "names":{"Darius":"Дариус"}}


def rows(now):
    g, tl, cat = fixture()
    report = review(g, tl, "user", cat)
    return [dict(id="EUW1_"+str(60-i), playedAt=now-86400000*i, duration=1800, win=(i%3 != 1), vision=32,
                 portrait="Sett", champion="Сетт", position="TOP", queue=420, cs=240-3*i, review=report)
            for i in range(12)]


class ReviewTests(unittest.TestCase):
    def test_checkpoints_objects_and_swing(self):
        report = rows(10**12)[0]["review"]
        self.assertEqual(report["points"]["15"]["diff"], 15)
        self.assertEqual(report["d14"], 1)
        self.assertEqual(report["opponent"], "Darius")
        self.assertEqual(report["objects"][0]["towers"], 1)
        self.assertEqual(report["objects"][0]["start"], 1260)
        self.assertEqual(len(report["moments"]), 3)
        self.assertEqual(report["moments"][0]["events"][0]["name"], "Потеряли башню")

    def test_no_opponent_or_incomplete_fields_no_invented_stats(self):
        game, tl, cat = fixture()
        game["participants"][6]["teamPosition"] = "TOP"
        del tl["frames"][10]["participantFrames"]["1"]["minionsKilled"]
        tl["frames"].pop(4)
        report = review(game, tl, "user", cat)
        self.assertIsNone(report["opponent"])
        self.assertIsNone(report["d14"])
        self.assertIsNone(report["points"]["10"]["cs"])
        self.assertIsNone(evaluate_goal({"review":report}, "cs"))
        self.assertIsNone(review(game, tl, "different", cat))

    def test_queue_role_and_remake_filter(self):
        matches = rows(10**12)
        matches[1]["queue"] = 440
        matches[2]["remake"] = True
        matches[3] = dict(matches[3], review=dict(matches[3]["review"], role="MIDDLE"))
        model = insights(matches, matches[0], 10**12)
        self.assertFalse(eligible(matches[2]))
        self.assertEqual(len(model["matchup"]), 9)
        self.assertEqual(model["week"]["recent"], 4)
        self.assertEqual(model["baseline"]["10"], {"count":8, "median":70})
        self.assertTrue(evaluate_goal(matches[0], "safe"))
        self.assertTrue(evaluate_goal(matches[0], "vision"))

    def test_practice_and_history_reset(self):
        tools = MatchTools()
        self.addCleanup(tools.close)
        prefs = Mock()
        prefs.guide.currentData.return_value = 0
        prefs.training_goal.currentData.return_value = 70
        def tick(t, cs, queue=3140):
            raw = {"gameData":{"gameTime": t}, "events":{"Events":[dict(EventName="DragonKill", EventTime=5)]}}
            tools.observe((0, 1), queue, raw, dict(metrics={"visual":{"cs":str(cs)}}), prefs)
        tick(20, 3)
        tick(25, 4)
        self.assertEqual(len(tools.log), 1)
        tools.restart()
        tick(625, 76)
        self.assertEqual(tools.plan["count"], 72)
        self.assertTrue(tools.plan["finished"])
        tick(628, 78)
        self.assertEqual(tools.plan["count"], 72)
        tick(1, 0)
        self.assertFalse(tools.log)
        self.assertFalse(tools.plan["finished"])
        tick(700, 82)
        self.assertFalse(tools.plan["valid"])
        tick(800, 82, 420)
        self.assertIsNone(tools.exercise())

    def test_reference_checks_patch_and_strips_markup(self):
        spell = dict(name="Атака", cooldownBurn="8", description="<b>Удар</b> рядом")
        data = dict(version="16.24.1", data=dict(Sett=dict(id="Sett",name="Сетт",spells=[spell]*4)))
        with patch("desktop.match_tools.get_json", return_value=data):
            self.assertIsNone(reference("16.23.1","Sett"))
            result = reference("16.24.1","Sett")
            self.assertEqual(result["lines"][1], "Удар рядом")


class ImportTests(unittest.TestCase):
    setUp = reliability.ReliabilityTests.setUp

    def apply(self, parts, **kwargs):
        build = self.companion.visible_builds()["pick"]
        return self.companion.export(list(self.companion.build_key), "pick", selected_parts=parts,
                                     revision=build["revision"], **kwargs)

    def test_independent_parts_all_seven_combinations(self):
        for mask in range(1,8):
            self.client.reset_mock()
            parts = [key for i, key in enumerate(("runes","items","spells")) if mask & (1 << i)]
            self.apply(parts)
            for key in ("runes","items","spells"):
                self.assertEqual(getattr(self.client, "set_"+key).call_count, int(key in parts))

    def test_unknown_patch_and_replaced_variant_cannot_trigger_autoimport(self):
        self.client.game_version.return_value = None
        self.apply(["items"])
        self.client.set_items.assert_not_called()
        self.client.game_version.return_value = "16.23"
        old = self.companion.visible_builds()["pick"]["revision"]
        self.build["source"] = "Изменилось"
        self.companion.export(list(self.companion.build_key), "pick", revision=old, selected_parts=["runes"])
        self.client.set_runes.assert_not_called()

    def test_flex_import_repairs_only_the_incomplete_inactive_helper_page(self):
        from lcu import LCU
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        guard = self.companion.rune_guard = RuneGuard(Path(temp.name))
        self.client.me.return_value = dict(puuid="user")
        flow = self.client.call.return_value
        flow["gameData"]["queue"]["id"] = 440
        self.client.game_version.side_effect = lambda: LCU.game_version(self.client)
        old = dict(id=17, name="LoL Helper: Jhin", primaryStyleId=8200, subStyleId=8000, isEditable=True,
                   isValid=False, isActive=False, current=False, isTemporary=False,
                   selectedPerkIds=[8992,8226,8234,8236,0,0,5008,5008,5011])
        personal = dict(old, id=18, name="Личная", current=True)
        pages = [personal, old]
        writes = []
        def call(path, method="GET", body=None):
            if method != "GET":
                writes.append((path, method))
                if path.endswith("/17"):
                    pages[1] = dict(body, isValid=True, isEditable=True)
                return
            return {"/lol-perks/v1/pages":pages, "/lol-perks/v1/currentpage":pages[1],
                    "/lol-patch/v1/game-version":"16.23.1234567+branch.releases-16-23.code.public.content.release"
                    }.get(path, flow)
        self.client.call.side_effect = call
        adapter = LCU()
        adapter.call = call
        self.client.set_runes.side_effect = adapter.set_runes
        report = self.apply(["runes","spells","items"])
        self.assertEqual(report["results"], ["Заклинания применены", "Руны применены", "Набор предметов добавлен"])
        self.assertEqual(writes, [("/lol-perks/v1/pages/17","PUT"),("/lol-perks/v1/currentpage","PUT")])
        self.assertEqual(pages[1]["selectedPerkIds"], self.build["runes"] + self.build["shards"])
        status = guard.inspect(self.client, self.companion.build_key)
        self.assertIsNone(status["before"])
        self.assertEqual(status["state"], "ok")
        self.assertEqual(guard.saved["incomplete"]["ids"], old["selectedPerkIds"])
        self.apply(["runes"], restore="before")
        self.assertEqual(len(writes), 2)

    def test_unknown_or_active_invalid_page_is_not_overwritten(self):
        with TemporaryDirectory() as temp:
            guard = RuneGuard(Path(temp))
            self.client.me.return_value = dict(puuid="user")
            base = dict(id=17, name="LoL Helper: Jhin", primaryStyleId=8200, subStyleId=8000,
                        isEditable=True, isValid=False, current=False, isActive=False, isTemporary=False,
                        selectedPerkIds=[8992,8226,8234,8236,0,0,5008,5008,5011])
            for change in (dict(current=True), dict(isActive=True), dict(isValid=True), dict(isTemporary=True),
                           dict(selectedPerkIds=[123456]*9), dict(selectedPerkIds=[0]*9)):
                self.client.call.return_value = [dict(base, **change)]
                self.assertFalse(guard.capture(self.client, self.companion.build_key))

    def test_unlocked_or_new_draft_never_writes(self):
        session = self.client.champ_select.return_value
        session["actions"][0][0]["completed"] = False
        self.apply(["spells","items","runes"])
        session["actions"][0][0]["completed"] = True
        session["gameId"] = 38
        self.apply(["spells","items","runes"])
        self.client.set_runes.assert_not_called()
        self.client.set_spells.assert_not_called()
        self.client.set_items.assert_not_called()

    def test_copy_recovers_nine_ids_without_reapplying_on_change(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        guard = self.companion.rune_guard = RuneGuard(Path(temp.name))
        self.client.me.return_value = dict(puuid="user")
        flow = self.client.call.return_value
        old = dict(name="LoL Helper: Jhin", primaryStyleId=8000, subStyleId=8300, isEditable=True,
                   selectedPerkIds=[8021,8009,9103,8017,8321,8316,5008,5008,5011])
        self.client.call.side_effect = lambda path: {"/lol-perks/v1/pages":[old],
                    "/lol-perks/v1/currentpage":dict(old,name="Другой набор")}.get(path, flow)
        self.apply(["runes"])
        for _ in range(2):
            status = guard.inspect(self.client, self.companion.build_key)
            self.assertEqual(status["state"], "changed")
            self.assertEqual(status["before"]["ids"], old["selectedPerkIds"])
        self.client.set_runes.assert_called_once()
        self.companion.rune_guard = RuneGuard(Path(temp.name))
        self.apply(["runes"], restore="before")
        self.assertEqual(self.client.set_runes.call_args.args[0], "Jhin")
        self.assertEqual(self.client.set_runes.call_args.args[-1], [5008,5008,5011])
        self.client.me.return_value = dict(puuid="other")
        self.apply(["runes"], restore="before")
        self.assertEqual(self.client.set_runes.call_count, 2)


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ux.ConnectionUXTests.setUpClass()
        cls.app = ux.ConnectionUXTests.app

    setUp = ux.ConnectionUXTests.setUp
    call = ux.ConnectionUXTests.call

    def show_riot_draft(self, *, locked):
        # Настоящий обработчик импорта, клиент LoL заменён тестовым.
        reliability.ReliabilityTests.setUp(self)
        w = self.window
        w.companion.export.side_effect = self.companion.export
        key = self.companion.build_key
        self.client.recommended_pages.return_value = [reliability.recommended_page()]
        reserve, version = reliability.load_riot_build(self.catalog, self.client, *key[:3])
        self.companion.remember_game_patch((self.client.port, self.client.token), version)
        self.companion.build = None
        self.companion.riot_build = reserve
        w.snapshot = dict(phase="draft", locked=locked, queueId=420, draftKey=list(key),
                          flowGeneration=1, gamePatch=version, draft={"gameId": key[3]},
                          buildOptions=self.companion.visible_builds())
        w.paint_snapshot()
        self.call("click", control="draft_build_tab")
        self.assertTrue(self.call("read", model="build")["data"]["riotFallback"])

    def test_manual_riot_runes_leave_late_items_for_one_auto_import(self):
        self.show_riot_draft(locked=False)
        w = self.window
        for part in ("runes", "items"):
            self.call("set", control="import_auto_" + part, value=True)
        blocked = w.automation.dispatch({"method": "click", "control": "import_build"})
        self.assertEqual(blocked["error"]["code"], "control_disabled")
        w.snapshot["locked"] = True
        w.paint_snapshot()
        w.security_mode.setCurrentIndex(w.security_mode.findData("control"))
        denied = w.automation.dispatch({"method": "click", "control": "import_build", "allowHidden": True})
        self.assertEqual(denied["error"]["code"], "permission_denied")
        self.assertEqual(self.call("read", model="autoImport")["data"]["handled"], [])
        w.companion.export.assert_not_called()

        w.security_mode.setCurrentIndex(w.security_mode.findData("full"))
        self.call("click", control="import_build")
        w.export_job.result(timeout=2)
        self.assertEqual(self.call("read", model="autoImport")["data"]["handled"], ["runes"])
        self.client.set_items.assert_not_called()

        self.companion.build = {"pick": self.build}
        complete = dict(w.snapshot, buildOptions=self.companion.visible_builds())
        with (patch.object(w.executor, "submit", side_effect=lambda *a, **kw: Future()),
              patch("desktop.auto_import.monotonic", return_value=10) as now):
            w.poll()
            w.job.set_result(complete)
            w.poll()
            self.assertEqual(self.call("read", model="build")["data"]["items"], self.build["items"])
            self.assertIsNone(w.export_job)
            now.return_value = 12
            w.job.set_result(complete)
            w.poll()
            w.export_job.result(timeout=2)
            w.poll()
            now.return_value = 15
            w.job.set_result(complete)
            w.poll()
        self.assertIsNone(w.export_job)
        self.assertEqual(self.call("read", model="autoImport")["data"]["handled"], ["items", "runes"])
        self.assertEqual(w.companion.export.call_count, 2)
        self.client.set_runes.assert_called_once()
        self.client.set_items.assert_called_once()
        self.client.set_spells.assert_not_called()

    def test_late_game_build_replaces_riot_unless_items_already_imported(self):
        self.show_riot_draft(locked=True)
        w = self.window
        w.snapshot.update(phase="game", draft=None)
        w.paint_snapshot()
        self.assertFalse(self.call("read", model="build")["data"]["items"])
        self.companion.build = {"pick": self.build}
        w.snapshot["buildOptions"] = self.companion.visible_builds()
        w.paint_snapshot()
        self.assertEqual(self.call("read", model="build")["data"]["items"], self.build["items"])
        self.assertEqual(w.live_feed.build["items"], self.build["items"])
        saved = dict(w.shown_build, revision="saved", items=[{"id": 3152, "name": "Ракетный ремень"}])
        w.applied_build = (w.flow_generation, w.draft_key, saved)
        w.paint_snapshot()
        self.assertEqual(self.call("read", model="build")["data"]["items"], saved["items"])
        self.assertEqual(w.live_feed.build["items"], saved["items"])
        w.companion.export.assert_not_called()

    def check_partial_manual_import(self, partial, action, label, pending):
        self.show_riot_draft(locked=True)
        w = self.window
        w.security_mode.setCurrentIndex(w.security_mode.findData("full"))
        for part in ("runes", "items"):
            self.call("set", control="import_auto_" + part, value=True)
        self.companion.special_builds = {"personal": dict(self.build, title="Моя сборка", **partial)}
        w.snapshot["buildOptions"] = self.companion.visible_builds()
        w.paint_snapshot()
        self.call("select", control="other_build", value="personal")
        self.assertEqual(w.import_button.text(), label)
        self.call("click", control="import_build")
        result = w.export_job.result(timeout=2)
        self.assertEqual(list(result["compatibility"]["parts"]), [action])
        self.assertEqual(self.call("read", model="autoImport")["data"]["handled"], [action])
        getattr(self.client, "set_" + action).assert_called_once()
        getattr(self.client, "set_" + pending).assert_not_called()
        self.companion.build = {"pick": self.build}
        with patch.object(w.executor, "submit", return_value=Future()):
            w.poll()
        w.snapshot["buildOptions"] = self.companion.visible_builds()
        w.paint_snapshot()
        self.call("click", control="choose_popular")
        self.assertEqual(w.auto_import.ready(10), ())
        self.assertEqual(w.auto_import.ready(12), (pending,))

    def test_personal_no_shards_keeps_runes_available_for_later_auto_import(self):
        self.check_partial_manual_import(dict(canImportRunes=False, shards=[]), "items",
                                         "Импортировать предметы", "runes")

    def test_personal_invalid_items_keep_items_available_for_later_auto_import(self):
        self.check_partial_manual_import(dict(sets=[("Сборка", [("Основа", [999999])])]), "runes",
                                         "Импортировать руны", "items")

    def test_specialist_selection_survives_arrival_of_popular_build(self):
        self.show_riot_draft(locked=True)
        w = self.window
        self.companion.special_builds = {"otp:1": dict(self.build, title="Мейнеры · 1", source="Мейнеры")}
        w.companion.recommendation_state.side_effect = self.companion.recommendation_state
        w.snapshot["buildOptions"] = self.companion.visible_builds()
        w.paint_snapshot()
        self.assertIn("Мейнеры", w.item_heading.text())
        state = self.call("read", model="recommendations")["data"]
        self.assertEqual(state["itemOptions"], ["otp:1"])
        self.assertTrue(state["active"])
        self.call("select", control="otp_build", value="otp:1")
        self.assertFalse(self.call("read", model="recommendations")["data"]["active"])
        selected = self.call("read", model="build")["data"]
        self.assertEqual(selected["items"], self.build["items"])
        self.companion.build = {"pick": self.build}
        w.snapshot["buildOptions"] = self.companion.visible_builds()
        w.paint_snapshot()
        self.assertEqual(self.call("read", model="build")["data"], selected)
        self.call("click", control="choose_popular")
        self.assertEqual(self.call("read", model="build")["data"]["source"], self.build["source"])
        self.assertFalse(w.automation.dispatch(dict(method="select", control="otp_build", value="otp:2"))["ok"])
        w.companion.export.assert_not_called()

    def test_toggles_and_no_retries_on_different_variant(self):
        self.call("click", control="menu_settings")
        self.assertFalse(any(self.call("read",model="autoImport")["data"]["enabled"].values()))
        self.call("set",control="import_auto_items",value=True)
        w = self.window
        w.snapshot = dict(phase="draft", draftKey=["Sett","TOP",875,23], queueId=420, locked=True)
        w.shown_build = dict(revision="v", patch="16.24", compatibility={"parts":{"items":{"ok": True}}})
        self.assertFalse(w.auto_import.ready(1))
        self.assertFalse(w.auto_import.ready(3))
        self.assertEqual(self.call("read", model="autoImport")["data"]["handled"], [])
        w.snapshot["gamePatch"] = "16.23"
        self.assertFalse(w.auto_import.ready(4))
        self.assertFalse(w.auto_import.ready(6))
        w.snapshot["gamePatch"] = "16.24"
        self.assertFalse(w.auto_import.ready(7))
        self.assertEqual(self.call("read", model="autoImport")["data"]["gamePatch"], "16.24")
        self.assertEqual(w.auto_import.ready(9), ("items",))
        w.auto_import.record(["items"])
        w.shown_build["revision"] = "x"
        self.assertFalse(w.auto_import.ready(9.5))
        self.assertFalse(w.auto_import.ready(10))
        w.snapshot["draftKey"][-1] = 24
        self.assertFalse(w.auto_import.ready(11))
        self.assertEqual(w.auto_import.ready(14), ("items",))
        w.snapshot["draftInterrupted"] = True
        self.assertFalse(w.auto_import.ready(20))

    def test_shop_priority_is_scoped_to_last_items_attempt_in_current_draft(self):
        self.show_riot_draft(locked=True)
        w = self.window
        runes_only = w.snapshot["buildOptions"]
        self.companion.build = {"pick": self.build}
        normal = self.companion.visible_builds()
        w.snapshot["buildOptions"] = normal
        w.paint_snapshot()
        priority = dict(status="prepared", title="LoL Helper: Виктор", championKey="Viktor",
                        priority=True, sortrank=2147483647, selected=None)

        def read():
            return self.call("read", model="autoImport")["data"]

        with (patch.object(w.executor, "submit_priority", side_effect=lambda *a, **kw: Future()) as submit,
              patch.object(w.executor, "submit", return_value=Future())):
            w.security_mode.setCurrentIndex(w.security_mode.findData("control"))
            denied = w.automation.dispatch(dict(method="click", control="import_build", allowHidden=True))
            self.assertEqual(denied["error"]["code"], "permission_denied")
            self.assertIsNone(read()["shopPriority"])
            submit.assert_not_called()
            w.security_mode.setCurrentIndex(w.security_mode.findData("full"))
            self.call("click", control="import_build")
            self.assertIn("items", submit.call_args.kwargs["manual_parts"])
            w.export_job.set_result(dict(itemsSaved=True, shopPriority=priority, results=["Сохранено"]))
            w.poll()
            self.assertEqual(read()["shopPriority"], priority)
            self.assertIsNone(read()["shopPriority"]["selected"])

            w.snapshot["buildOptions"] = runes_only
            w.paint_snapshot()
            self.call("click", control="import_build")
            self.assertEqual(tuple(submit.call_args.kwargs["manual_parts"]), ("runes",))
            w.export_job.set_result(dict(results=["Руны применены"]))
            w.poll()
            self.assertEqual(read()["shopPriority"], priority)

            w.snapshot["buildOptions"] = normal
            w.paint_snapshot()
            self.call("click", control="import_build")
            self.assertTrue(read()["pending"])
            self.assertIsNone(read()["shopPriority"])
            conflict = dict(status="conflict", selected=None)
            w.export_job.set_result(dict(itemsSaved=True, shopPriority=conflict, results=["Конфликт"]))
            w.poll()
            self.assertEqual(read()["shopPriority"], conflict)
            w.snapshot["flowGeneration"] += 1
            w.paint_snapshot()
            self.assertIsNone(read()["shopPriority"])

            self.call("click", control="import_build")
            w.snapshot["draftKey"][-1] += 1
            w.paint_snapshot()
            w.export_job.set_result(dict(itemsSaved=True, shopPriority=priority, results=["Сохранено"]))
            w.poll()
            self.assertIsNone(read()["shopPriority"])

    def test_draft_poll_queues_only_selected_parts_and_retains_imported_build(self):
        self.call("click", control="menu_settings")
        for name in ("items", "spells"):
            self.call("set", control="import_auto_"+name, value=True)
        w = self.window
        build = ux.checks.DesktopAuditTests.personal_build(self)["personal"]
        build.update(revision="shown", spellNames=["Скачок", "Телепорт"], spellIds=[4,12],
                     compatibility={"parts":{key:{"ok":True} for key in ("items", "runes", "spells")}})
        draft = ["Viktor", "MIDDLE", 112, 15]
        w.snapshot = dict(phase="draft", locked=True, queueId=420, draftKey=draft, flowGeneration=1, gamePatch="16.23",
                          buildOptions={"pick":build}, draft={"gameId":15})
        w.paint_snapshot()
        w.set_draft_tab("build")
        self.app.processEvents()
        self.assertTrue(w.auto_import.bar.isVisible())
        job = Future()
        with patch.object(w.executor, "submit_priority", return_value=job) as submit:
            w.auto_import.ready(0)
            w.poll()
            self.assertEqual(submit.call_args.kwargs["selected_parts"], ("spells", "items"))
            self.assertEqual(submit.call_args.kwargs["revision"], "shown")
            priority = dict(status="prepared", championKey="Viktor", title="LoL Helper: Виктор",
                            priority=True, sortrank=2147483647, selected=None)
            job.set_result(dict(itemsSaved=True, shopPriority=priority, results=["Сохранено"]))
            with patch.object(w.executor,"submit",return_value=Future()):
                w.poll()
            submit.assert_called_once()
        self.assertEqual(self.call("read", model="autoImport")["data"]["shopPriority"], priority)
        w.snapshot["buildOptions"]["pick"] = dict(build, revision="other")
        w.paint_snapshot()
        w.snapshot.update(phase="game", draft=None)
        w.paint_snapshot()
        self.assertIsNone(self.call("read", model="autoImport")["data"]["shopPriority"])
        self.assertEqual(w.match_build["revision"], "shown")

    def test_match_panel_requires_focus_and_clears_after_switch(self):
        self.assertFalse(self.window.automation.dispatch(dict(method="match_panel",action="history"))["ok"])
        ctrl = self.window.overlays
        raw = {"gameData":{"gameTime":600}}
        cards = dict(metrics=dict(title="Темп", lines=[], visual={"cs":"71"}))
        ctrl.preferences_model.guide.setCurrentIndex(0)
        ctrl.tools.observe((1, 77), 420, raw, cards, ctrl.preferences_model, {"10":{"median":62, "count":8}})
        self.assertEqual(len(ctrl.tools.log), 1)
        ctrl.match_active = True
        ctrl.timer.start(75)
        area = {"x": 0, "y": 0, "width": 1920, "height": 1080}
        with patch.object(overlays,"foreground_game",return_value=area), patch.object(overlays.native,"IS_WIN",False):
            self.call("match_panel",action="history")
            self.assertTrue(ctrl.detail.isVisible())
            self.assertIn("71 CS", ctrl.detail_content["lines"][0])
        with patch.object(overlays,"foreground_game",return_value=None):
            ctrl.sync()
        self.assertFalse(ctrl.detail.isVisible())
        self.assertIsNone(ctrl.requested_view)

    def test_conflicts_and_undo(self):
        self.call("click",control="menu_overlays")
        self.call("select",control="overlay_pin_key",value=118)
        self.call("select",control="overlay_display",value="3440x1440")
        self.call("overlay_position",overlay="purchase",x=.99,y=.99)
        model = self.call("read",model="overlays")["data"]["settings"]
        self.assertEqual(model["conflicts"],[118])
        self.assertIn("Карта",str(model["layout"]["issues"]))
        self.call("click",control="overlay_undo")
        self.assertIsNone(self.call("read",model="overlays")["data"]["positions"]["purchase"])
        self.assertFalse(self.window.automation.dispatch(dict(method="click",control="overlay_undo"))["ok"])

    def test_coach_filters_goal_progress_and_account_switch(self):
        self.call("click",control="menu_coach")
        self.assertFalse(self.window.automation.dispatch(dict(method="click",control="coach_start"))["ok"])
        page = self.window.coach
        now = int(time.time()*1000)-60_000
        data = rows(now)
        page.populate({"matches":data}, "user")
        self.call("select",control="coach_moment",value="На линии")
        self.assertEqual(self.call("read",model="coach")["data"]["highlight"]["field"],"lane")
        self.call("select",control="coach_goal",value="safe")
        self.call("click",control="coach_start")
        games = [dict(data[0], id="EUW1_"+str(100+i), playedAt=now+120_000+i) for i in range(8)]
        games[0]["remake"] = True
        games[1]["queue"] = 440
        games[2]["review"] = {}
        page.populate({"matches":games+data}, "user")
        self.assertEqual(len(page.model["goal"]["games"]), 5)
        page.populate({"matches":data}, "other")
        self.assertFalse(page.model["goal"])
