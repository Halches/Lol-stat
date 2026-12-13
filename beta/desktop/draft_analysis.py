"""Composition from visible champions and recent Solo/Duo profiles."""

from copy import copy
from itertools import takewhile
from threading import Event
from time import time
from types import SimpleNamespace

import core
import player_comments
import player_traits
from rank_labels import TIER_RU


# Curated capabilities of champion kits. An omitted champion is not evidence of absence.
CAPABILITIES = {
    "Инициация": "Amumu Ashe Camille Galio Gnar JarvanIV Kled Leona Lissandra Malphite Maokai "
                 "MonkeyKing Nautilus Neeko Nocturne Ornn Rakan Rell Sejuani Sion Skarner Vi Yone Zac",
    "Дайв": "Akali Camille Diana Elise Fizz Hecarim Irelia JarvanIV Kaisa Katarina Kled LeeSin "
            "MonkeyKing Naafiri Nocturne Pantheon Renekton Rengar Talon Vi XinZhao Yone Zac Zed",
    "Ловля одиночек": "Ahri Bard Blitzcrank Elise Evelynn LeBlanc Lissandra Lux Morgana "
                      "Nautilus Pyke Rengar Skarner Taliyah Thresh TwistedFate",
    "Сплитпуш": "Camille Fiora Gwen Illaoi Jax Nasus Olaf Quinn Shen Singed Trundle "
                "Tryndamere TwistedFate Udyr Volibear Warwick Yorick",
    "Пок издалека": "Ashe Corki Ezreal Jayce Jhin Karma KogMaw Lux Nidalee Varus Velkoz Xerath Ziggs Zoe",
    "Защита керри": "Alistar Braum Galio Janna Karma Lulu Milio Morgana Poppy Renata "
                    "Shen TahmKench Taric Thresh Zilean",
    "Осада": "Caitlyn Heimerdinger Janna Jayce Jinx Lux Tristana Varus Ziggs Zoe",
    "Зачистка волн": "Anivia AurelionSol Azir Hwei Karthus Lissandra Malzahar Orianna "
                    "Sivir Taliyah Viktor Xayah Ziggs",
}
CAPABILITIES = {label: frozenset(keys.split()) for label, keys in CAPABILITIES.items()}
PLAYER_LABELS = {
    "G1": "Серия побед", "G2": "Редко умирает", "G3": "Высокий KDA", "G4": "Хороший фарм",
    "G5": "Много урона", "G6": "Хороший обзор", "G7": "Мейнер",
    "N4": "Непривычная роль",
    "R1": "Серия поражений", "R2": "Мало побед", "R3": "Рост смертей", "R4": "Часто умирает",
    "R5": "Низкий KDA", "R6": "Мало фарма", "R7": "Мало урона", "R8": "Мало обзора",
}


def team_capabilities(cards, catalog):
    data = SimpleNamespace(champs=catalog.get("champs", {}))
    by_style = {}
    known = 0
    for card in cards:
        champion = card["championKey"]
        if not champion:
            continue
        profile = core.champ_profile(data, champion)
        known += profile["known"]
        styles = ["Фронтлайн"] if profile["front"] else []
        styles += [label for label, members in CAPABILITIES.items() if champion in members]
        for style in styles:
            by_style.setdefault(style, []).append(card["name"])
    report = [{"label": style, "champions": by_style[style], "tone": "good"}
              for style in ("Фронтлайн", *CAPABILITIES) if style in by_style]
    if known == 5 and all(card["locked"] for card in cards) and "Фронтлайн" not in by_style:
        report.insert(0, {"label": "Без фронтлайна", "champions": [], "tone": "bad",
                          "detail": "В пяти подтверждённых пиках нет танка или бойца с высокой защитой."})
    return report


def visible_ally(member):
    """Имя и явно открытый профиль должны быть подтверждены в самом драфте."""
    if not isinstance(member, dict) or member.get("nameVisibilityType") != "VISIBLE":
        return None
    info = member.get("summonerInfo")
    if (not isinstance(info, dict) or info.get("privacy") != "PUBLIC"
            or member.get("privacy", "PUBLIC") != "PUBLIC"
            or info.get("nameVisibilityType", "VISIBLE") != "VISIBLE"):
        return None

    def confirmed(field):
        value = member.get(field, info.get(field))
        if (isinstance(value, str) and value.strip() and value == value.strip()
                and value == info.get(field, value)):
            return value

    name, tag, puuid = (confirmed(field) for field in ("gameName", "tagLine", "puuid"))
    if (not name or not tag or not puuid or puuid in (member.get("obfuscatedPuuid"), info.get("obfuscatedPuuid"))
            or not puuid.replace("-", "").replace("_", "").isalnum() or not puuid.strip("0-")):
        return None
    return puuid, f"{name}#{tag}"


def read_profile(client, identity, cancelled):
    session = client.port, client.token

    def still_visible():
        # Не позволяем LCU после сбоя запросить профиль уже в другом клиенте.
        return not cancelled.is_set() and (client.port, client.token) == session

    if not all(session) or not still_visible():
        return None
    if identity is None:
        account = client.me() or {}
        puuid, name = account.get("puuid"), account.get("riot")
    else:
        puuid, name = identity
    if not puuid or not still_visible():
        return None
    history = client.history(puuid, n=20)
    if not still_visible():
        return None
    rank = client.rank(puuid)
    return (name, history, rank) if still_visible() else None


def match_ids(games):
    return [f"EUW1_{g['gid']}" for g in games if type(g.get("gid")) is int and g["gid"] > 0]


def session_form(games, role, now):
    # Считаем перерыв от конца игры, а не от её начала.
    cutoff = now
    active, typical = [], []
    for game in games:
        start = game.get("t")
        if type(start) is not int or not 0 < start <= now:
            return None
        if not typical and cutoff - (start + game["dur"] * 1000) <= 5400000:
            active.append(game)
            cutoff = start
        else:
            typical.append(game)
    def same_position(group):
        return [g for g in group if role and player_traits.role_of(g) == role]
    active, typical = same_position(active), same_position(typical)[:10]
    if not active or len(typical) < 3:
        return None
    def form(group):
        return {"matches": match_ids(group), "count": len(group), "wins": sum(g["win"] for g in group),
                "kda": round(sum(g["k"] + g["a"] for g in group) / max(1, sum(g["d"] for g in group)), 1)}
    return {"current": form(active), "usual": form(typical)}


def describe_profile(raw, champion_id, role, *, now=None, names=None):
    name, history, rank = raw
    games = [game for game in player_traits.ranked_games(history) if game["q"] == 420
             and not game.get("remake") and type(game.get("win")) is bool][:20]
    result = {"name": name, "status": "ready", "tags": []}
    if rank:
        tier = TIER_RU.get(rank["tier"], rank["tier"])
        div = rank["div"] if rank["tier"] not in {"MASTER", "GRANDMASTER", "CHALLENGER"} else ""
        result["rank"] = f"{tier} {div}".strip() + f" · {rank['lp']} LP"
    if not games:
        result["status"] = "unavailable" if history is None else "insufficient"
        return result

    # Паттерны, для которых нужен полный набор полей, исключаем при неполных ответах клиента.
    fields = ("cs", "vis", "dmg")
    if not all(all(type(g.get(key)) in (int, float) for key in fields) for g in games):
        games = [{k:v for k,v in g.items() if k != "cs"} for g in games]
    games.sort(key=lambda g: g.get("t") or 0, reverse=True)
    summary = core.summarize_history(games, champion_id, role)
    result.update({key: summary[key] for key in ("n", "w", "on", "on_w", "kda")})
    reviewed_role = [game for game in games if role and player_traits.role_of(game) == role]
    if len(games) >= 3:
        _, summary["good"], summary["bad"] = core.history_patterns(reviewed_role, role)
        summary["extra_comments"] = player_traits.traits(games, champion_id, role)
        # Present the existing preview first, then keep the full list for the popup.
        rows = player_comments.preview(summary, limit=2) + player_comments.comments(summary)
        by_key = {row[0]: row for row in rows}
        for key, detail, tone in by_key.values():
            if key in PLAYER_LABELS:
                if key in ("G1", "R1"):
                    pool = games if abs(summary["streak"]) >= 3 else reviewed_role
                    source = list(takewhile(lambda g: g["win"] == (key == "G1"), pool))
                elif key == "R2":
                    source = games[:5]
                elif key == "N4":
                    source = [g for g in games if player_traits.role_of(g)]
                elif key in ("G7", "R3"):
                    source = games
                else:
                    source = reviewed_role
                if key in ("G6", "R8") and any(g.get("visionScore", g.get("vis")) is None for g in source):
                    continue
                result["tags"].append({"key": key, "label": PLAYER_LABELS[key], "detail": detail, "tone": tone,
                                       "matches": match_ids(source)})
    if champion_id and len(result["tags"]) < 2 and not any(tag["label"] == PLAYER_LABELS["G7"] for tag in result["tags"]):
        result["tags"].append({"key": "pick", "matches": match_ids(games), "label": f"На пике · {summary['on']}", "tone": "champion",
                               "detail": f"На выбранном чемпионе сыграно {summary['on']} из {len(games)} матчей выборки."})
    if reviewed_role and len(result["tags"]) < 2 and not any(tag["label"] == PLAYER_LABELS["N4"] for tag in result["tags"]):
        result["tags"].append({"key": "role", "matches": match_ids(games), "label": f"На роли · {len(reviewed_role)}", "tone": "champion",
                               "detail": f"На назначенной роли сыграно {len(reviewed_role)} из {len(games)} матчей выборки."})
    for field, caption, threshold in (("cs", "Фарм", 7), ("vis", "Обзор", 1)):
        if (role == "UTILITY") != (field == "vis"):
            continue
        sample = [g for g in reviewed_role if type(g.get(field)) in (int, float)
                  and type(g.get("gid")) is int and g["gid"] > 0 and g["dur"] >= 900
                  and (field != "vis" or g.get("visionScore", g["vis"]) is not None)]
        if len(sample) >= 3:
            games_above = [g for g in sample if g[field]*60/g["dur"] >= threshold]
            result["tags"].insert(0, dict(label=f"{caption} ≥ {threshold} · {len(games_above)}/{len(sample)}",
                detail=f"{caption} в минуту не ниже {threshold} в {len(games_above)} из {len(sample)} игр от 15 минут.",
                tone="champion", key=field, matches=match_ids(sample), passed=match_ids(games_above)))
    form = session_form(games, role, int(time()*1000) if now is None else now)
    if form:
        current, usual = form["current"], form["usual"]
        result["session"] = form
        result["tags"].append(dict(key="session", label="Форма за сессию", tone="neutral",
            detail=(f"На этой роли сейчас {current['wins']}/{current['count']} побед, KDA {current['kda']:g}. "
                    f"Раньше {usual['wins']}/{usual['count']}, KDA {usual['kda']:g}. Перерыв до 90 минут."),
            matches=current["matches"] + usual["matches"]))
    result["evidence"] = {
        f"EUW1_{g['gid']}": dict(playedAt=g.get("t"), win=g["win"], champion=(names or {}).get(str(g["champ"]), g["champ"]),
            role=player_traits.role_of(g), duration=g["dur"], kills=g["k"], deaths=g["d"], assists=g["a"],
            cs=g.get("cs"), damage=g.get("dmg"), vision=g.get("visionScore", g.get("vis")))
        for g in games if type(g.get("gid")) is int and g["gid"] > 0}
    for tag in result["tags"]:
        tag["detail"] += (f" · Solo/Duo, последние {len(games)} игр из загруженных {min(len(history), 20)}. "
                          f"На текущей позиции — {len(reviewed_role)}.")
    return result


class DraftProfiles:
    def __init__(self):
        self.session = None
        self.cache = {}
        self.pending = None

    def cancel_pending(self):
        if self.pending:
            _, _, job, cancelled = self.pending
            cancelled.set()
            job.cancel()
            self.pending = None

    def clear(self):
        self.session = None
        self.cache.clear()
        self.cancel_pending()

    def apply(self, roster, draft, client, executor, now, ids):
        session = client.port, client.token, draft.get("gameId"), draft.get("localPlayerCellId")
        if session != self.session:
            self.clear()
            self.session = session
        # При отзыве видимости результат уже отправленного запроса не попадает
        # ни в карточку, ни в кеш. Новые запросы по нему больше не выполняются.
        visible = []
        for member, card in zip(draft.get("myTeam") or [], roster["allies"]):
            card.pop("profile", None)
            identity = None if card["local"] else visible_ally(member)
            if card["local"] or identity is not None:
                visible.append((card, identity))
        allowed = {identity for _, identity in visible}
        for identity in self.cache.keys() - allowed:
            del self.cache[identity]
        if self.pending and self.pending[1] not in allowed:
            self.cancel_pending()
        if self.pending and self.pending[2].done():
            requested, identity, job, _ = self.pending
            self.pending = None
            if requested == session:
                try:
                    profile = job.result()
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    profile = None
                complete = profile and profile[1] is not None
                self.cache[identity] = now + (300 if complete else 20), profile

        for card, identity in visible:
            expires, profile = self.cache.get(identity, (0, None))
            if now >= expires and self.pending is None:
                cancelled = Event()
                job = executor.submit(read_profile, copy(client), identity, cancelled)
                self.pending = session, identity, job, cancelled
            if profile:
                role = card.get("manualRole") or card.get("effectiveRole") or card["role"]
                card["profile"] = describe_profile(profile, ids.get(card["championKey"]), role,
                                                   names={str(cid): key for key, cid in ids.items()})
            else:
                card["profile"] = {"name": identity[1] if identity else None,
                                   "status": "loading" if now >= expires else "unavailable"}
