"""Показатели карточек Ущелья. Все интервалы идут по часам матча."""
from collections import Counter
import math

import core
from rank_labels import TIER_RU
from .build_compatibility import normalize_patch
from .quick_buy import remaining_price
from .voice_catalog import ROLES
from .voice_rules import valid_number


def upcoming(game, advance=None, duration=0):
    """Ближайшее подтверждённое расписанием появление или начало окна оповещения."""
    schedule = game.objectives(practice=True)
    candidates = []
    for index, (key, name) in enumerate((
        ("dragon", schedule.get("dragon_name", "Дракон")), ("grubs", "Личинки Бездны"),
        ("baron", "Барон Нашор"), ("herald", "Герольд"),
    )):
        spawn = schedule.get(key)
        if spawn is None:
            continue
        left = spawn - game.t
        if (left > 0 if advance is None else max(0, advance - duration) < left <= advance):
            candidates.append((left, index, key, name, spawn))
    if not candidates:
        return None
    left, index, key, name, spawn = min(candidates)
    return dict(kind=key, name=name, icon=index, spawn=spawn, seconds=math.ceil(left))


def objective_alert(game, advance, duration):
    if not advance or game.mode not in ("CLASSIC", "PRACTICETOOL"):
        return None
    return upcoming(game, advance, duration)


def role_metrics(game, practice):
    me = game.me
    own = next((raw.get("scores") or {} for raw, player in zip(game.raw["allPlayers"], game.players)
                if player is me), {})
    result = {"scoreKnown": all(type(own.get(key)) is int and own[key] >= 0
                                for key in ("kills", "deaths", "assists"))}
    if me["ward_known"] and valid_number(me["ward"]) and me["ward"] >= 0:
        result["vision"] = round(me["ward"], 1)
    allies = [p.get("scores") or {} for p in game.raw["allPlayers"] if p["team"] == game.my_team]
    if (not practice and len(allies) == 5 and game.enemies
            and len({p["riot"] for p in game.allies if p["riot"]}) == 5
            and all(type(s.get("kills")) is int and s["kills"] >= 0 for s in allies)
            and type(me["a"]) is int and me["a"] >= 0):
        kills = sum(s["kills"] for s in allies)
        if kills and "assists" in own and me["k"] + me["a"] <= kills:
            result["participation"] = round(100 * (me["k"] + me["a"]) / kills)
    return result


def lane_comparison(game, names):
    if not game.opp or sum(p["pos"] == game.role for p in game.allies) != 1:
        return None
    def participant(p):
        return dict(champion=p["c"], name=names.get(p["c"], p["c"]), cs=p["cs"],
                    level=p["lvl"], items=p["igold"])
    me, opponent = map(participant, (game.me, game.opp))
    delta = {key: me[key] - opponent[key] if None not in (me[key], opponent[key]) else None
             for key in ("cs", "level", "items")}
    return dict(role=game.role, me=me, opponent=opponent, delta=delta)


def draft_item(game, catalog, build, game_patch=None):
    """Проверяем именно зафиксированную в драфте сборку, без подбора другой при ошибке."""
    if not build or build.get("championKey") != game.me["c"] or not game.role or build.get("itemHeading"):
        return None
    if build.get("role") not in (game.role, ROLES[game.role], core.ROLE_RU[game.role]):
        return None
    check = ((build.get("compatibility") or {}).get("parts") or {}).get("items") or {}
    patch = normalize_patch(catalog.get("patch"))
    if (check.get("ok") is not True or build.get("mapId", 11) != 11 or not patch
            or normalize_patch(build.get("patch")) != patch
            or game_patch and normalize_patch(game_patch) != patch):
        return None
    owned = Counter(map(str, game.me["items"]))
    for entry in build.get("items") or ():
        item = entry.get("id") if isinstance(entry, dict) else None
        if type(item) is not int or str(item) not in catalog["items"]:
            return None
        if not owned[str(item)]:
            return item
        owned[str(item)] -= 1
    return None


def purchase_card(game, catalog, build, quick_buy, source, game_patch):
    screen = source == "quick_buy"
    if screen and (not quick_buy or quick_buy.get("state") != "ready"):
        return None
    item = quick_buy.get("item") if screen else draft_item(game, catalog, build, game_patch)
    items = catalog.get("items", {})
    if not item or str(item) not in items:
        return None
    credited = []
    cost = remaining_price(item, game.me["items"], items, credited=credited)
    if not valid_number(cost) or cost < 0:
        return None
    entry = items[str(item)]
    name = entry.get("n") or entry.get("name") or str(item)
    missing = max(0, math.ceil(cost - game.gold))
    title = "Выбрано в магазине" if screen else "Дальше по сборке"
    parts = [(items.get(k) or {}).get("n") or k for k in credited]
    provider = title if screen else build.get("source") or title
    lines = [name, f"Осталось заплатить {cost:.0f} · не хватает {missing}", provider]
    if parts:
        lines.append("В наличии · " + ", ".join(parts))
    return {"title": title, "lines": lines,
            "visual": dict(version=catalog.get("patch"), item=item, name=name, price=missing, remaining=cost,
                           components=parts, provider=provider, gold=game.gold, source=source, progress=min(1, game.gold / cost) if cost else 1,
                           confidence=quick_buy.get("confidence") if screen else None)}


def tier_stats(raw, patch, champion_id, role, tier):
    """Lolalytics даёт средние за весь матч. Не делим их на предполагаемую длительность."""
    header = raw.get("header") or {}
    if ((raw.get("response") or {}).get("valid") is not True or header.get("patch") != patch
            or str(header.get("cid")) != str(champion_id) or header.get("queue") != 420
            or header.get("lane") != core.LOLA_LANE[role] or not valid_number(header.get("n"))
            or header["n"] < 1):
        return None
    rows = ((raw.get("sidebar") or {}).get("stats") or {}).get("stats") or []
    values = {row[0]: row[2] for row in rows if isinstance(row, list) and len(row) >= 3
              and valid_number(row[2]) and row[2] >= 0}
    if not all(key in values for key in ("kills", "deaths", "assists", "minions", "jungleCS", "gold")):
        return None
    kda = (values["kills"] + values["assists"]) / values["deaths"] if values["deaths"] else None
    return dict(tier=tier, name=TIER_RU[tier], games=header["n"], patch=patch, role=role,
                cs=round(values["minions"] + values["jungleCS"], 1), gold=round(values["gold"]),
                kda=round(kda, 1) if kda is not None else None, source="Lolalytics · EUW · Solo/Duo")


def fetch_tier(patch, champion, champion_id, role, tier):
    from .worker import get_json
    url = core.lola_api("build-full", champion, role, "euw").replace("patch=30", "patch=" + patch)
    url = url.replace("tier=emerald_plus", "tier=" + tier.lower())
    return tier_stats(get_json(url), patch, champion_id, role, tier)
