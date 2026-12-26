"""Файлы изолированного магазина, без записи в рабочий каталог League."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop import shop_items
from lcu import _client_directory


class ShopTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "LeagueClientUx.exe").touch()
        self.directory = self.root / "Config/Global/Recommended"
        self.directory.mkdir(parents=True)
        self.file = self.directory / shop_items.FILENAME
        self.key = ("Ekko", "JUNGLE", 245, 55)
        self.source = dict(title="LoL Helper: Экко", uid="helper-id", associatedChampions=[245],
                           associatedMaps=[11], blocks=[dict(type="Старт", items=[dict(id="1056", count=1)])])

    def prepare(self, *, confirm=lambda: True, **kwargs):
        return shop_items.prepare(self.root, self.key, dict(self.source, **kwargs), confirm)

    def test_only_active_installation_with_unambiguous_executable(self):
        credentials = ("40502", "test-only")
        line = f'"{self.root / "LeagueClientUx.exe"}" "--app-port=40502" "--remoting-auth-token=test-only"'
        other = line.replace(str(self.root), str(self.root / "copy"))
        self.assertEqual(_client_directory(line, credentials), self.root)
        self.assertEqual(_client_directory(other.replace("40502", "40501") + "\n" + line, credentials), self.root)
        for invalid in (line + "\n" + other, other.replace("test-only", "wrong"), line.replace(
                str(self.root), "relative"), line.replace("LeagueClientUx.exe", "Another.exe")):
            self.assertIsNone(_client_directory(invalid, credentials))

    def test_priority_over_blitz_and_repeat_without_touching_other_builds(self):
        blitz = self.directory / "!!!blitz-0.json"
        rival = dict(type="custom", priority=True, sortrank=1_000_000_000, title="Blitz: Vladi (Kalista)")
        blitz.write_text(json.dumps(rival), encoding="utf8")
        personal = self.directory / "RIOT_ItemSet_11.json"
        personal.write_bytes(b'{"title":"Mine","sortrank":6}')
        before = {p: p.read_bytes() for p in (personal, blitz)}
        result = self.prepare()
        self.assertEqual(result["status"], "prepared")
        self.assertIsNone(result["selected"])
        page = json.loads(self.file.read_bytes())
        self.assertTrue(page["priority"])
        self.assertEqual(page["sortrank"], 2_147_483_647)
        self.assertGreater(page["sortrank"], rival["sortrank"])
        self.assertLess(self.file.name, blitz.name)
        self.assertEqual((page["map"], page["mode"], page["type"]), ("SR", "any", "custom"))
        self.assertEqual(page["championKey"], "Ekko")
        self.assertEqual(page["blocks"], self.source["blocks"])
        with patch("desktop.shop_items.tempfile.NamedTemporaryFile", side_effect=AssertionError):
            self.assertEqual(self.prepare(), result)
        self.assertEqual(self.prepare(title="LoL Helper: другой вариант")["status"], "prepared")
        self.assertEqual(json.loads(self.file.read_bytes())["title"], "LoL Helper: другой вариант")
        self.assertEqual(len(list(self.directory.iterdir())), 3)
        shop_items.discard(self.root)
        self.assertFalse(self.file.exists())
        self.assertEqual({p: p.read_bytes() for p in (personal, blitz)}, before)

    def test_cleanup_on_swap_new_draft_and_exit_but_not_partial_snapshot(self):
        for next_context in (dict(draft_id=55, champion=64), dict(draft_id=56, champion=245), {}):
            self.assertEqual(self.prepare()["status"], "prepared")
            for champion in (245, None, 0):
                shop_items.discard(self.root, draft_id=55, champion=champion)
                self.assertTrue(self.file.exists())
            shop_items.discard(self.root, **next_context)
            self.assertFalse(self.file.exists())

    def test_foreign_corrupt_and_edited_file_preserved(self):
        self.prepare()
        raw = self.file.read_bytes()
        for data in (b"{}", b"{", raw + b" ", raw.replace(b"1056", b"2031"), b"0" * (shop_items.MAX_BYTES + 1)):
            self.file.write_bytes(data)
            self.assertEqual(self.prepare()["status"], "conflict")
            shop_items.discard(self.root)
            self.assertEqual(self.file.read_bytes(), data)

    def test_concurrent_edit_before_write_is_retained(self):
        def manual_edit():
            self.file.write_bytes(b"changed")
            return True
        for preexisting in (False, True):
            self.file.unlink(missing_ok=True)
            if preexisting:
                self.prepare()
            self.assertEqual(self.prepare(title="Другой", confirm=manual_edit)["status"], "conflict")
            self.assertEqual(self.file.read_bytes(), b"changed")
            self.assertFalse(list(self.directory.glob("*.tmp")))

    def test_failed_replacement_clears_only_obsolete_priority(self):
        for status in ("cancelled", "unavailable"):
            self.assertEqual(self.prepare()["status"], "prepared")
            with patch("desktop.shop_items.os.replace", side_effect=PermissionError):
                outcome = self.prepare(title="Новый", confirm=lambda: status != "cancelled")
            self.assertEqual(outcome["status"], status)
            self.assertFalse(list(self.directory.iterdir()))

    def test_unsafe_destination_unknown_install_and_wrong_pick(self):
        self.assertEqual(self.prepare(associatedMaps=[12])["status"], "cancelled")
        self.assertEqual(self.prepare(associatedChampions=[123])["status"], "cancelled")
        (self.root / "LeagueClientUx.exe").unlink()
        self.assertEqual(self.prepare()["status"], "unavailable")
        self.assertFalse(self.file.exists())
        (self.root / "LeagueClientUx.exe").touch()
        personal = self.root / "private.json"
        personal.write_text("{}", encoding="ascii")
        self.file.hardlink_to(personal)
        self.assertEqual(self.prepare()["status"], "conflict")
        shop_items.discard(self.root)
        self.assertTrue(self.file.samefile(personal))
        self.assertEqual(personal.read_bytes(), b"{}")
