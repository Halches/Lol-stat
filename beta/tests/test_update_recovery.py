"""Проверки потери связи с игрой и очистки завершённых установок на временных файлах."""
from concurrent.futures import Future
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import test_desktop_audit as desktop
from desktop import update_service as service
import worker


class RestartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        desktop.DesktopAuditTests.setUpClass()

    def test_normal_game_draft_and_lost_client(self):
        client = Mock(port=7612, token="test")
        client.region.return_value = "EUW"
        with patch.object(worker.Companion, "update_catalog", side_effect=lambda data: data):
            app = worker.Companion(client)
        self.addCleanup(app.close)
        with patch.object(worker.time, "monotonic", return_value=160) as clock:
            for phase in ("InProgress", "ChampSelect"):
                for queue in (400, 430, 490):
                    session = dict(phase=phase, gameData=dict(queue=dict(id=queue), gameId=22))
                    client.call.return_value = session
                    app.read_status(100)
                    self.assertFalse(app.restart_allowed())
                    client.call.return_value = None
                    app.read_status(101)
                    clock.return_value = 110
                    with patch.object(worker, "game_process_running", return_value=False):
                        self.assertFalse(app.restart_allowed())
                    clock.return_value = 160
                    with patch.object(worker, "game_process_running", side_effect=[True, None, OSError(), False]):
                        self.assertFalse(app.restart_allowed())
                        self.assertFalse(app.restart_allowed())
                        self.assertFalse(app.restart_allowed())
                        self.assertTrue(app.restart_allowed())
                    client.call.return_value = dict(phase="Lobby")
                    app.read_status(161)
                    with patch.object(worker, "game_process_running", return_value=False):
                        self.assertTrue(app.restart_allowed())

    def test_both_restart_checks_and_api_after_poll_error(self):
        window = desktop.DesktopAuditTests.window(self)
        page = window.updates_page
        window.companion.restart_allowed.return_value = True
        page.downloaded = {"version": "тест"}
        window.snapshot = dict(home=False, phase="game")
        window.job = Future()
        window.job.set_exception(OSError("обрыв"))
        with patch.object(window.executor, "submit", return_value=None):
            window.poll()
        page.refresh_action()
        self.assertFalse(page.action.isEnabled())
        with patch.object(page, "start") as start:
            page.activate()
            start.assert_not_called()
        def model():
            reply = window.automation.dispatch(dict(method="read", model="updates"))
            self.assertTrue(reply["ok"], reply)
            return reply["result"]["data"]
        self.assertFalse(model()["restartAllowed"])
        self.assertTrue(model()["downloaded"])
        self.assertEqual(model()["cleanup"]["status"], "idle")
        window.snapshot = dict(home=True, phase="Lobby")
        page.refresh_action()
        self.assertTrue(page.action.isEnabled())
        self.assertTrue(model()["restartAllowed"])
        with patch.object(page, "start") as start:
            page.activate()
            start.assert_called_once_with("install", service.launch_installer, page.downloaded)
        with TemporaryDirectory() as tmp:
            page.operation = "install"
            page.job = Future()
            page.job.set_result(Path(tmp))
            window.companion.restart_allowed.return_value = False
            page.finish()
            self.assertTrue((Path(tmp) / "cancel").exists())
            self.assertFalse(page.action.isEnabled())


class CacheTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = base / "cache"
        self.target = base / "LoLHelper.exe"
        self.target.write_bytes(b"MZnew")
        for handle in (patch.object(service, "update_root", return_value=self.root),
                       patch.object(service.sys, "executable", str(self.target))):
            handle.start()
            self.addCleanup(handle.stop)

    def transaction(self, digit, *, complete=True):
        folder = self.root / (digit*32) / ("install-" + "b"*32)
        folder.mkdir(parents=True)
        for name in ("installer.exe", "previous.exe"):
            (folder / name).write_bytes(b"MZold")
        for path in (folder, folder.parent):
            (path / "new.exe").write_bytes(self.target.read_bytes())
        manifest = dict(version=service.VERSION, target=str(self.target), candidate=str(folder / "new.exe"),
                        digest=service.file_digest(self.target), folder=str(folder), completionRequired=True,
                        previous=service.file_digest(folder / "previous.exe"))
        (folder / "transaction.json").write_text(json.dumps(manifest))
        receipt = folder / "started"
        receipt.write_text(json.dumps({"version": service.VERSION, "pid": 123}))
        os.utime(receipt, (int(digit)*1000, int(digit)*1000))
        if complete:
            (folder / "complete").touch()
        return folder

    def test_only_verified_completed_files_and_one_backup(self):
        old, last = self.transaction("1"), self.transaction("2")
        pending = self.transaction("3", complete=False)
        failed = self.transaction("4")
        (failed / "error.txt").touch()
        unexpected = old / "notes.txt"
        unexpected.write_text("user")
        unrelated = last / "installer.exe"
        unrelated.write_bytes(b"other")
        result = service.cleanup_updates()
        self.assertEqual(result, {"status":"done", "removed":6, "skipped":1, "bytes":30})
        self.assertTrue((last / "previous.exe").is_file())
        self.assertFalse((old / "previous.exe").exists())
        self.assertFalse((old.parent / "new.exe").exists())
        self.assertEqual(unrelated.read_bytes(), b"other")
        self.assertEqual(unexpected.read_text(), "user")
        for folder in (pending, failed):
            self.assertEqual(len(list(folder.glob("*.exe"))), 3)
            self.assertTrue((folder.parent / "new.exe").exists())
        self.assertEqual(service.cleanup_updates()["removed"], 0)
        self.assertEqual(self.target.read_bytes(), b"MZnew")

    def test_other_target_and_damaged_metadata_are_skipped(self):
        a, b = self.transaction("1"), self.transaction("2")
        (a / "transaction.json").write_text("[]")
        (b / "started").write_text("{")
        self.assertEqual(service.cleanup_updates()["removed"], 0)
        self.transaction("3")
        with patch.object(service.sys, "executable", str(self.target.with_name("Other.exe"))):
            self.assertEqual(service.cleanup_updates()["removed"], 0)
