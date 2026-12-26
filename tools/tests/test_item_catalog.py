"""Создание компактного справочника предметов из снимка Data Dragon без сети."""
import json
from pathlib import Path
import runpy
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class ItemCatalogTests(unittest.TestCase):
    def test_only_confirmed_rift_items_retain_original_map_rules(self):
        tools = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as directory, patch.object(sys, "path", [str(tools), *sys.path]):
            root = Path(directory)
            (root / "beta").mkdir()
            source = root / "tools"
            (source / "dd").mkdir(parents=True)
            script = shutil.copyfile(tools / "make_data.py", source / "make_data.py")
            (source / "dd/ver").write_text("16.24.1", encoding="utf-8")
            item = {"name": "Предмет", "gold": {"total": 1234}}
            maps = {"11": True, "12": False, "30": True}
            for name, payload in {
                "games": [], "ranks": [], "icons": {}, "lola": {}, "dd/champion": {"data": {}},
                "dd/item": {"version": "16.24.1", "data": {
                    "3157": dict(item, maps=maps), "1001": dict(item, maps={"11": False}),
                    "1002": item, "1003": dict(item, maps={"11": 1}), "1004": dict(item, maps=None),
                }},
            }.items():
                (source / (name + ".json")).write_text(json.dumps(payload), encoding="utf-8")
            runpy.run_path(str(script))
            result = json.loads((root / "beta/data.json").read_bytes())
            self.assertEqual(set(result["items"]), {"3157"})
            self.assertEqual(result["items"]["3157"]["maps"], maps)
            (source / "dd/ver").write_text("16.25.1", encoding="utf-8")
            with self.assertRaises(ValueError):
                runpy.run_path(str(script))
