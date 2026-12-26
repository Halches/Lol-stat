"""Aggregate damage and draft options for champions visible in champion select."""

from collections import OrderedDict
from math import isfinite
from types import SimpleNamespace

import core
from desktop.task_queue import QueueExecutor


LANE_ROLES = {lane: role for role, lane in core.LOLA_LANE.items()}
DAMAGE_TYPES = ("physical", "magic", "true")
TEAM_COLUMNS = ["id", "wr", "d1", "d2", "pr", "n"]
SUGGESTION_LIMIT = 5
SOURCE_ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError)


def fetch_damage(catalog, champion, cid, role, fetch_build):
    raw = fetch_build(catalog, champion, role, cid)
    if raw is None:
        return None
    header = raw["header"]
    lane = LANE_ROLES.get(header.get("lane"))
    damage = header.get("damage") or {}
    values = [damage.get(kind) for kind in DAMAGE_TYPES]
    if not all(type(v) in (float, int) and isfinite(v) and v >= 0 for v in values) or not any(values):
        values = []
    if not lane or (role and role != lane):
        return None
    return {"damage": values, "games": header.get("n"), "role": lane}


def fetch_suggestions(catalog, side, champion, cid, role, fetch_json):
    """Компактные ответы доступны и при обрыве полной сборки."""
    version = ".".join(catalog["patch"].split(".")[:2])
    data = SimpleNamespace(ids=catalog["ids"])

    def request(endpoint, lane):
        url = core.lola_api(endpoint, champion, lane, "euw", patch=version)
        if endpoint == "counter":
            url += "&vslane=" + core.LOLA_LANE.get(lane, "all")
        response = fetch_json(url)
        if not core.lola_euw_sample(response) or (response.get("response") or {}).get("valid") is not True:
            return None
        for context in (response.get("stats"), response.get("header")):
            if context is not None and (not isinstance(context, dict)
                    or ("cid" in context and str(context["cid"]) != str(cid))
                    or ("lane" in context and lane and context["lane"] != core.LOLA_LANE[lane])
                    or ("queue" in context and context["queue"] != 420)
                    or ("patch" in context and context["patch"] != version)):
                return None
        return response

    # При скрытой позиции counter возвращает подтверждённую типичную линию.
    if side == "enemies" or role is None:
        response = request("counter", role)
        stats = (response or {}).get("stats") or {}
        header = (response or {}).get("header") or {}
        expected = core.LOLA_LANE[role] if role else stats.get("defaultLane")
        if (not isinstance(expected, str) or expected not in LANE_ROLES or str(stats.get("cid")) != str(cid)
                or stats.get("lane") != expected or stats.get("vsLane") != expected
                or header.get("lane", expected) != expected or header.get("vsLane", expected) != expected
                or (not role and header.get("defaultLane", expected) != expected)):
            return None
        role = LANE_ROLES[expected]
    if side == "enemies":
        if not isinstance(response.get("counters"), list):
            return None
        pairs = ((role, opponent, 100 - rate, -edge, games) for opponent, (rate, edge, games)
                 in core.lola_counters(response, data).items())
    else:
        response = request("build-team", role)
        if (not response or not isinstance(response.get("team"), dict)
                or response.get("team_h", TEAM_COLUMNS) != TEAM_COLUMNS):
            return None
        pairs = ((other_role, partner, rate, edge, games) for (other_role, partner), (rate, edge, games)
                 in core.lola_team(response, data).items())
    rows = sorted((item for item in pairs if item[3] > 0), key=lambda item: (item[3], item[4]), reverse=True)
    return {"role": role, "suggestions": rows}


def available_suggestions(rows, names, unavailable, own_role=None):
    options = []
    seen = set(unavailable)
    for role, key, rate, edge, games in rows:
        if key in seen or (own_role and role != own_role):
            continue
        seen.add(key)
        options.append({"championKey": key, "name": names.get(key, key), "role": role,
                        "winRate": rate, "edge": edge, "games": games})
        if len(options) == SUGGESTION_LIMIT:
            break
    return options


class DraftStats:
    def __init__(self, fetch_build, fetch_json):
        self.fetch_build = fetch_build
        self.fetch_json = fetch_json
        self.executor = QueueExecutor(max_workers=4, priority=50)
        self.jobs = {}
        self.cache = OrderedDict()

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    def apply(self, roster, catalog, unavailable, now):
        ids = {key: cid for cid, key in catalog["ids"].items()}
        cards = {(catalog["patch"], side, card["championKey"], card.get("manualRole") or card.get("effectiveRole") or card["role"]): card
                 for side in ("allies", "enemies") for card in roster[side] if card["championKey"] in ids}
        own_role = next((card.get("manualRole") or card.get("effectiveRole") or card["role"]
                         for card in roster["allies"] if card["local"]), None)
        for key, job in tuple(self.jobs.items()):
            if job.done():
                del self.jobs[key]
                try:
                    result = job.result()
                except SOURCE_ERRORS:
                    result = None
                lifetime = 1800 if result else 30
                self.cache[key] = now + lifetime, result
                self.cache.move_to_end(key)
                if len(self.cache) > 288:
                    self.cache.popitem(last=False)
            elif key[1] not in cards and job.cancel():
                del self.jobs[key]

        # Резервируем место для новых пиков, даже если две большие загрузки зависли.
        for kind in ("options", "damage"):
            for key in cards:
                job_key = kind, key
                if len(self.jobs) >= 4 or (kind == "damage" and sum(k[0] == "damage" for k in self.jobs) >= 2):
                    break
                if job_key in self.jobs or now < self.cache.get(job_key, (0, None))[0]:
                    continue
                _, side, champion, role = key
                if kind == "options":
                    job = self.executor.submit(fetch_suggestions, catalog, side, champion, ids[champion],
                                               role, self.fetch_json)
                else:
                    job = self.executor.submit(fetch_damage, catalog, champion, ids[champion], role, self.fetch_build)
                self.jobs[job_key] = job

        for key, card in cards.items():
            _, side, champion, role = key
            expires, options = self.cache.get(("options", key), (0, None))
            _, details = self.cache.get(("damage", key), (0, None))
            role = (options or details or {}).get("role", role)
            if not details or details["role"] != role:
                details = {}
            partner_role = own_role if side == "allies" and own_role != role else None
            choices = available_suggestions(options["suggestions"] if options else [], catalog["names"],
                                            unavailable | {champion}, partner_role)
            status = "ready" if options else "loading" if now >= expires else "unavailable"
            card["insights"] = {"status": status, "damage": details.get("damage", []),
                                "games": details.get("games"), "role": role,
                                "suggestions": choices, "partnerRole": partner_role}
