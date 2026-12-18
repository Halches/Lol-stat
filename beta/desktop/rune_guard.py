"""Снимок страницы помощника. Сверка только в текущем драфте этого аккаунта."""
from hashlib import sha256
import os
from pathlib import Path
from desktop.profile_memory import read_copy, write_copy
from rune_catalog import valid_page, valid_primary_and_shards

MAX_RUNES = 16_384


def page_data(page, *, incomplete=False):
    if not isinstance(page, dict):
        return None
    ids = page.get("selectedPerkIds")
    name = page.get("name")
    primary, secondary = page.get("primaryStyleId"), page.get("subStyleId")
    if (not isinstance(name, str) or len(name) > 80 or not name.isprintable()
            or not name.startswith("LoL Helper: ") or not isinstance(ids, list)
            or len(ids) != 9 or not all(type(i) is int for i in (primary, secondary, *ids))):
        return None
    if incomplete:
        # LCU иногда оставляет два нуля вместо рун второй ветки. Сохраняем
        # такую страницу отдельно, она непригодна для восстановления.
        if (page.get("isValid") is not False or page.get("isEditable") is not True
                or any(page.get(k) is not False for k in ("isActive", "current", "isTemporary"))
                or type(page.get("id")) is not int or page["id"] <= 0 or ids[4:6] != [0, 0]
                or not valid_primary_and_shards(primary, secondary, ids[:6], ids[6:])):
            return None
    elif not valid_page(primary, secondary, ids[:6], ids[6:]):
        return None
    return dict(name=name, primary=primary, secondary=secondary, ids=list(ids))


def account_id(client):
    value = (client.me() or {}).get("puuid")
    if isinstance(value, str) and value:
        return sha256(value.encode()).hexdigest()
    return None


class RuneGuard:
    def __init__(self, directory=None, *, privacy=None):
        self.privacy = privacy
        self.root = directory or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "LoLHelper" / "runes"
        self.saved = self.path = None
        self.repair_target = None

    def open(self, client, key):
        account = account_id(client)
        if not account:
            self.saved = self.path = None
            return None
        path = self.root / (account + ".json")
        if self.path != path or not self.saved or self.saved["key"] != list(key):
            self.saved, self.path = None, path
            try:
                data = read_copy(path, MAX_RUNES, self.privacy)
                if isinstance(data, dict) and data.get("key") == list(key):
                    clean = {"key": list(key)}
                    for field in ("before", "selected"):
                        raw = data.get(field)
                        if isinstance(raw, dict):
                            clean[field] = page_data(dict(name=raw.get("name"), primaryStyleId=raw.get("primary"),
                                                         subStyleId=raw.get("secondary"), selectedPerkIds=raw.get("ids")))
                    self.saved = clean
            except (OSError, ValueError, TypeError, RecursionError):
                pass
        return self.saved

    def save(self, data):
        write_copy(self.path, data, MAX_RUNES, self.privacy)
        self.saved = data

    def capture(self, client, key):
        self.repair_target = None
        saved = self.open(client, key)
        if not self.path:
            return False
        if not saved or not (saved.get("before") or saved.get("selected")):
            pages = client.call("/lol-perks/v1/pages")
            if not isinstance(pages, list):
                return False
            mine = next((p for p in pages if isinstance(p, dict) and p.get("isEditable", p.get("isDeletable"))
                         and str(p.get("name")).startswith("LoL Helper: ")), None)
            before = page_data(mine)
            if mine and not before:
                incomplete = page_data(mine, incomplete=True)
                if not incomplete:
                    return False
                self.save(dict(key=list(key), before=None, incomplete=incomplete))
                self.repair_target = mine
            else:
                self.save(dict(key=list(key), before=before))
        return True

    def remember(self, key, variant):
        page = dict(name=("LoL Helper: " + key[0])[:25], primary=variant["prim"], secondary=variant["sec"],
                    ids=list(variant["perks"]) + list(variant["shards"]))
        self.save(dict(self.saved, selected=page))

    def inspect(self, client, key):
        saved = self.open(client, key) or {}
        expected = saved.get("selected")
        result = dict(before=saved.get("before"), selected=expected, state="idle")
        if expected:
            active = client.call("/lol-perks/v1/currentpage")
            if not isinstance(active, dict) or not isinstance(active.get("selectedPerkIds"), list):
                result.update(state="unknown")
            else:
                actual = page_data(active)
                match = (actual and actual["name"] == expected["name"]
                         and actual["primary"] == expected["primary"] and actual["secondary"] == expected["secondary"]
                         and actual["ids"][:4] == expected["ids"][:4] and actual["ids"][6:] == expected["ids"][6:]
                         and set(actual["ids"][4:6]) == set(expected["ids"][4:6]))
                result.update(state="ok" if match else "changed",
                              changedSlots=[i+1 for i, (a, b) in enumerate(zip(expected["ids"], active["selectedPerkIds"]))
                                            if a != b] if not match else [])
        return result
