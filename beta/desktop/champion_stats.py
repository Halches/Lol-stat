"""Режимы журнала и данные рейтингов. Внешние запросы не содержат данных игрока."""
from collections import defaultdict
import json
import re

from match_history import history_match

MODES = {
    "ranked": ("Solo/Duo", {420}),
    "mayhem": ("ARAM Mayhem", {2400, 2401, 2403, 2405, 2410}),
    "classic": ("League Classic", set(range(4300, 4312))),
    "aram": ("ARAM", {450}),
    "urf": ("URF", {900, 1900}),
    "arena": ("Арена", {1700, 1710, 1740}),
    "arena3": ("Арена 3 на 3", {1750}),
}
CHAMPIONS = {"all": "Мои чемпионы", "ranked": "Solo/Duo", "classic": "League Classic",
             "mastery": "Мастерство", "synergy": "Синергия",
             **{k: v[0] for k, v in MODES.items() if k not in ("ranked", "classic")}}
SOURCES = {
    "ranked": ("Lolalytics · Изумруд+", "https://lolalytics.com/lol/tierlist/"),
    "aram": ("Lolalytics · все ранги", "https://lolalytics.com/lol/tierlist/aram/?tier=all"),
    "arena": ("Lolalytics · все ранги", "https://lolalytics.com/lol/tierlist/arena/?tier=all"),
    "classic": ("League Classic", "https://leagueclassic.org/tier-list"),
    "urf": ("OP.GG", "https://op.gg/lol/modes/urf"),
    "mayhem": ("OP.GG", "https://op.gg/lol/modes/aram-mayhem"),
}


def mode_matches(matches, mode):
    return [m for m in matches if history_match(m) and (mode == "all" or m["queue"] in MODES[mode][1])]


def mastery_rows(raw, catalog):
    if not isinstance(raw, list):
        return None
    rows = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = catalog["ids"].get(str(item.get("championId")))
        level, points = item.get("championLevel"), item.get("championPoints")
        if key and type(level) is int and level >= 0 and type(points) is int and points > 0:
            rows.append(dict(champion=key, level=level, points=points,
                             name=catalog["names"].get(key, key)))
    return sorted(rows, key=lambda x: -x["points"])


def synergy_rows(matches):
    groups = defaultdict(list)
    for match in mode_matches(matches, "all"):
        if not match.get("portrait") or match.get("remake") or type(match.get("win")) is not bool:
            continue
        for ally in set(match.get("allies") or (match.get("review") or {}).get("allies", [])):
            groups[match["portrait"], ally].append(match)
    rows = []
    for (key, ally), games in groups.items():
        wins = sum(g["win"] for g in games)
        rows.append(dict(champion=key, ally=ally, name=games[0].get("champion") or key,
                         games=len(games), wins=wins, winrate=100 * wins / len(games)))
    return sorted(rows, key=lambda r: (-r["games"], -r["wins"], r["champion"], r["ally"]))


def personal_tiers(matches, mode):
    # Четыре нейтральных результата сглаживают серии из одной-двух игр.
    groups = defaultdict(list)
    for m in mode_matches(matches, mode):
        if m.get("portrait") and type(m.get("win")) is bool and not m.get("remake"):
            groups[m["portrait"]].append(m)
    rows = []
    for key, games in groups.items():
        wins, n = sum(g["win"] for g in games), len(games)
        score = (wins + 2) / (n + 4)
        grade = sum(score < border for border in (.60, .55, .45, .40))
        rows.append(dict(champion=key, name=games[0].get("champion") or key, tier="SABCD"[grade],
                         games=n, winrate=100 * wins / n, score=round(score * 100, 2)))
    return sorted(rows, key=lambda r: (-r["score"], -r["games"], r["name"]))


def _lola(page, mode):
    script = re.search(r'<script\b[^>]*type="qwik/json"[^>]*>(.*?)</script>', page, re.S)
    if not script:
        raise ValueError("Нет рейтинга")
    objects = json.loads(script[1])["objs"]

    def read(ref):
        if not re.fullmatch("[0-9a-z]+!?", ref):
            raise ValueError("Неверный индекс")
        return objects[int(ref.rstrip("!"), 36)]

    records = [o for o in objects if isinstance(o, dict)]
    header = next((o for o in records if "modeName" in o and read(o["page"]) == "tierlist"), None)
    if (not header or read(header["mode"]) != mode or read(header["region"]) != "all"
            or read(header["tier"]) != ("emerald_plus" if mode == "ranked" else "all")):
        raise ValueError("Режим не совпадает")
    rows = []
    for obj in records:
        if "cid" not in obj or "row" not in obj:
            continue
        row = read(obj["row"])
        tier = read(row["tier"])
        if type(tier) is not int or not 1 <= tier <= 15:
            continue
        grade = "SABCD"[(tier - 1) // 3] + ("+", "", "−")[(tier - 1) % 3]
        rows.append((str(read(obj["cid"])), dict(tier=grade, games=read(row["games"]),
                                                 winrate=read(row["wr"]), pickrate=read(row["pr"]),
                                                 lane=read(row["lane"]) if "lane" in row else None)))
    grades = [letter + suffix for letter in "SABCD" for suffix in ("+", "", "−")]
    return "Патч " + read(header["patch"]), sorted(rows, key=lambda pair: grades.index(pair[1]["tier"]))


def _opgg(page, mode):
    name = "ARAM: Mayhem" if mode == "mayhem" else "Ultra Rapid Fire"
    title = re.search(r"<title[^>]*>LoL " + name + r" Tier List Patch (\d+\.\d+)", page)
    if not title:
        raise ValueError("Неизвестный режим")
    rows = []
    for raw in re.findall(r'\{[^{}]{0,480}"tier":\d+,"rank":\d+\}', page.replace('\\"', '"')):
        record = json.loads(raw)
        if "image_url" not in record or "id" not in record or not 1 <= record["tier"] <= 5:
            continue
        row = dict(tier=str(record["tier"]), rank=record["rank"])
        if mode == "urf":
            row.update(winrate=record["win_rate"] * 100, pickrate=record["pick_rate"] * 100)
        rows.append((str(record["id"]), row))
    return "Патч " + title[1], sorted(rows, key=lambda pair: pair[1]["rank"])


def _classic(page):
    stamp = re.search(r'<time datetime="(\d{4}-\d\d-\d\d)"', page)
    if not stamp or 'League Classic Tier List' not in page:
        raise ValueError("Неизвестная версия")
    rows = []
    for grade, body in re.findall(r'<section class="tier-band" aria-labelledby="tier-(T\d)">(.*?)</section>', page, re.S):
        for slug, win, pick in re.findall(
                r'href="/builds/([a-z0-9-]+)"(?:(?!</a>).)*?Win rate</small><strong>([\d.]+)%'
                r'(?:(?!</a>).)*?Pick rate</small><strong>([\d.]+)%',
                body, re.S):
            key = "monkeyking" if slug == "wukong" else slug.replace("-", "")
            rows.append((key, dict(tier=grade, winrate=float(win), pickrate=float(pick))))
    return ".".join(reversed(stamp[1].split("-"))), rows


def parse_tiers(page, mode, catalog):
    if mode == "classic":
        stamp, data = _classic(page)
        names = {value.casefold(): value for value in catalog["ids"].values()}
    else:
        names = catalog["ids"]
        stamp, data = (_opgg if mode in ("urf", "mayhem") else _lola)(page, mode)
    rows = {}
    for ident, row in data:
        key = names.get(ident)
        if not key or not all(type(row.get(k, 0)) in (int, float) and 0 <= row.get(k, 0) <= 100
                              for k in ("winrate", "pickrate")):
            continue
        lane = row.get("lane")
        if lane is not None and not isinstance(lane, str):
            continue
        # Список уже отсортирован по оценке. Для дублей одной роли оставляем лучшую.
        rows.setdefault((key, lane), dict(row, champion=key, name=catalog["names"].get(key, key)))
    if not rows:
        raise ValueError("Нет данных для чемпионов")
    return stamp, list(rows.values())
