"""Local, line-delimited JSON bridge for the Windows companion."""
import argparse
import ctypes
import json
import os
import re
import ssl
import sys
import time
from collections import OrderedDict
from concurrent.futures import CancelledError
from copy import copy
from ctypes import wintypes
from hashlib import sha256
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path
from types import SimpleNamespace
from urllib.error import URLError
from urllib.request import Request

if not getattr(sys, "frozen", False):
    project = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project))

import core
import lcu
import rune_catalog
from response_limits import CATALOG_BYTES, IncompleteResponse, parse_json, read_encoded, read_limited, urlopen
from match_history import journal_profile
from desktop.task_queue import QueueExecutor
from desktop import shop_items
from desktop.game_capture import GAME_EXECUTABLE, foreground_game
from desktop.coach_data import comparison_points, eligible, load_review, matchup
from desktop.rune_guard import account_id
from desktop.build_compatibility import check_build, manual_import_parts, normalize_patch
from desktop.riot_recommendations import from_pages

if __package__:
    from .draft_analysis import DraftProfiles, team_capabilities
    from .draft_stats import DraftStats, SUGGESTION_LIMIT as SUGGESTION_LIMIT
    from .extra_builds import (SOURCE_ERRORS, lane_opponent, load_match_builds, situational_items,
                               special_options, specialist_builds, uncommon_build)
    from .home_data import PAGE_SIZE, RankHistory, read_home
    from .profile_memory import ProfileMemory
else:
    from draft_analysis import DraftProfiles, team_capabilities
    from draft_stats import DraftStats, SUGGESTION_LIMIT as SUGGESTION_LIMIT
    from extra_builds import (SOURCE_ERRORS, lane_opponent, load_match_builds, situational_items,
                              special_options, specialist_builds, uncommon_build)
    from home_data import PAGE_SIZE, RankHistory, read_home
    from profile_memory import ProfileMemory


DDRAGON = "https://ddragon.leagueoflegends.com"
PLAYING = {"GameStart", "InProgress", "Reconnect"}
SUPPORTED_QUEUES = {420, 440}
LIVE_QUEUES = SUPPORTED_QUEUES | {3140}  # Multiplayer Practice Tool; no ranked draft/import.
ENDED = {"WaitingForStats", "PreEndOfGame", "EndOfGame"}
HOME_PHASES = {"None", "Lobby", "Matchmaking", "ReadyCheck", "idle", "offline"}
DRAFT_PHASES = {"pick", "loading", "no_build", "draft"}
FLOW_DISCONNECT_GRACE = 30
ROLES = {"TOP": "Верх", "JUNGLE": "Лес", "MIDDLE": "Центр", "BOTTOM": "Низ", "UTILITY": "Поддержка"}


def transient_download_error(error):
    reason = error.reason if isinstance(error, URLError) else error.__cause__ or error
    return isinstance(reason, (TimeoutError, ConnectionError, ssl.SSLEOFError, IncompleteRead,
                               RemoteDisconnected, IncompleteResponse))


def get_json(url):
    request = Request(url, headers={"User-Agent": "LoL Helper Beta"})
    lola = request.host == "a1.lolalytics.com"
    if lola:
        request.add_header("Accept-Encoding", "gzip")
    for attempt in range(2):
        try:
            with urlopen(request, timeout=3 if lola else 6) as response:
                data = parse_json(read_encoded(response, CATALOG_BYTES))
            break
        except (OSError, IncompleteResponse) as error:
            if not lola or attempt or not transient_download_error(error):
                raise
    if not isinstance(data, (dict, list)):
        raise ValueError("Отсутствуют данные источника")
    return data


def public_catalog(path):
    with path.open("rb") as file:
        snapshot = parse_json(read_limited(file, CATALOG_BYTES))
    keys = ("patch", "ids", "names", "items", "champs")
    catalog = {key: snapshot[key] for key in keys}
    if "spell_modes" in snapshot:
        catalog["spell_modes"] = snapshot["spell_modes"]
    return catalog


def read_catalog():
    if getattr(sys, "frozen", False):
        path = Path(sys._MEIPASS) / "catalog.json"
    else:
        path = Path(__file__).resolve().parents[1] / "data.json"
    return public_catalog(path)


def catalog_with_spell_modes(catalog):
    if catalog.get("spell_modes"):
        return catalog
    patch = catalog["patch"]
    data = get_json(f"{DDRAGON}/cdn/{patch}/data/ru_RU/summoner.json")["data"]
    if not isinstance(data, dict) or not data:
        raise ValueError("В каталоге Riot нет заклинаний.")
    spell_modes = {}
    for name, spell in data.items():
        key, modes = spell["key"], spell["modes"]
        if (not isinstance(key, str) or not re.fullmatch(r"[0-9]{1,10}", key)
                or not isinstance(modes, list) or not modes
                or not all(isinstance(mode, str) and mode.strip() for mode in modes)):
            raise ValueError("Неполные правила заклинаний в каталоге Riot.")
        expected_name = core.SPELL_KEY.get(int(key))
        if expected_name == name:
            spell_modes[name] = modes
        elif expected_name or name in core.SPELL_ID:
            raise ValueError("Не совпадают идентификаторы заклинаний в каталоге Riot.")
    if not spell_modes:
        raise ValueError("В каталоге Riot нет поддерживаемых заклинаний.")
    return dict(catalog, spell_modes=spell_modes)


def read_build_response(catalog, champion, role, cid, *, tier="emerald_plus"):
    version = ".".join(catalog["patch"].split(".")[:2])
    url = core.lola_api("build-full", champion, role, "euw", patch=version, tier=tier)
    raw = get_json(url)
    if not isinstance(raw, dict) or not isinstance(raw.get("header"), dict) or not isinstance(raw.get("response"), dict):
        return None
    header = raw["header"]
    lane = core.LOLA_LANE[role] if role is not None else header.get("defaultLane")
    if (raw["response"].get("valid") is not True or not core.lola_euw_sample(raw, tier)
            or str(header.get("cid")) != str(cid) or header.get("patch") != version
            or lane not in core.LOLA_LANE.values() or header.get("lane") != lane or header.get("queue") != 420):
        return None
    return raw


def load_specialists(catalog, champion, role, cid):
    raw = read_build_response(catalog, champion, role, cid, tier="1trick")
    return specialist_builds(catalog, champion, role, raw)


def load_specials(catalog, champion, role, cid, client):
    """Для ручного поиска возвращаем все доступные источники одним ответом."""
    try:
        specialists = load_specialists(catalog, champion, role, cid)
    except SOURCE_ERRORS:
        specialists = {}
    tournaments, personal = load_match_builds(catalog, champion, role, cid, client)
    return tournaments, personal, specialists


def load_build(catalog, champion, role, cid):
    raw = read_build_response(catalog, champion, role, cid)
    if raw is None:
        return None
    version = raw["header"]["patch"]
    parsed = core.parse_lola_full(raw)
    if not parsed:
        return None
    keys = [key for key in ("pick", "win") if parsed[key]]
    builds = {}
    for key, item_set in zip(keys, core.lola_item_sets(parsed, champion)):
        build = parsed[key]
        if not build["core"] or not rune_catalog.valid_page(build["prim"], build["sec"], build["perks"], build["shards"]):
            continue
        spells = [core.SPELL_ID.get(spell) for spell in build["spells"]]
        spell_names = [core.SPELL_RU.get(spell, spell) for spell in build["spells"]]
        valid_spells = len(spells) == 2 and all(spells) and spells[0] != spells[1]
        items = []
        for item_id in core.lola_build_items(build):
            item = catalog["items"].get(str(item_id), {})
            items.append({"id": item_id, "name": item.get("n") or item.get("name") or str(item_id)})
        builds[key] = {
            "champion": catalog["names"].get(champion, champion), "role": core.ROLE_RU[role],
            "championKey": champion, "assetVersion": catalog["patch"],
            "patch": version, "source": "Lolalytics · EUW · Изумруд+",
            "mapId": 11, "queueId": 420,
            "sample": build["n_core"], "winRate": build["wr_core"],
            "items": items,
            "runes": build["perks"], "shards": build["shards"],
            "spellNames": spell_names if valid_spells else [], "spellIds": spells if valid_spells else [],
            "spells": spells, "variant": build, "sets": [item_set],
        }
    if unusual := uncommon_build(catalog, champion, role, raw, parsed):
        builds["unusual"] = unusual
    return builds


def read_game_patch(client):
    try:
        version = client.game_version()
    except SOURCE_ERRORS:
        return None
    return version if normalize_patch(version) else None


def load_riot_build(catalog, client, champion, role, cid):
    connection = client.port, client.token
    if not all(connection):
        return {}, None
    game_patch = read_game_patch(client)
    if (client.port, client.token) != connection:
        return {}, None
    try:
        pages = client.recommended_pages(cid, role, 11)
    except SOURCE_ERRORS:
        pages = []
    if (client.port, client.token) != connection:
        return {}, None
    return from_pages(pages, catalog, champion, role, cid, patch=game_patch, map_id=11), game_patch


def draft_roster(session, catalog):
    locked_picks = {action.get("actorCellId"): action.get("championId")
                    for group in session.get("actions") or [] for action in group
                    if action.get("type") == "pick" and action.get("completed")
                    and type(action.get("actorCellId")) is int}
    roster = {}
    for side, key in (("allies", "myTeam"), ("enemies", "theirTeam")):
        allies = side == "allies"
        cards = []
        members = (session.get(key) or [])[:5]
        team_picks = {locked_picks.get(member.get("cellId")) for member in members}
        for member in members:
            cell = member.get("cellId")
            champ = member.get("championId")
            locked = bool(champ and cell in locked_picks and (allies or champ in team_picks))
            visible = (champ or member.get("championPickIntent")) if allies else (champ if locked else None)
            champion = catalog["ids"].get(str(visible))
            slot = (cell if type(cell) is int else None) if allies else champion
            cards.append({"championKey": champion, "name": catalog["names"].get(champion, champion),
                          "role": core.LCU_ROLE.get((member.get("assignedPosition") or "").lower()) if allies else None,
                          "roleSlot": slot,
                          "locked": locked and bool(champion),
                          "local": allies and cell is not None and cell == session.get("localPlayerCellId")})
        roster[side] = cards
    timer = (session.get("timer") or {}).get("adjustedTimeLeftInPhase")
    roster["seconds"] = max(0, timer // 1000) if type(timer) is int else None
    roster["assetVersion"] = catalog["patch"]
    profile = SimpleNamespace(champs=catalog.get("champs", {}))
    roster["damage"] = {side: core.team_comp(profile, [card["championKey"] for card in roster[side]])
                        for side in ("allies", "enemies")}
    roster["composition"] = {side: team_capabilities(roster[side], catalog) for side in ("allies", "enemies")}
    return roster


def allied_role_slots(members):
    slots = dict.fromkeys(ROLES)
    other = []
    for member in sorted(members, key=lambda member: not member.get("manualRole")):
        role = member.get("manualRole") or member.get("role")
        if role in slots and slots[role] is None:
            slots[role] = member
        else:
            other.append(member)
    unassigned = iter(other)
    return [member if member is not None else next(unassigned, {}) for member in slots.values()]


def unavailable_draft_champions(session, roster, catalog):
    bans = session.get("bans") or {}
    ids = set((bans.get("myTeamBans") or []) + (bans.get("theirTeamBans") or []))
    ids.update(action.get("championId") for group in session.get("actions") or [] for action in group
               if action.get("type") == "ban" and action.get("completed"))
    unavailable = {catalog["ids"].get(str(cid)) for cid in ids}
    unavailable.update(card["championKey"] for side in ("allies", "enemies") for card in roster[side] if card["locked"])
    unavailable.discard(None)
    return unavailable


class ProcessEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("heap_id", ctypes.c_size_t), ("module_id", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent_pid", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                ("name", wintypes.WCHAR * 260)]


def game_process_running():
    if os.name != "nt":
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    snapshot.restype = wintypes.HANDLE
    for read_process in (kernel.Process32FirstW, kernel.Process32NextW):
        read_process.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        read_process.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if handle == ctypes.c_void_p(-1).value:
        return None
    try:
        entry = ProcessEntry(size=ctypes.sizeof(ProcessEntry))
        found = kernel.Process32FirstW(handle, ctypes.byref(entry))
        if not found:
            return None
        while found:
            if entry.name.casefold() == GAME_EXECUTABLE:
                return True
            found = kernel.Process32NextW(handle, ctypes.byref(entry))
        # 18 = ERROR_NO_MORE_FILES. Ошибка перечисления не подтверждает выход.
        return False if ctypes.get_last_error() == 18 else None
    finally:
        kernel.CloseHandle(handle)


class Companion:
    def __init__(self, client=None, *, profile_memory=None):
        self.lcu = client or lcu.LCU()
        self.rune_guard = None
        self.voice_context = {}
        self.overlay_context = {}
        self.voice_current_read = False
        self.catalog = read_catalog()
        self.executor = QueueExecutor(max_workers=2, priority=40)
        self.locked_executor = QueueExecutor(max_workers=2, priority=1)
        self.context_executor = QueueExecutor(max_workers=1, priority=30)
        self.special_executor = QueueExecutor(max_workers=2, priority=50)
        self.riot_executor = QueueExecutor(max_workers=1, priority=5)
        self.riot_job = self.riot_context = self.riot_build = None
        self.riot_retry_at = 0
        self.riot_state = 'idle'
        self._confirmed_game_patch = None
        self.closed = False
        self.card_stats = DraftStats(read_build_response, get_json)
        self.draft_profiles = DraftProfiles()
        self.build_key = None
        self.build_job = None
        self.build = None
        self.build_roster = None
        self.build_patch = None
        self.draft_flow_binding = None
        self.build_locked = False
        self.special_jobs = {}
        self.special_cache = OrderedDict()
        self.special_builds = {}
        self.role_draft_id = None
        self.draft_seen = 0
        self.role_overrides = {}
        self.retry_at = 0
        self.build_interrupted = False
        self.next_discovery = 0
        self.last_read = 0
        self.game = None
        self.flow_connection = None
        self.flow_missing_since = None
        self.restart_guard_until = 0
        self.flow_generation = 0
        self.finished = None
        self.euw = False
        self.platform = None
        self.region_after = 0
        self.client_phase = "offline"
        self.queue_id = None
        self.latest_match = None
        self.profile_memory = profile_memory if profile_memory is not None else ProfileMemory() if client is None else None
        self.home_profile = self.profile_memory.load() if self.profile_memory else None
        self.profile_cached = bool(self.home_profile)
        if self.home_profile:
            self.latest_match = next((row for row in self.home_profile['matches'] if row.get('queue') in SUPPORTED_QUEUES),None)
        self.rank_history = RankHistory()
        self.history_limit = PAGE_SIZE
        self.history_after = 0
        self.history_connection = None
        self.coach_job = self.coach_target = None
        self.coach_retry = {}
        self.history_job = None
        self.history_failed = False
        self.catalog_after = 0
        self.catalog_job = self.executor.submit(self.update_catalog, self.catalog)
        self.status = {"phase": "offline", "build": None, "matchId": None}

    @staticmethod
    def update_catalog(fallback):
        if "--smoke" in sys.argv:
            return fallback
        try:
            latest = get_json(DDRAGON + "/api/versions.json")[0]
            if not isinstance(latest, str) or not re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}", latest):
                return fallback
            if latest == fallback.get("patch") and fallback.get("ids") and fallback.get("items"):
                return catalog_with_spell_modes(fallback)
            base = f"{DDRAGON}/cdn/{latest}/data/ru_RU/"
            names = get_json(base + "champion.json")["data"]
            if (not isinstance(names, dict) or not names or len(names) > 1000
                    or not all(re.fullmatch("[A-Za-z0-9_]{1,64}", key) for key in names)):
                return fallback
            ids = {data["key"]: champ for champ, data in names.items()}
            if (len(ids) != len(names) or not all(isinstance(cid, str) and cid.isdecimal() for cid in ids)
                    or not set(fallback.get("ids", {})).issubset(ids)):
                return fallback
            items = get_json(base + "item.json")["data"]
            previous_items = set(fallback.get("items", {}))
            if (not isinstance(items, dict) or not items or len(items) > 10000
                    or not all(re.fullmatch("[0-9]{1,10}", key) for key in items)
                    or len(previous_items.intersection(items)) * 4 < len(previous_items) * 3
                    or not all(isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]
                               for item in items.values())):
                return fallback
            updated = {
                "patch": latest, "names": {champ: data["name"] for champ, data in names.items()},
                "ids": ids,
                "items": items,
                "champs": {champ: {"tags": data["tags"], "mag": data["info"]["magic"],
                                   "atk": data["info"]["attack"], "def": data["info"]["defense"]}
                           for champ, data in names.items()},
            }
            try:
                return catalog_with_spell_modes(updated)
            except SOURCE_ERRORS:
                return updated
        except SOURCE_ERRORS:
            return fallback

    def query_session(self):
        try:
            session = self.lcu.call("/lol-gameflow/v1/session")
        except SOURCE_ERRORS:
            session = None
        game = session.get("gameData") if isinstance(session, dict) else None
        queue = game.get("queue") if isinstance(game, dict) else None
        if (not isinstance(session, dict) or not isinstance(session.get("phase"), str)
                or game is not None and not isinstance(game, dict) or queue is not None and not isinstance(queue, dict)):
            session = {}
        if not session and not self.lcu.port:
            self.next_discovery = time.monotonic() + 4
            self.euw = False
        return session

    def query_draft(self):
        try:
            draft = self.lcu.champ_select()
        except SOURCE_ERRORS:
            return None
        return draft if isinstance(draft, dict) and draft.get("myTeam") else None

    def draft_target(self, session=None, *, game_id=None, roster=None):
        if session is None:
            session = self.query_draft() or {}
        own = next((p for p in session.get("myTeam", [])
                    if p.get("cellId") == session.get("localPlayerCellId")), {})
        draft = core.parse_champ_select(session, SimpleNamespace(ids=self.catalog["ids"]))
        cid = own.get("championId") or own.get("championPickIntent")
        game_id = session.get("gameId") or game_id
        role = draft["role"]
        if game_id == self.role_draft_id and self.role_overrides:
            if roster is None:
                roster = draft_roster(session, self.catalog)
                self.annotate_roles(roster)
            card = next((card for card in roster["allies"] if card["local"]), {})
            role = card.get("manualRole") or card.get("effectiveRole") or role
        if not draft["me"] or not role or not cid:
            return None
        return (draft["me"], role, cid, game_id), bool(draft["locked"] and own.get("championId"))

    def snapshot(self, *, home=False, role_change=None, history_limit=None, refresh_connection=False):
        now = time.monotonic()
        if refresh_connection:
            self.lcu.find()
            self.last_read = self.next_discovery = self.region_after = self.history_after = 0
        if role_change is not None or now >= max(self.next_discovery, self.last_read + 0.9):
            self.last_read = now
            self.status = self.read_status(now, role_change)
            self.voice_context = {
                "active": (self.status.get("phase") == "game" and self.client_phase in PLAYING
                           and self.flow_missing_since is None and self.euw and self.game is not None
                           and self.voice_current_read),
                "gameId": self.game, "generation": self.flow_generation, "observedAt": now,
                "role": self.build_key[1] if self.build_key and self.build_key[3] == self.game else "",
            }
        snapshot = dict(self.status, flowGeneration=self.flow_generation, queueId=self.queue_id)
        if home:
            is_home = self.client_phase in HOME_PHASES
            if history_limit is not None and history_limit > self.history_limit:
                self.history_limit = history_limit
                self.history_after = 0
            self.update_latest_match(now, is_home)
            if self.profile_memory and is_home and self.euw and not self.profile_cached:
                self.update_reviews(now)
            snapshot["analysisPending"] = bool(self.coach_job)
            snapshot["analysisUnavailable"] = [mid for (key, mid), deadline in self.coach_retry.items()
                                               if key == (self.home_profile or {}).get("_accountKey") and deadline > now]
            profile = self.home_profile if is_home else None
            if profile is not None:
                profile = {key: value for key, value in profile.items() if key != "_accountKey"}
            snapshot.update(home=is_home, latestMatch=self.latest_match if is_home else None,
                            homeProfile=profile, connection=self.connection_state())
        else:
            snapshot["bounds"] = foreground_game()
        return snapshot

    def update_latest_match(self, now, is_home):
        connection = (self.lcu.port, self.lcu.token) if self.euw and self.lcu.port else None
        if connection != self.history_connection:
            self.history_connection = connection
            self.profile_cached = bool(self.home_profile)
            self.history_after = 0
            self.history_failed = False
        if (self.profile_cached and self.profile_memory and hasattr(self.profile_memory, "allows_cached")
                and not self.profile_memory.allows_cached(self.home_profile)):
            self.home_profile = self.latest_match = None
            self.profile_cached = False
            self.coach_retry.clear()
            self.coach_target = None
        if self.history_job and self.history_job[1].done():
            requested, job = self.history_job
            self.history_job = None
            if requested == connection:
                try:
                    profile = job.result()
                except (CancelledError, *SOURCE_ERRORS):
                    profile = None
                self.history_failed = profile is None
                if profile is not None:
                    self.apply_home_profile(profile)
        if connection and is_home and self.history_job is None and now >= self.history_after:
            self.history_after = now + 30
            self.history_job = connection, self.context_executor.submit(self.read_home_profile, copy(self.lcu),
                                                                        self.history_limit)

    def update_reviews(self, now):
        profile = self.home_profile or {}
        account = profile.get("_accountKey")
        if not account:
            return
        rows = profile["matches"]
        if self.coach_job:
            key, match_id, future = self.coach_job
            if not future.done():
                return
            self.coach_job = None
            try:
                result = future.result()
            except (CancelledError, *SOURCE_ERRORS):
                result = None
            if key == account and result:
                rows = [dict(row, review=result) if row["id"] == match_id else row for row in rows]
                self.home_profile = dict(profile, matches=rows)
                self.profile_memory.save(self.home_profile)
                self.coach_retry.pop((key, match_id), None)
            else:
                self.coach_retry[key, match_id] = now + 120
        ranked = [r for r in rows if eligible(r)]
        candidates = [r for r in ranked if r["id"] == self.coach_target] + ranked[:20]
        for row in candidates:
            if (row.get("review") or {}).get("schema") == 2 or now < self.coach_retry.get((account, row["id"]), 0):
                continue
            job = self.context_executor.submit(load_review, copy(self.lcu), account, row, self.catalog)
            self.coach_job = account, row["id"], job
            break

    def connection_state(self):
        has_profile = bool(self.home_profile and self.home_profile.get("profile"))
        loading = self.history_job is not None
        if not self.lcu.port:
            state = "offline"
        elif not self.euw:
            state = "unsupported_region" if self.platform else "connecting"
        elif has_profile and not self.profile_cached:
            state = "ready"
        elif loading:
            state = "loading_profile"
        elif self.history_failed:
            state = "profile_error"
        elif self.client_phase not in HOME_PHASES:
            state = "in_match"
        else:
            state = "connecting"
        history = ("cached" if self.home_profile and (self.profile_cached or self.home_profile.get("historyInterrupted"))
                   and self.home_profile.get("matches") else "available" if self.home_profile
                   and self.home_profile.get("historyAvailable") else "loading" if loading else "unavailable")
        return {"state": state, "clientDetected": bool(self.lcu.port), "region": self.platform if self.lcu.port else None,
                "profileAvailable": has_profile, "refreshing": loading, "history": history,
                "profileCached": self.profile_cached, "savedAt": (self.home_profile or {}).get('savedAt')}

    def apply_home_profile(self, profile):
        previous = self.home_profile
        if profile["historyInterrupted"] and previous and previous["_accountKey"] == profile["_accountKey"]:
            matches = {row["id"]: row for row in profile["matches"]}
            for row in previous["matches"]:
                matches.setdefault(row["id"], row)
            profile = dict(profile, matches=sorted(matches.values(), key=lambda row: row["playedAt"], reverse=True),
                           historyAvailable=profile["historyAvailable"] or previous["historyAvailable"],
                           historyHasMore=profile["historyHasMore"] or previous["historyHasMore"])
        if previous and previous.get("_accountKey") == profile.get("_accountKey"):
            if profile.get("_accountKey") and profile.get("mastery") is None and previous.get("mastery") is not None:
                profile = dict(profile, mastery=previous["mastery"])
            known = {row["id"]: row["review"] for row in previous["matches"] if row.get("review")}
            if known:
                profile = dict(profile, matches=[dict(row, review=known[row["id"]]) if row["id"] in known else row
                                                 for row in profile["matches"]])
        profile = journal_profile(profile)
        self.profile_cached = False
        self.home_profile = dict(profile,savedAt=int(time.time()))
        if self.profile_memory:
            self.profile_memory.save(self.home_profile)
        self.latest_match = next((row for row in profile["matches"] if row["queue"] in SUPPORTED_QUEUES), None)

    def preview_build(self, champion_id, role, *, include_specials=False):
        catalog, game_patch = self.catalog, self.game_patch
        champion = catalog["ids"].get(str(champion_id))
        if champion and role in ROLES:
            if not include_specials:
                builds = load_build(catalog, champion, role, champion_id)
                return public_builds(builds, catalog, champion=champion, role=role, game_patch=game_patch)
            unavailable = None
            try:
                builds = load_build(catalog, champion, role, champion_id) or {}
            except SOURCE_ERRORS as error:
                unavailable = error
                builds = {}
            tournaments, personal, specialists = load_specials(catalog, champion, role, champion_id, copy(self.lcu))
            options = {**builds, **specialists, **special_options(tournaments, personal, None, catalog["names"])}
            if not options and unavailable:
                raise unavailable
            return public_builds(options, catalog, champion=champion, role=role, game_patch=game_patch)
        return {}

    def read_home_profile(self, client, history_limit):
        try:
            return read_home(client, self.catalog, self.rank_history, history_limit=history_limit)
        except SOURCE_ERRORS:
            return None

    def close(self):
        self.closed = True
        self.card_stats.close()
        self.draft_profiles.clear()
        self.context_executor.shutdown(wait=False, cancel_futures=True)
        self.special_executor.shutdown(wait=False, cancel_futures=True)
        self.locked_executor.shutdown(wait=False, cancel_futures=True)
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.riot_executor.shutdown(wait=False, cancel_futures=True)

    @property
    def game_patch(self):
        confirmed = self._confirmed_game_patch
        if confirmed and confirmed[0] == (self.lcu.port, self.lcu.token):
            return confirmed[1]
        return None

    def remember_game_patch(self, connection, game_patch):
        if game_patch is not None and connection == (self.lcu.port, self.lcu.token):
            self._confirmed_game_patch = connection, game_patch

    def update_riot_build(self, key, now, *, fetch=True):
        context = (key, self.catalog.get('patch'), self.lcu.port, self.lcu.token)
        if context != self.riot_context:
            if self.riot_job:
                self.riot_job[1].cancel()
            self.riot_job = self.riot_build = None
            self.riot_context, self.riot_retry_at = context, 0
            self.riot_state = 'idle'
        if self.riot_job and self.riot_job[1].done():
            requested, job = self.riot_job
            self.riot_job = None
            if requested == context:
                try:
                    builds, game_patch = job.result()
                    self.remember_game_patch(context[-2:], game_patch)
                    self.riot_build = builds or None
                except (CancelledError, *SOURCE_ERRORS):
                    self.riot_build = None
                self.riot_state = 'ready' if self.riot_build else 'unavailable'
                self.riot_retry_at = now + (300 if self.riot_build else 30)
                if not self.game_patch:
                    # Ответ о версии бывает недоступен в начале драфта.
                    # Повторяем только чтение до первой попытки автоимпорта.
                    self.riot_retry_at = now + 3
        if fetch and not self.closed and self.riot_job is None and now >= self.riot_retry_at:
            client = copy(self.lcu)
            if (client.port, client.token) == context[-2:]:
                self.riot_state = 'loading'
                self.riot_job = context, self.riot_executor.submit(load_riot_build, self.catalog, client, *key[:3])

    def recommendation_state(self):
        builds, key, state = self.riot_build, self.build_key, self.riot_state
        game_patch = self.game_patch
        context = self.riot_context
        if context and context[-2:] != (self.lcu.port, self.lcu.token):
            builds, state = None, 'idle'
        available = []
        if builds and key:
            build = next(iter(builds.values()))
            checked = check_build(self.catalog, build, champion=key[0], role=key[1],
                                  parts=('runes', 'spells'), game_patch=game_patch)
            available = [part for part, result in checked['parts'].items() if result['ok']]
        return {'state': state, 'active': bool(not self.build and builds), 'source': 'Riot',
                'buildsLoading': self.builds_loading,
                'itemOptions': [name for name, option in self.available_builds().items() if option.get('items')],
                'availableParts': available, 'gamePatch': game_patch}

    def special_source(self, kind, context, now, fetch, loader, *args):
        """Задержка одного источника не должна скрывать уже полученные варианты."""
        key = (kind, *context)
        pending = self.special_jobs.get(kind)
        if pending and pending[0] != key:
            self.special_jobs.pop(kind)[1].cancel()
            pending = None
        expires, cached = self.special_cache.get(key, (0, None))
        if pending and pending[1].done():
            self.special_jobs.pop(kind)
            try:
                result = pending[1].result()
            except (CancelledError, *SOURCE_ERRORS):
                result = None
            if kind == "matches":
                tournaments, personal = result or ([], None)
                previous = cached[0] if cached else []
                cached = (tournaments or previous, personal)
                available = bool(tournaments or personal)
            else:
                cached = result or cached
                available = bool(result)
            expires = now + (300 if available else 45)
            self.special_cache[key] = expires, cached
            self.special_cache.move_to_end(key)
            if len(self.special_cache) > 40:
                self.special_cache.popitem(last=False)
        if fetch and now >= expires and kind not in self.special_jobs:
            priority = 10 if kind == "specialists" and self.build_locked else 50
            self.special_jobs[kind] = key, self.special_executor.submit_priority(priority, loader, *args)
        return cached

    def update_special_builds(self, key, roster, now, *, fetch=True):
        champion, role, cid, _ = key
        context = self.catalog["patch"], champion, role, cid
        specialists = self.special_source("specialists", context, now, fetch, load_specialists,
                                          self.catalog, champion, role, cid)
        private = (*context, self.lcu.port, self.lcu.token)
        tournaments, personal = self.special_source("matches", private, now, fetch, load_match_builds,
                                                    self.catalog, champion, role, cid, copy(self.lcu)) or ([], None)
        matches = special_options(tournaments, personal, lane_opponent(roster, role), self.catalog["names"])
        self.special_builds = {**(specialists or {}), **matches}

    @property
    def builds_loading(self):
        return bool(self.build_job or self.special_jobs)

    def clear_build(self):
        if self.build_job:
            self.build_job[1].cancel()
            self.build_job = None
        self.build = self.build_key = self.build_roster = self.build_patch = None
        self.build_locked = False
        self.build_interrupted = False
        for _, job in self.special_jobs.values():
            job.cancel()
        self.special_jobs.clear()
        self.special_builds = {}
        if self.riot_job:
            self.riot_job[1].cancel()
        self.riot_job = self.riot_context = self.riot_build = None
        self.riot_retry_at = 0
        self.riot_state = 'idle'

    def paused_draft(self, now, draft_id=None):
        self.draft_profiles.clear()
        if (self.lcu.port and self.status.get("phase") in DRAFT_PHASES and now - self.draft_seen <= 5
                and (self.build_patch is None or self.build_patch == self.catalog.get("patch"))
                and (not draft_id or draft_id == self.role_draft_id)):
            paused = dict(self.status, locked=False, draftInterrupted=True)
            roster = paused.get("draft")
            if roster:
                # При потере данных драфта открытость союзников больше не подтверждена.
                allies = [dict(card) for card in roster.get("allies", [])]
                for card in allies:
                    if not card.get("local"):
                        card.pop("profile", None)
                paused["draft"] = dict(roster, allies=allies)
            return paused
        return None

    def finish_build(self, now):
        if self.build_job and self.build_job[1].done():
            key, job = self.build_job
            self.build_job = None
            if key == self.build_key:
                self.build_interrupted = False
                try:
                    self.build = job.result()
                except (CancelledError, *SOURCE_ERRORS) as error:
                    self.build = None
                    self.build_interrupted = transient_download_error(error)
                self.retry_at = now + (3 if self.build_interrupted else 30)

    def apply_draft_roles(self, roster, draft_id, role_change):
        if draft_id != self.role_draft_id:
            self.role_draft_id = draft_id
            self.role_overrides.clear()
        roster["gameId"] = draft_id
        if role_change is not None and draft_id is not None:
            requested_id, side, slot, role = role_change
            cards = roster.get(side, [])
            if (requested_id == draft_id and slot is not None
                    and any(card["roleSlot"] == slot for card in cards)):
                key = side, slot
                if role == "auto":
                    self.role_overrides.pop(key, None)
                elif role in ROLES:
                    if side == "allies":
                        previous = next((other for other, assigned in self.role_overrides.items()
                                         if other[0] == side and other != key and assigned == role), None)
                        if previous:
                            self.role_overrides.pop(previous)
                    self.role_overrides[key] = role
        self.annotate_roles(roster)

    def annotate_roles(self, roster):
        for side in ("allies", "enemies"):
            for card in roster[side]:
                card.pop("manualRole", None)
                card.pop("effectiveRole", None)
                if manual_role := self.role_overrides.get((side, card["roleSlot"])):
                    card["manualRole"] = manual_role
        allies = roster["allies"]
        if any(card.get("manualRole") for card in allies):
            for role, card in zip(ROLES, allied_role_slots(allies)):
                if card.get("role") and card["role"] != role and not card.get("manualRole"):
                    card["effectiveRole"] = role

    def refresh_catalog(self, now):
        if self.catalog_job and self.catalog_job.done():
            job, self.catalog_job = self.catalog_job, None
            self.catalog_after = now + 900
            try:
                self.catalog = job.result()
                if not self.catalog.get('spell_modes'):
                    self.catalog_after = now + 30
            except SOURCE_ERRORS:
                self.catalog_after = now + 30
        if self.catalog_job is None and now >= self.catalog_after:
            self.catalog_job = self.executor.submit(self.update_catalog, self.catalog)

    def restart_allowed(self):
        # Также учитываем обычные матчи, для которых self.game не заполняется.
        if (self.client_phase not in HOME_PHASES or self.game is not None
                or time.monotonic() < self.restart_guard_until):
            return False
        try:
            return game_process_running() is False
        except OSError:
            return False

    def read_status(self, now, role_change=None):
        self.overlay_context = {}
        self.voice_current_read = False
        self.refresh_catalog(now)
        previous = self.flow_connection
        before = self.lcu.port, self.lcu.token
        session = self.query_session()
        connection = self.lcu.port, self.lcu.token
        # A missing endpoint can be a temporary failure in the same match.
        if previous and any((port and (port, token) != previous) or (token and token != previous[1])
                            for port, token in (before, connection)):
            self.clear_build()
            self._confirmed_game_patch = None
            self.game = self.finished = self.role_draft_id = self.flow_connection = None
            self.role_overrides.clear()
            self.draft_profiles.clear()
            self.euw = False
            self.platform = None
            self.region_after = 0
            self.flow_generation += 1
            self.status = {"phase": "offline", "build": None, "matchId": None}
        if self.lcu.port and self.lcu.token:
            self.flow_connection = connection
        phase = session.get("phase") or ("idle" if self.lcu.port else "offline")
        if phase in PLAYING or phase == "ChampSelect":
            self.restart_guard_until = now + FLOW_DISCONNECT_GRACE
        elif phase in {"None", "Lobby", "Matchmaking", "ReadyCheck"}:
            self.restart_guard_until = 0
        if session.get("phase"):
            self.flow_missing_since = None
        if not session.get("phase"):
            if self.game is not None:
                if self.flow_missing_since is None:
                    self.flow_missing_since = now
                if now - self.flow_missing_since < FLOW_DISCONNECT_GRACE or game_process_running() is not False:
                    return self.status
                phase = "offline"
                self.finished = self.flow_connection = self.flow_missing_since = None
                self.euw = False
                self.flow_generation += 1
            if paused := self.paused_draft(now):
                return paused
        self.client_phase = phase
        game = session.get("gameData") or {}
        queue = (game.get("queue") or {}).get("id")
        self.queue_id = queue
        # Не убираем страницу при пропадании связи, загрузке матча или переподключении.
        if (phase in ENDED | {"None", "Lobby", "Matchmaking", "ReadyCheck"}
                or phase == "ChampSelect" and queue and queue not in SUPPORTED_QUEUES):
            shop_items.discard(getattr(self.lcu, "install_dir", None))
        if self.lcu.port and not self.euw and now >= self.region_after:
            region = self.lcu.region()
            self.platform = region.upper() if isinstance(region, str) and re.fullmatch(r"[A-Za-z0-9]{2,10}", region) else None
            self.euw = self.platform in {"EUW", "EUW1"}
            self.region_after = now + 5
        if phase == "ChampSelect" and queue in SUPPORTED_QUEUES and self.euw:
            return self.read_draft(now, game.get("gameId"), role_change)
        self.draft_profiles.clear()
        self.role_draft_id = None
        self.role_overrides.clear()
        match_id = game.get("gameId")
        # Настоящая игра в обычном Ущелье. Не активируем драфт, голос и историю ранговых игр.
        if (self.euw and phase in PLAYING and queue in (400, 430, 490)
                and type(match_id) is int and match_id > 0):
            self.overlay_context = dict(active=True, limited=True, generation=self.flow_generation,
                                        gameId=match_id, observedAt=now, queue=queue)
        tracked_game = (self.game is not None and queue in {None, *LIVE_QUEUES}
                        and (match_id is None or type(match_id) is int and match_id in (0, self.game)))
        if phase in PLAYING | ENDED and ((self.euw and queue in LIVE_QUEUES) or tracked_game):
            return self.read_game(now, phase, match_id, tracked_game)
        if phase in {"None", "Lobby"} and self.game and not self.finished and getattr(self,"reviewable_game",False):
            self.finished = f"EUW1_{self.game}"
        if self.game is not None:
            self.history_after = 0
        self.game = None
        self.clear_build()
        return {"phase": "ended" if self.finished else phase, "build": None, "matchId": self.finished,
                "postGameReady": phase in {"None", "Lobby"}}

    def read_draft(self, now, game_id, role_change):
        self.finished = None
        self.game = None
        draft = self.query_draft()
        if not draft:
            if paused := self.paused_draft(now, game_id):
                return paused
            self.clear_build()
            return {"phase": "pick", "build": None, "matchId": None, "draftInterrupted": True}
        self.draft_seen = now
        roster = draft_roster(draft, self.catalog)
        draft_id = draft.get("gameId") or game_id
        binding_key = (self.flow_generation, draft_id)
        if self.draft_flow_binding is None or self.draft_flow_binding[0] != binding_key:
            self.draft_flow_binding = (binding_key, game_id)
        self.apply_draft_roles(roster, draft_id, role_change)
        self.card_stats.apply(roster, self.catalog, unavailable_draft_champions(draft, roster, self.catalog), now)
        ids = {key: cid for cid, key in self.catalog["ids"].items()}
        self.draft_profiles.apply(roster, draft, self.lcu, self.context_executor, now, ids)
        target = self.draft_target(draft, game_id=draft_id, roster=roster)
        # Неполный ответ без роли или действий пика не отменяет уже выполненный импорт.
        if draft.get("gameId"):
            own = next((p for p in draft.get("myTeam", [])
                        if p.get("cellId") == draft.get("localPlayerCellId")), {})
            shop_items.discard(getattr(self.lcu, "install_dir", None), draft_id=draft_id,
                               champion=own.get("championId"))
        if not target:
            self.clear_build()
            return {"phase": "pick", "build": None, "matchId": None, "draft": roster}
        key, locked = target
        opposite = lane_opponent(roster, key[1])
        if self.home_profile and not self.profile_cached:
            try:
                account = account_id(self.lcu)
            except SOURCE_ERRORS:
                account = None
            if account and account == self.home_profile.get("_accountKey"):
                roster["profileConfirmed"] = True
                points = comparison_points(self.home_profile["matches"], self.queue_id, key[1], extended=True)
                # Старые клиенты API читают медиану и размер выборки CS прямо в отметке.
                roster["comparisonPoints"] = {m: {**v.get("cs", {}), **v} for m, v in points.items()}
                roster["personal"] = matchup(self.home_profile["matches"], key[0], opposite, self.queue_id, key[1])
                roster["versus"] = self.catalog["names"].get(opposite, opposite)
        if key != self.build_key or self.build_patch != self.catalog["patch"]:
            self.clear_build()
            self.build_key, self.retry_at = key, 0
            self.build_patch = self.catalog["patch"]
        # В матч переходят только видимые пики противников и свои ориентиры.
        self.build_roster = {"enemies": roster["enemies"], "comparisonPoints": roster.get("comparisonPoints", {})}
        self.finish_build(now)
        if locked and not self.build_locked:
            if self.build_interrupted:
                self.retry_at = 0
            if self.build_job and self.build_job[1].cancel():
                self.build_job = None
            for kind, (_, job) in list(self.special_jobs.items()):
                if job.cancel():
                    del self.special_jobs[kind]
        self.build_locked = locked
        if not self.build and not self.build_job and now >= self.retry_at:
            executor = self.locked_executor if locked else self.executor
            self.build_job = key, executor.submit(load_build, self.catalog, *key[:3])
        self.update_special_builds(key, roster, now)
        self.update_riot_build(key, now)
        options = self.visible_builds()
        if options:
            phase = "draft"
        elif self.builds_loading or self.riot_job:
            phase = "loading"
        else:
            phase = "no_build"
        protection = {}
        if locked and self.rune_guard and key[3]:
            try:
                protection = self.rune_guard.inspect(self.lcu, key)
            except SOURCE_ERRORS:
                protection = {"state": "unknown"}
        return {"phase": phase, "runeGuard": protection, "gamePatch": self.game_patch,
                "buildsLoading": self.builds_loading,
                "build": next(iter(options.values()), None), "buildOptions": options, "locked": locked,
                "draftKey": list(key), "matchId": None, "draft": roster,
                "situationalItems": situational_items(self.catalog, key[0], roster["enemies"])}

    def read_game(self, now, phase, match_id, tracked_game):
        self.voice_current_read = type(match_id) is int and match_id > 0
        if type(match_id) is int and match_id > 0:
            if match_id != self.game:
                self.reviewable_game = self.queue_id in SUPPORTED_QUEUES
            if self.build_key and self.build_key[3] != match_id:
                self.clear_build()
            self.game = match_id
        if phase in ENDED and self.game is not None and getattr(self,"reviewable_game",False):
            self.finished = f"EUW1_{self.game}"
        elif phase not in ENDED:
            self.finished = None
        same_match = (self.build_locked and self.game is not None and self.build_key and self.build_key[3] == self.game
                      and ((type(match_id) is int and match_id == self.game) or tracked_game))
        if same_match:
            self.finish_build(now)
            self.update_riot_build(self.build_key, now, fetch=False)
            if self.build_roster is not None and self.build_patch == self.catalog.get("patch"):
                self.update_special_builds(self.build_key, self.build_roster, now, fetch=False)
        options = self.visible_builds() if same_match else {}
        return {"phase": "ended" if phase in ENDED else "game",
                "build": next(iter(options.values()), None), "buildOptions": options, "matchId": self.finished,
                "draftKey": list(self.build_key) if same_match else None,
                "comparisonPoints": (self.build_roster or {}).get("comparisonPoints", {}) if same_match else {},
                "postGameReady": phase in {"PreEndOfGame", "EndOfGame"}}

    def available_builds(self):
        return {**(self.build or self.riot_build or {}), **self.special_builds}

    def visible_builds(self):
        key = self.build_key
        if not key:
            return {}
        return public_builds(self.available_builds(), self.catalog, champion=key[0], role=key[1],
                             game_patch=self.game_patch, revisions=True)

    def export(self, supplied, choice=None, spells_only=False, *, revision=None, selected_parts=None,
               restore=None, manual_parts=None):
        if selected_parts is not None and (
                not selected_parts or any(p not in ("runes", "spells", "items") for p in selected_parts)):
            return {"results": ["Нет выбранных частей сборки."]}
        builds = self.available_builds()
        if not builds or not self.build_key or supplied != list(self.build_key):
            return {"results": ["Сборка уже сменилась. Проверьте драфт."]}
        build = builds.get(choice) if choice is not None else next(iter(builds.values()))
        if not build:
            return {"results": ["Выбранная сборка недоступна."]}
        if revision is not None and revision != build_revision(build):
            return {"results": ["Сборка обновилась. Проверьте новый вариант и нажмите импорт ещё раз."]}
        available = manual_import_parts(build, spells_only)
        if manual_parts is not None and (selected_parts is not None or not manual_parts
                                         or any(part not in available for part in manual_parts)):
            return {"results": ["Выбранные части сборки недоступны."]}
        parts = selected_parts or manual_parts or available
        if not parts:
            return {"results": ["Нет выбранных частей сборки."]}
        current = self.query_session()
        if not current:
            return {"results": ["Клиент LoL временно недоступен."]}
        if (current.get("phase") != "ChampSelect"
                or ((current.get("gameData") or {}).get("queue") or {}).get("id") not in SUPPORTED_QUEUES
                or str(self.lcu.region()).upper() not in {"EUW", "EUW1"}):
            return {"results": ["Драфт Solo/Duo EUW завершён."]}
        key = self.build_key
        catalog = self.catalog
        selected_revision = build_revision(build)
        connection = self.lcu.port, self.lcu.token
        if self.flow_connection is not None and connection != self.flow_connection:
            return {"results": ["Подключение к клиенту LoL изменилось. Проверьте текущий драфт."]}

        def pick(flow):
            game = flow.get("gameData") or {}
            game_id = game.get("gameId")
            if (flow.get("phase") != "ChampSelect" or (game.get("queue") or {}).get("id") not in SUPPORTED_QUEUES
                    or (game.get("queue") or {}).get("id") != current["gameData"]["queue"]["id"]
                    or type(key[3]) is not int or key[3] <= 0):
                return None, False
            draft = self.query_draft() or {}
            current_id = draft.get("gameId")
            # Champ-select is authoritative here: gameflow can retain the last
            # match ID until the next game starts. Missing IDs still use the
            # conservative gameflow fallback; another explicit draft is refused.
            if current_id not in (None, 0):
                if current_id != key[3]:
                    return None, False
                binding = self.draft_flow_binding
                observed_flow = binding[1] if binding and binding[0] == (self.flow_generation, key[3]) else None
                if game_id not in (None, 0, key[3], observed_flow):
                    return None, False
            elif game_id not in (None, 0, key[3]):
                return None, False
            if (self.lcu.port, self.lcu.token) != connection:
                return None, False
            target = self.draft_target(draft, game_id=game_id)
            if not target or target[0] != key or not draft_maps_match(flow, draft):
                return None, False
            return draft, target[1]

        def confirmed_draft():
            available = self.available_builds()
            selected = available.get(choice) if choice is not None else next(iter(available.values()), None)
            if (self.closed or self.catalog is not catalog or self.build_key != key
                    or selected is not build or build_revision(build) != selected_revision):
                return None
            draft, locked = pick(self.query_session())
            return draft if locked else None

        draft, locked = pick(current)
        if draft is None:
            return {"results": ["Не удалось подтвердить исходный драфт. Проверьте клиент LoL."]}
        if not locked:
            return {"results": ["Сначала зафиксируйте этого чемпиона."]}
        if selected_parts and not restore and not revision:
            return {"results": ["Автоимпорт отменён. Не удалось подтвердить сборку или карту."]}
        version_client = copy(self.lcu)
        game_patch = read_game_patch(version_client)
        if (self.lcu.port, self.lcu.token) != connection:
            return {"results": ["Подключение к клиенту LoL изменилось. Проверьте текущий драфт."]}
        if (version_client.port, version_client.token) == connection:
            self.remember_game_patch(connection, game_patch)
        if selected_parts and not restore and (not normalize_patch(build.get("patch")) or not self.game_patch):
            return {"results": ["Патч не подтверждён. Проверьте сборку и примените её вручную."]}
        compatibility = check_build(catalog, build, champion=key[0], role=key[1], parts=parts,
                                    game_patch=self.game_patch)

        def denied(part):
            title = {'runes': 'Руны', 'items': 'Предметы', 'spells': 'Заклинания'}[part]
            return title + ': ' + ' '.join(compatibility['parts'][part]['errors'])
        results = []
        if "spells" in parts:
            if not compatibility["parts"]["spells"]["ok"]:
                results.append(denied("spells"))
            elif not build.get("spellNames"):
                results.append("Источнику не удалось подтвердить пару заклинаний.")
            else:
                try:
                    applied = self.lcu.set_spells(*build["spells"], draft_session=confirmed_draft)
                except SOURCE_ERRORS:
                    applied = False
                results.append("Заклинания применены" if applied else "Заклинания не применены")
        if "runes" in parts:
            if restore and self.rune_guard and restore in ("before", "selected"):
                saved = (self.rune_guard.open(self.lcu, key) or {}).get(restore)
                if not saved or not confirmed_draft() or not self.game_patch:
                    return {"results": ["Нет подтверждённой копии для этого драфта."]}
                runes = self.lcu.set_runes(saved["name"].removeprefix("LoL Helper: "), saved["primary"], saved["secondary"],
                                          saved["ids"][:6], saved["ids"][6:], draft_session=confirmed_draft)
                if runes:
                    self.rune_guard.save(dict(self.rune_guard.saved, selected=saved))
                return {"results": ["Страница восстановлена" if runes else "Не удалось восстановить страницу."]}
            if not compatibility["parts"]["runes"]["ok"]:
                results.append(denied("runes"))
            elif build.get("canImportRunes", True):
                variant = build["variant"]
                runes = False
                try:
                    if self.rune_guard and not self.rune_guard.capture(self.lcu, key):
                        results.append("Не удалось проверить страницу перед импортом.")
                    else:
                        runes = self.lcu.set_runes(key[0], variant["prim"], variant["sec"], variant["perks"],
                                                  variant["shards"], draft_session=confirmed_draft,
                                                  repair_target=self.rune_guard.repair_target if self.rune_guard else None)
                        if runes and self.rune_guard:
                            self.rune_guard.remember(key, variant)
                except SOURCE_ERRORS:
                    if runes:
                        results.append("Не удалось сохранить копию рун.")
                message = "Руны применены" if runes else "Руны не применены"
                results.append(message + " (Riot)" if build.get("riotFallback") else message)
        if "items" not in parts:
            return {"results": results, "compatibility": compatibility}
        if not compatibility['parts']['items']['ok']:
            results.append(denied('items'))
            return {'results': results, 'compatibility': compatibility}
        if not confirmed_draft():
            return {"results": [*results, "Подтверждение драфта потеряно. Набор предметов не добавлен."],
                    'compatibility': compatibility}
        saved = []
        try:
            items = self.lcu.set_items(None, key[2], build["sets"], None, 11, draft_session=confirmed_draft,
                                       on_saved=lambda owner, page: saved.append((owner, page)))
        except SOURCE_ERRORS:
            items = False
        report = {"results": results, "compatibility": compatibility, "itemsSaved": bool(items)}
        if items and saved:
            owner, page = saved[0]
            root = self.lcu.install_dir

            def same_pick():
                try:
                    user = self.lcu.call("/lol-summoner/v1/current-summoner") or {}
                    return ((user.get("summonerId") or user.get("accountId")) == owner
                            and confirmed_draft() and self.lcu.install_dir == root)
                except SOURCE_ERRORS:
                    return False

            priority = shop_items.prepare(root, key, page, same_pick)
            report["shopPriority"] = priority
            results.append({
                "prepared": "Набор добавлен с приоритетом в магазине",
                "conflict": "Набор добавлен. Файл приоритета занят или изменён.",
                "cancelled": "Набор добавлен. Драфт изменился до назначения приоритета.",
                "unavailable": "Набор добавлен. Не удалось задать приоритет в магазине.",
            }[priority["status"]])
            return report
        if not items and getattr(self.lcu, "last_error", "") == lcu.ITEM_SETS_CHANGED:
            results.append(lcu.ITEM_SETS_CHANGED)
        else:
            results.append("Набор предметов добавлен" if items else "Набор предметов не добавлен")
        return report


def draft_maps_match(flow, draft):
    """Рейтинговые очереди играются на карте 11. Отдельные поля LCU могут отсутствовать."""
    game = flow.get("gameData") or {}
    queue = game.get("queue") or {}
    arena = flow.get("map")
    if arena is not None and not isinstance(arena, dict):
        return False
    ids = (queue.get("mapId"), (arena or {}).get("id"), game.get("mapId"), draft.get("mapId"))
    return all(value is None or (type(value) is int and value == 11) for value in ids)


def build_revision(build):
    return sha256(json.dumps(build, sort_keys=True).encode()).hexdigest()


def public_builds(builds, catalog, *, champion, role, game_patch, revisions=False):
    visible = {}
    for key, build in (builds or {}).items():
        row = {name: value for name, value in build.items() if name not in {"variant", "sets", "spells"}}
        row["compatibility"] = check_build(catalog, build, champion=champion, role=role, game_patch=game_patch)
        if revisions:
            row["revision"] = build_revision(build)
        visible[key] = row
    return visible


def serve():
    companion = Companion()
    for line in sys.stdin.buffer:
        request = {}
        try:
            request = json.loads(line)
            if request["action"] == "snapshot":
                result = companion.snapshot()
            elif request["action"] == "export":
                result = companion.export(request.get("draftKey"))
            else:
                result = {"error": "Неизвестное действие."}
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            result = {"error": "Клиент LoL временно недоступен."}
        sys.stdout.buffer.write((json.dumps({"id": request.get("id"), **result}, ensure_ascii=False) + "\n").encode())
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path)
    args = parser.parse_args()
    if args.catalog:
        catalog = read_catalog()
        try:
            catalog = catalog_with_spell_modes(catalog)
        except SOURCE_ERRORS:
            pass
        args.catalog.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
    else:
        serve()
