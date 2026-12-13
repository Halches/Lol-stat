"""Разбор по кадрам клиента. Пропуски статистики не считаются нулём."""
from hashlib import sha256
from statistics import median
import time

import core
import player_traits

OBJECTS = {"BARON_NASHOR": "Барон", "DRAGON": "Дракон", "RIFTHERALD": "Герольд", "HORDE": "Личинки"}
GOALS = {"cs": "70 миньонов к 10-й минуте", "safe": "До 14-й минуты не больше одной смерти",
         "vision": "Не менее 1 очка обзора в минуту"}


def number(n):
    return type(n) in (float, int) and 0 <= n < 10**9


def eligible(row):
    return (row.get("queue") in (420, 440) and (row.get("duration") or 0) >= 600
            and not row.get("remake") and type(row.get("win")) is bool)


def position(player):
    role = player.get("teamPosition") or player.get("individualPosition")
    if role in ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"):
        return role
    tl = player.get("timeline") or {}
    if tl.get("lane") in ("BOTTOM", "BOT") and tl.get("role") not in ("DUO_CARRY", "DUO_SUPPORT", "SUPPORT", "CARRY"):
        return ""
    return core.lcu_pos(player)


def load_review(client, key, row, catalog):
    puuid = (client.me() or {}).get("puuid")
    if not puuid or sha256(puuid.encode()).hexdigest() != key:
        return None
    gid = int(row["id"].removeprefix("EUW1_"))
    game = client.game(gid)
    if not game or game.get("gameId") != gid or game.get("queueId") != row["queue"]:
        return None
    timeline = client.timeline(gid)
    if not timeline or timeline.get("gameId", gid) != gid:
        return None
    return review(game, timeline, puuid, catalog)


def event_count(frames, until, pid, kind, actor):
    # Кадр конца периода может идти немного позже минутной отметки.
    previous = None
    total = 0
    for frame in frames:
        stamp = frame["timestamp"]
        if ((previous is None and stamp > 60000) or
                (previous is not None and not 0 < stamp - previous <= 90000) or
                not isinstance(frame.get("events"), list)):
            return None
        for event in frame["events"]:
            if not isinstance(event, dict):
                return None
            if event.get("type") != kind:
                continue
            if not number(event.get("timestamp")) or type(event.get(actor)) is not int:
                return None
            if event["timestamp"] <= until and event[actor] == pid:
                if kind.startswith("WARD_") and event.get("wardType") in ("UNDEFINED", "UNKNOWN"):
                    continue
                total += 1
        if stamp >= until:
            return total
        previous = stamp
    return None


def review(game, timeline, puuid, catalog):
    pid = core.game_pid(game, puuid)
    players = {p["participantId"]: p for p in game.get("participants", [])}
    me = players.get(pid)
    if not me or me.get("teamId") not in (100, 200) or game.get("gameDuration", 0) < 600:
        return None
    side = me["teamId"]
    role = position(me)
    foes = [i for i, p in players.items() if role and p.get("teamId") == 300-side and position(p) == role]
    other = foes[0] if len(foes) == 1 else None
    opponent = catalog.get("ids", {}).get(str(players[other]["championId"])) if other else None
    frames = sorted((f for f in timeline.get("frames", []) if number(f.get("timestamp"))),
                    key=lambda f: f["timestamp"])
    if not frames:
        return None
    details = player_traits.detail_metrics(game, timeline, puuid)
    result = dict(schema=2, opponent=opponent, role=role, name=catalog.get("names", {}).get(opponent, opponent),
                  allies=[catalog["ids"][str(p.get("championId"))] for i, p in players.items()
                          if i != pid and p.get("teamId") == side and str(p.get("championId")) in catalog.get("ids", {})],
                  d14=details.get("d14"), points={}, series=[], moments=[], objects=[])
    complete = (len(players) == 10 and all(sum(p.get("teamId") == team for p in players.values()) == 5
                                           for team in (100, 200)))
    events, towers, captures = [], [], []
    for frame in frames:
        sec = frame["timestamp"] // 1000
        mine, enemy = core.frame_of(frame, pid), core.frame_of(frame, other) if other else {}
        ag, bg = mine.get("totalGold"), enemy.get("totalGold")
        lane = ag - bg if number(ag) and number(bg) else None
        gold = {i: core.frame_of(frame, i).get("totalGold") for i in players}
        lead = sum(v if players[i]["teamId"] == side else -v for i, v in gold.items()) if (
            complete and all(number(v) for v in gold.values())) else None
        result["series"].append(dict(sec=sec, team=lead, lane=lane))
        for minute in (10, 15):
            if abs(sec - 60 * minute) <= 5 and game.get("gameDuration", 0) >= minute * 60:
                def farm(row):
                    a, b = row.get("minionsKilled"), row.get("jungleMinionsKilled")
                    return a+b if number(a) and number(b) else None
                cs, their = farm(mine), farm(enemy)
                result["points"][str(minute)] = dict(cs=cs, gold=lane, sec=sec,
                    diff=cs-their if cs is not None and their is not None else None)
        for event in frame.get("events") or []:
            if not isinstance(event, dict) or not number(event.get("timestamp")):
                continue
            t = event["timestamp"] // 1000
            kind = event.get("type")
            if kind == "BUILDING_KILL" and event.get("buildingType") == "TOWER_BUILDING" and event.get("teamId") in (100, 200):
                ours = event["teamId"] != side
                if ours:
                    towers.append(t)
                events.append((t, "Взяли башню" if ours else "Потеряли башню"))
            elif kind == "ELITE_MONSTER_KILL" and event.get("monsterType") in OBJECTS:
                name = OBJECTS[event["monsterType"]]
                team = event.get("killerTeamId") or players.get(event.get("killerId"), {}).get("teamId")
                if team == side:
                    captures.append((t, name))
                if team in (100, 200):
                    events.append((t, ("Взяли · " if team == side else "Соперник · ") + name))
            elif kind == "CHAMPION_KILL":
                if event.get("victimId") == pid:
                    events.append((t, "Твоя смерть"))
                elif event.get("killerId") == pid or pid in (event.get("assistingParticipantIds") or []):
                    events.append((t, "Твоё участие в убийстве"))
    for minute, point in result["points"].items():
        until = int(minute) * 60000
        point["deaths"] = event_count(frames, until, pid, "CHAMPION_KILL", "victimId")
        if role == "UTILITY":
            point["wards"] = event_count(frames, until, pid, "WARD_PLACED", "creatorId")
            point["cleared"] = event_count(frames, until, pid, "WARD_KILL", "killerId")
            vision = next((core.frame_of(f, pid).get("visionScore") for f in frames
                           if f["timestamp"] // 1000 == point["sec"]), None)
            point["vision"] = vision if number(vision) else None
    series = result["series"]
    for field, direction, title in (("team", -1, "Потеря преимущества"), ("team", 1, "Прирост перевеса"),
                                     ("lane", 0, "На линии")):
        candidates = []
        for a, b in zip(series, series[2:]):
            if a[field] is None or b[field] is None or not 110 <= b["sec"] - a["sec"] <= 130:
                continue
            change = b[field] - a[field]
            if (not change or (direction and direction * change <= 0) or (not direction and b["sec"] > 905)
                    or direction == -1 and a[field] <= 0):
                continue
            candidates.append(dict(start=a["sec"], end=b["sec"], change=change, field=field, title=title,
                                   events=[dict(sec=t, name=s) for t, s in events if a["sec"] < t <= b["sec"]]))
        if candidates:
            result["moments"].append(max(candidates, key=lambda item: abs(item["change"])))
    last_grub = None
    for t, name in sorted(captures):
        if name == OBJECTS["HORDE"]:
            if last_grub is not None and t - last_grub <= 90:
                continue
            last_grub = t
        end = min(t + 180, game["gameDuration"])
        window = [s for s in series if t <= s["sec"] <= end and s["team"] is not None]
        if (len(window) < 2 or window[0]["sec"] - t > 65
                or any(b["sec"] - a["sec"] > 90 for a, b in zip(window, window[1:]))):
            continue
        a, b = window[0], window[-1]
        if not all(isinstance(f.get("events"), list) for f in frames if t*1000 <= f["timestamp"] <= (end+65)*1000):
            continue
        result["objects"].append(dict(sec=t, name=name, start=a["sec"], end=b["sec"],
                                     change=b["team"]-a["team"], towers=sum(a["sec"] < x <= b["sec"] for x in towers)))
    return result


def group(row):
    return row.get("queue"), (row.get("review") or {}).get("role") or row.get("position")


def checkpoint(row, minute):
    return (row.get("review") or {}).get("points", {}).get(str(minute), {})


def matchup(rows, champion, opponent, queue, role):
    if not opponent or not role:
        return []
    return [dict(id=r["id"], playedAt=r.get("playedAt"), win=r["win"],
                 checkpoint10=checkpoint(r, 10), moments=(r.get("review") or {}).get("moments", []), d14=r["review"].get("d14"), **checkpoint(r, 15))
            for r in rows if eligible(r) and r.get("portrait") == champion and group(r) == (queue, role)
            and (r.get("review") or {}).get("opponent") == opponent]


def comparison_points(rows, queue, role, *, extended=False):
    same = sorted((r for r in rows if eligible(r) and role and group(r) == (queue, role)),
                  key=lambda r: r.get("playedAt") or 0, reverse=True)
    values = {}
    fields = ["cs"]
    if extended:
        fields.append("deaths")
        if role == "UTILITY":
            fields.extend(("vision", "wards", "cleared"))
    for minute in (10, 15):
        metrics = {}
        for key in fields:
            observations = [checkpoint(r, minute).get(key) for r in same]
            sample = [v for v in observations if number(v)][:10]
            if sample:
                metrics[key] = dict(median=median(sample), count=len(sample))
        if metrics:
            values[str(minute)] = metrics if extended else metrics["cs"]
    return values


def object_comparison(target, older):
    duration = target["end"] - target["start"]
    sample = []
    for row in older:
        candidates = [obj for obj in (row.get("review") or {}).get("objects", [])
                      if target["name"] == obj["name"] and abs(obj["end"] - obj["start"] - duration) <= 10
                      and abs(obj["sec"] - target["sec"]) <= 300]
        if candidates:
            closest = min(candidates, key=lambda obj: abs(obj["sec"] - target["sec"]))
            sample.append(dict(id=row["id"], **closest))
        if len(sample) == 10:
            break
    result = dict(target, examples=sample)
    if sample:
        result.update(medianChange=median(x["change"] for x in sample),
                      medianTowers=median(x["towers"] for x in sample))
    return result


def evaluate_goal(row, key):
    if key == "safe":
        n = (row.get("review") or {}).get("d14")
        return n <= 1 if number(n) else None
    if key == "vision":
        n = row.get("vision")
        return n*60 >= row["duration"] if number(n) else None
    n = checkpoint(row, 10).get("cs")
    return n >= 70 if number(n) else None


def insights(rows, selected, now=None):
    q, role = group(selected)
    same = [r for r in rows if eligible(r) and role and group(r) == (q, role)]
    report = selected.get("review") or {}
    values = {"matchup": matchup(same, selected.get("portrait"), report.get("opponent"), q, role),
              "baseline": {}, "week": {}}
    same.sort(key=lambda r: r["playedAt"], reverse=True)
    older = [r for r in same if r["playedAt"] < selected["playedAt"] and r["id"] != selected["id"]]
    values["benchmarks"] = comparison_points(older, q, role, extended=True)
    values["baseline"] = {key: point["cs"] for key, point in values["benchmarks"].items() if "cs" in point}
    values["objectComparisons"] = [object_comparison(obj, older) for obj in report.get("objects", [])]
    end = now if now is not None else int(time.time() * 1000)
    week = 604800000
    current, previous = ([r for r in same if (i-1)*week <= end-r["playedAt"] < i*week] for i in (1, 2))
    mode = "weeks"
    if min(len(current), len(previous)) < 2:
        available = [r for r in same if 0 < r["playedAt"] <= end]
        count = min(5, len(available) // 2)
        current, previous = available[:count], available[count:2*count]
        mode = "matches"
    if len(current) >= 2 and len(previous) >= 2:
        def mean(items, stat):
            return sum(stat(r) for r in items) / len(items)
        observations = []
        for name, key in (("Фарм/мин", "cs"), ("Обзор/мин", "vision")):
            if all(number(r.get(key)) for r in current+previous):
                observations.append(dict(name=name, change=round(mean(current, lambda r, field=key: r[field]*60/r["duration"])
                                         - mean(previous, lambda r, field=key: r[field]*60/r["duration"]), 2)))
        def early_counts(batch):
            deaths = [(r.get("review") or {}).get("d14") for r in batch]
            measured = [n for n in deaths if number(n)]
            return sum(n >= 2 for n in measured), len(measured)
        danger, measured = early_counts(current)
        previous_danger, previous_measured = early_counts(previous)
        candidates = [(m["change"], r["id"]) for r in current for m in (r.get("review") or {}).get("moments", [])
                      if m["field"] == "team" and m["change"] < 0]
        values["week"] = dict(mode=mode, recentIds=[r["id"] for r in current],
                              previousIds=[r["id"] for r in previous], recent=len(current), previous=len(previous), changes=observations,
                              early=danger, measured=measured, previousEarly=previous_danger,
                              previousMeasured=previous_measured,
                              revisit=min(candidates)[1] if candidates else None)
    return values
