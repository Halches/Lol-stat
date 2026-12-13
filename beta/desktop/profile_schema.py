"""Содержимое локального журнала. Не переносим произвольные вложенные данные клиента."""
import re
from math import isfinite

from match_history import journal_profile


def integer(value):
    if type(value) is int and 0 <= value < 4_102_444_800_000:
        return value
    raise ValueError


def stat(value):
    if type(value) in (int, float) and -10**9 < value < 10**9 and isfinite(value):
        return value
    raise ValueError


def seconds(value):
    if integer(value) <= 86400:
        return value
    raise ValueError


def text(value):
    if isinstance(value, str) and len(value) <= 128 and value.isprintable():
        return value
    raise ValueError


def flag(value):
    if type(value) is bool:
        return value
    raise ValueError


def fields(data, schema, required=()):
    if not isinstance(data, dict) or any(data.get(key) is None for key in required):
        raise ValueError
    return {key: convert(data[key]) if data[key] is not None else None
            for key, convert in schema.items() if key in data}


def vector(items, convert, limit, *, exact=False):
    if not isinstance(items, (list, tuple)) or len(items) > limit or exact and len(items) != limit:
        raise ValueError
    return [convert(item) for item in items]


def names(items):
    return vector(items, text, 16)


def pair(items):
    return vector(items, integer, 2, exact=True)


def review(data):
    if not isinstance(data, dict) or data.get("schema") != 2:
        return None
    point = dict.fromkeys(("cs", "diff", "gold", "deaths", "vision", "wards", "cleared"), stat)
    point["sec"] = seconds
    event = {"sec": seconds, "name": text}
    moment = {"title": text, "field": text, "change": stat, "start": seconds, "end": seconds,
              "events": lambda rows: vector(rows, lambda row: fields(row, event, event), 256)}
    capture = {"sec": seconds, "name": text, "change": stat, "start": seconds, "end": seconds, "towers": integer}
    frame = {"sec": seconds, "team": stat, "lane": stat}
    result = fields(data, {"schema": integer, "opponent": text, "role": text, "name": text, "allies": names,
                           "d14": stat})
    result["points"] = fields(data.get("points", {}), {k: lambda row: fields(row, point) for k in ("10", "15")})
    if any(p is None for p in result["points"].values()):
        raise ValueError
    result["series"] = vector(data.get("series", []), lambda row: fields(row, frame, ("sec",)), 1024)
    result["objects"] = vector(data.get("objects", []), lambda row: fields(row, capture, capture), 256)
    result["moments"] = vector(data.get("moments", []), lambda row: fields(row, moment, moment), 16)
    if any(row["field"] not in ("team", "lane") for row in result["moments"]):
        raise ValueError
    return result


def match(row):
    result = fields(row, {"id": text, "playedAt": integer, "queue": integer, "champion": text,
                          "portrait": text, "assetVersion": text, "win": flag, "remake": flag, "allies": names,
                          "position": text, "vision": stat, "duration": seconds, "cs": stat, "damage": stat,
                          "kda": lambda xs: vector(xs, lambda x: stat(x) if x is not None else None, 3, exact=True)},
                    ("id", "playedAt", "queue"))
    if not re.fullmatch(r"EUW1_[0-9]{1,20}", result["id"]):
        raise ValueError
    if result["queue"] > 100_000:
        raise ValueError
    if row.get("review"):
        try:
            if report := review(row["review"]):
                result["review"] = report
        except (ValueError, TypeError):
            pass  # Повреждённый разбор можно получить заново при подключении.
    return result


def clean_profile(data):
    if not isinstance(data, dict) or not isinstance(data.get("matches"), list):
        raise ValueError
    original = data
    data = journal_profile(data)
    result = fields(data, {"_accountKey": text, "historyAvailable": flag, "historyHasMore": flag,
                           "historyInterrupted": flag, "range": pair, "assetVersion": text}, ("_accountKey",))
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", result["_accountKey"]):
        raise ValueError
    result["profile"] = fields(data["profile"], {"riot": text, "level": integer, "icon": integer}, ("riot",))
    if not result["profile"]["riot"]:
        raise ValueError
    result["matches"] = vector(data["matches"], match, 5000)
    if len({row["id"] for row in result["matches"]}) != len(result["matches"]):
        raise ValueError
    rank = {"state": text, "tier": text, "div": text, "lp": integer, "w": integer, "l": integer}
    week = {"wins": integer, "games": integer, "complete": flag}
    for key, convert in (("ranks", lambda row: fields(row, rank)), ("weekly", lambda row: fields(row, week)),
                         ("trend", lambda rows: vector(rows, pair, 2000))):
        result[key] = fields(data[key], dict.fromkeys(("solo", "flex"), convert))
        if any(row is None for row in result[key].values()):
            raise ValueError
    for row in result["weekly"].values():
        if row.get("games") and (type(row.get("wins")) is not int or row["wins"] > row["games"]):
            raise ValueError
    if result.get("range") is None:
        result.pop("range", None)
    if data.get("mastery") is not None:
        entry = {"champion": text, "name": text, "level": integer, "points": integer}
        result["mastery"] = vector(data["mastery"], lambda row: fields(row, entry, entry), 512)
    month = fields(original["month"], {"year": integer, "month": integer, "today": integer, "available": flag,
                                   "complete": flag, "firstKnownDay": integer})
    if original["month"]:
        if not (1 <= month["month"] <= 12 and 1 <= month["year"] <= 9999
                and 1 <= month["today"] <= 31 and 1 <= month.get("firstKnownDay", 1) <= 32):
            raise ValueError
        days = data["month"].get("days", {})
        if not isinstance(days, dict):
            raise ValueError
        month["days"] = {int(k): integer(v) for k, v in days.items()
                         if re.fullmatch(r"[0-9]{1,2}", str(k)) and 1 <= int(k) <= 31}
    result["month"] = month
    return result
