"""Защита локального управления на изолированных виджетах, профилях и заглушках."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import time
import unittest
from unittest.mock import Mock, patch

import test_connection_ux as ux
from test_coach_import import rows
from test_match_privacy import old_profile
from desktop import automation
from desktop.home_data import RankHistory
from desktop.local_access import LocalAccess, RequestBudget, MAX_PER_SECOND
from desktop.profile_memory import Privacy, ProfileMemory, read_copy, write_copy
from desktop.rune_guard import RuneGuard
from desktop.worker import Companion
from PySide6.QtCore import QSettings


class CacheSecurityTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.privacy = Privacy(self.settings)
        self.memory = ProfileMemory(self.root / "profile.json", privacy=self.privacy)

    def test_cache_schema_applies_to_read_and_write_and_preserves_coach(self):
        row = rows(int(time() * 1000))[0]
        value = dict(old_profile(), matches=[row])
        value["profile"]["password"] = value["matches"][0]["session"] = "СКРЫТО"
        value["matches"][0]["review"]["points"]["10"]["token"] = "СКРЫТО"
        value["matches"][0]["review"]["moments"][0]["secret"] = "СКРЫТО"
        self.memory.path.write_text(json.dumps(dict(version=1, data=value, savedAt=int(time()))), encoding="utf-8")
        first = self.memory.load()
        self.assertNotIn("СКРЫТО", str(first))
        self.assertEqual(first["matches"][0]["review"]["points"]["10"]["cs"], 70)
        self.memory.save(value)
        self.assertNotIn("СКРЫТО", self.memory.path.read_text(encoding="utf-8"))
        self.assertEqual(first["matches"], self.memory.load()["matches"])
        value["matches"][0]["review"]["series"][0]["sec"] = 999999999
        self.memory.save(value)
        self.assertNotIn("review", self.memory.load()["matches"][0])
        self.assertFalse(self.memory.allows_cached(dict(savedAt=int(time()) + 600)))

    def test_limits_checked_before_replacing_good_copy(self):
        path = self.memory.path
        write_copy(path, [1], 3)
        self.assertEqual(read_copy(path, 3), [1])
        self.assertIsNone(read_copy(path, 2))
        with self.assertRaises(ValueError):
            write_copy(path, [12], 3)
        self.assertEqual(read_copy(path, 3), [1])
        self.memory.save(old_profile())
        known = path.read_bytes()
        self.memory.save(dict(old_profile(), month={"month": 30}))
        self.assertEqual(path.read_bytes(), known)

    def test_expired_and_shared_copies_do_not_return_after_reenable(self):
        self.memory.save(old_profile())
        self.assertIsNotNone(self.memory.load())
        known = self.memory.path.read_bytes()
        stamp = time() - 8 * 86400
        os.utime(self.memory.path, (stamp, stamp))
        self.privacy.change(self.settings, 7)
        self.assertIsNone(self.memory.load())
        self.privacy.change(self.settings, 0)
        self.memory.save(dict(old_profile(), profile={"riot": "Другой#EUW"}))
        self.assertEqual(self.memory.path.read_bytes(), known)
        self.assertEqual(Privacy(self.settings).days, 0)
        self.privacy.change(self.settings, 30)
        self.assertIsNone(ProfileMemory(self.memory.path, privacy=Privacy(self.settings)).load())

    def test_shared_worker_forgets_cached_profile_and_skips_account_files(self):
        self.memory.save(old_profile())
        with (patch("desktop.worker.read_catalog", return_value={}),
              patch.object(Companion, "update_catalog", return_value={})):
            worker = Companion(Mock(port=None), profile_memory=self.memory)
            self.addCleanup(worker.close)
            worker.catalog_job.result(timeout=2)
        self.assertTrue(worker.profile_cached)
        self.privacy.change(self.settings, 0)
        worker.update_latest_match(5, True)
        self.assertFalse(worker.profile_cached)
        self.assertIsNone(worker.home_profile)
        self.assertIsNone(worker.latest_match)
        from datetime import datetime
        history = RankHistory(self.root / "ranking", self.root / "legacy")
        history.privacy = self.privacy
        now = datetime.now()
        ranks = {"solo": dict(tier="GOLD", div="I", state="ranked", lp=10)}
        points = history.record("account", ranks, now, now)
        self.assertTrue(points["solo"])
        self.assertFalse(history.directory.exists())
        client = Mock()
        client.me.return_value = dict(puuid="account")
        client.call.return_value = []
        guard = RuneGuard(self.root / "runes", privacy=self.privacy)
        key = ("Sett", "TOP", 875, 20)
        self.assertTrue(guard.capture(client, key))
        self.assertEqual(guard.open(client, key)["key"], list(key))
        self.assertFalse(guard.root.exists())

    def test_access_defaults_refuse_stored_full_and_corrupt_modes(self):
        with patch("desktop.local_access.elevated", return_value=False):
            self.assertEqual(LocalAccess(self.settings).mode, "control")
            for value in ("bad", "full"):
                self.settings.setValue("privacy/apiMode", value)
                self.assertEqual(LocalAccess(self.settings).mode, "read")
        self.settings.setValue("privacy/offlineDays", "not-a-number")
        self.assertEqual(Privacy(self.settings).days, 0)

    def test_rate_limit_recovers_and_duplicate_fields_fail(self):
        with patch("desktop.local_access.monotonic", return_value=0) as clock:
            budget = RequestBudget()
            self.assertTrue(all(budget.accept() for _ in range(2 * MAX_PER_SECOND)))
            self.assertFalse(budget.accept())
            clock.return_value = 1
            self.assertTrue(budget.accept())
        with self.assertRaises(ValueError):
            automation.unique_keys([("method", "read"), ("method", "set")])


class AccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ux.ConnectionUXTests.setUpClass()
        cls.app = ux.ConnectionUXTests.app

    call = ux.ConnectionUXTests.call

    def setUp(self):
        ux.ConnectionUXTests.setUp(self)
        self.local_mode("control")
        self.call("click", control="menu_settings")
        self.call("click", control="settings_privacy")

    def local_mode(self, mode):
        combo = self.window.security_mode
        combo.setCurrentIndex(combo.findData(mode))

    def denied(self, method, **request):
        response = self.window.automation.dispatch(dict(method=method, **request))
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "permission_denied")

    def test_read_control_full_and_revocation(self):
        self.assertTrue(self.window.security_mode.isVisible())
        data = self.call("read", model="security")["data"]
        self.assertEqual(data["mode"], "control")
        self.assertFalse(data["sensitive"])
        self.call("set", control="assistant_volume", value=42, allowHidden=True)
        for key in ("update_action", "open_site", "import_build", "restore_runes_before", "choose_winrate"):
            self.denied("click", control=key, allowHidden=True)
        self.denied("set", control="import_auto_runes", value=True, allowHidden=True)
        self.denied("select", control="security_mode", value="full", allowHidden=True)
        self.denied("set", control="security_mode", index=3)
        self.local_mode("full")
        self.assertFalse(LocalAccess(self.window.settings).full)
        self.call("set", control="import_auto_runes", value=True, allowHidden=True)
        self.assertTrue(self.call("read", model="autoImport")["data"]["enabled"]["runes"])
        self.call("select", control="security_mode", value="read")
        self.assertEqual(self.call("read", model="security")["data"]["mode"], "read")
        self.assertEqual(self.call("read", control="import_auto_runes")["data"]["actions"], ["read"])
        self.call("window", operation="read")
        self.denied("window", operation="minimize")
        self.denied("match_panel", action="hide")
        self.denied("set", control="assistant_volume", value=17, allowHidden=True)
        self.denied("set", control="security_mode", value="control")
        self.assertEqual(self.window.assistant_page.volume.value(), 42)
        self.local_mode("control")
        self.call("select", control="security_mode", value="off")
        self.denied("state")
        self.denied("read", model="history")
        self.assertFalse(self.window.automation.start())
        self.assertEqual(LocalAccess(self.window.settings).mode, "off")

    def test_elevated_prohibits_sensitive_actions_even_after_explicit_choice(self):
        self.window.local_access.elevated = True
        self.local_mode("full")
        self.assertFalse(self.call("read", model="security")["data"]["sensitive"])
        self.denied("click", control="update_action", allowHidden=True)
        self.denied("set", control="import_auto_items", value=True, allowHidden=True)
        self.assertFalse(self.call("read", model="autoImport")["data"]["enabled"]["items"])

    def test_shared_mode_removes_last_profile_from_screen_and_api(self):
        w = self.window
        data = old_profile()
        data["matches"] = rows(int(time()*1000))
        data["savedAt"] = int(time())
        w.companion.home_profile = data
        w.snapshot = dict(phase="offline", home=True, homeProfile=data, latestMatch=data["matches"][0],
                          connection=dict(state="offline", profileCached=True, profileAvailable=True, history="cached"))
        w.paint_snapshot()
        self.assertEqual(self.call("read", model="history")["data"]["loaded"], 12)
        self.call("select", control="privacy_retention", value=0)
        self.assertEqual(self.call("read", model="security")["data"]["offlineDays"], 0)
        self.assertEqual(self.call("read", model="history")["data"]["loaded"], 0)
        self.assertFalse(self.call("read", model="connection")["data"]["profileCached"])
        self.assertIsNone(self.call("read", model="coach")["data"]["match"])
        self.assertNotIn("Demo#EUW", str(self.call("state")))
        self.denied("select", control="privacy_retention", value=90)
        w.coach.populate(data, "account")
        w.coach.start_goal()
        self.assertTrue(w.coach.model["goal"])
        self.assertFalse(w.settings.contains(w.coach.goal_key()))

    def test_consent_belongs_to_one_saved_origin_and_only_ui_can_grant(self):
        w = self.window
        self.local_mode("full")
        self.call("click", control="settings_advanced")
        w.snapshot.update(matchId="EUW1_42", postGameReady=True)
        w.auto_open_review = True
        with patch.object(ux.checks.qt.QDesktopServices, "openUrl", return_value=True) as browser:
            self.call("set", control="site", value="https://example.org")
            self.call("click", control="save_settings")
            self.denied("set", control="site_auto_review", value=True)
            self.denied("click", control="site_auto_review")
            self.assertFalse(w.automation.dispatch(dict(method="select", control="site_auto_review", value=True))["ok"])
            w.open_pending_review()
            browser.assert_not_called()
            w.site_auto_review.click()
            self.assertTrue(self.call("read", model="security")["data"]["autoReview"])
            w.open_pending_review()
            w.open_pending_review()
            browser.assert_called_once()
            self.assertEqual(browser.call_args.args[0].toString(), "https://example.org/matches/EUW1_42")
            w.snapshot["matchId"] = "EUW1_43"
            self.call("set", control="site", value="https://example.net:8443")
            self.call("click", control="save_settings")
            self.assertFalse(w.site_auto_review.isChecked())
            w.open_pending_review()
            browser.assert_called_once()
            w.open_site()
            self.assertEqual(browser.call_args.args[0].toString(), "https://example.net:8443/")
            w.site_auto_review.click()
            self.call("set", control="site_auto_review", value=False)
            w.open_pending_review()
            self.assertEqual(browser.call_count, 2)

    def test_untrusted_urls_and_invalid_review_ids_do_not_open(self):
        w = self.window
        for site in ("https://example.org/#", "https://example.org?", "https://example.org\n/abc",
                     "https://example.org/a", "https://user@example.org", "http://example.org"):
            with self.assertRaises(ValueError):
                w.validated_site(site)
        w.settings.setValue("site", "https://example.org")
        with patch.object(ux.checks.qt.QDesktopServices, "openUrl", return_value=True) as browser:
            w.open_match_review("bad/match")
            w.shown_build = dict(sourceUrl="https://example.org/wiki/LoL")
            w.open_build_source()
            browser.assert_not_called()
            w.shown_build = dict(sourceUrl="https://lol.fandom.com/wiki/Example")
            w.open_build_source()
            browser.assert_called_once()

    def test_diagnostics_omit_identity_and_local_paths(self):
        w = self.window
        w.snapshot.update(matchId="EUW1_1111111", homeProfile=old_profile())
        w.notice.setText("ПЕРСОНАЛЬНОЕ")
        w.updates_page.status.setText("МАРКЕР")
        result = self.call("read", model="diagnostics")
        self.assertIn("appVersion", result["data"])
        for marker in ("Demo#EUW", "EUW1_", "ПЕРСОНАЛЬНОЕ", "МАРКЕР", "executable", "Endpoint"):
            self.assertNotIn(marker, str(result))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "diagnostics.json"
            with (patch.object(sys, "argv", ["automation.py", "diagnostics", "--pid", "123", "--output", str(path)]),
                  patch.object(automation, "request", return_value={"ok": True, "result": result}),
                  patch("builtins.print")):
                self.assertEqual(automation.main(require_pid=True), 0)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["result"], result["data"])
