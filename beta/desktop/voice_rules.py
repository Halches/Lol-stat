"""Read-only game rules adapted from the classic app to a finite recording set."""
import math
import core

from .voice_catalog import ROLES, TOPICS


class Catalog(core.Data):
    def __init__(self, source):
        items = {}
        for key, item in source.get("items", {}).items():
            # Both the shipped compact catalog and freshly fetched Data Dragon work.
            items[key] = {**item, "n": item.get("n") or item.get("name", key),
                          "g": item.get("g", (item.get("gold") or {}).get("total", 0)),
                          "done": item.get("done", not item.get("into") and bool(item.get("from")))}
        super().__init__({**source, "names": source.get("names", {}), "ids": source.get("ids", {}),
                          "items": items, "lola": {}})

    def role_of_champ(self, champion):
        return ""  # A popular role does not identify this player's actual lane.


def valid_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def game_snapshot(raw, data, selected_role=""):
    if not isinstance(raw, dict):
        return None
    active, info = raw.get("activePlayer"), raw.get("gameData")
    players = raw.get("allPlayers")
    if (not isinstance(active, dict) or not isinstance(info, dict) or not isinstance(players, list)
            or not valid_number(info.get("gameTime")) or info["gameTime"] < 0
            or info.get("mapNumber") != 11 or info.get("gameMode") not in {"CLASSIC", "PRACTICETOOL"}
            or not valid_number(active.get("currentGold")) or active["currentGold"] < 0):
        return None
    if not all(isinstance(p, dict) and type(p.get("level")) is int and 1 <= p["level"] <= 30
               and type(p.get("isDead")) is bool and p.get("team") in ("ORDER", "CHAOS")
               and isinstance(p.get("items"), list) and all(isinstance(i, dict) for i in p["items"])
               for p in players):
        return None
    events = (raw.get("events") or {}).get("Events")
    if not isinstance(events, list) or not all(isinstance(e, dict) and valid_number(e.get("EventTime"))
                                             and 0 <= e["EventTime"] <= info["gameTime"] for e in events):
        return None
    if any(event.get("EventName") == "GameEnd" for event in events):
        return None
    game = core.Game(raw, data)
    if not game.me:
        return None
    role = selected_role if selected_role in ROLES else game.me["pos"]
    game.role = role if role in ROLES else ""
    game.me["pos"] = game.role
    opponents = [p for p in game.enemies if game.role and p["pos"] == game.role]
    game.opp = opponents[0] if len(opponents) == 1 else None
    return game


class VoiceRules:
    def __init__(self, catalog):
        self.data = Catalog(catalog)
        self.engine = core.Engine(self.data, None)
        self.last_phrase = {}
        self.last_time = None
        self.identity = None
        self.role = None
        self.accepted = False
        self.reset_detected = False
        self.valid_phrases = set()

    def tick(self, raw, role, enabled, cs_target=7.0):
        self.accepted = self.reset_detected = False
        self.valid_phrases = set()
        game = game_snapshot(raw, self.data, role)
        if game is None:
            self.engine.prev = None
            return []
        # Also guard clock resets and identity changes without relying on gameflow.
        if (self.last_time is not None and game.t < self.last_time - 2
                or self.identity is not None and game.my_riot != self.identity):
            self.__init__({"names": self.data.names, "ids": self.data.ids, "items": self.data.items})
            self.reset_detected = True
        self.accepted = True
        self.identity = game.my_riot
        if self.role != game.role:
            self.engine.prev = None
            self.role = game.role
        previous = self.engine.prev
        switches = {topic.key: (not topic.roles or game.role in topic.roles) and enabled(topic, game.role)
                    for topic in TOPICS}
        self.engine.enabled = switches
        out = [hint.phrase for hint in self.engine.tick(game)]
        if game.mode == "PRACTICETOOL":
            # Правила обычного матча пропускают тренировку. Для свободного
            # очка всё равно нужно помнить уровень на предыдущем снимке.
            self.engine.prev = game
        self.valid_phrases = self.still_relevant(game, switches)
        if "skills" in self.valid_phrases and (previous is None or previous.me["lvl"] < game.me["lvl"]):
            out.append("skills")
        if (switches["cs_norm"]
                and game.me["cs"] is not None and valid_number(cs_target) and cs_target > 0):
            for minute in (5, 10, 15):
                if (0 <= game.t - minute * 60 <= 3 and (self.last_time is None or self.last_time < minute * 60)
                        and game.me["cs"] < cs_target * minute * .85):
                    out.append("cs")
        self.last_time = game.t
        result = []
        for phrase in out:
            if phrase in self.valid_phrases and game.t - self.last_phrase.get(phrase, -10000) >= 20:
                self.last_phrase[phrase] = game.t
                result.append(phrase)
        return result

    @staticmethod
    def still_relevant(game, switches):
        if game.me["dead"]:
            return set()
        valid = {phrase for topic in TOPICS if switches[topic.key] for phrase in topic.phrases}
        if game.gold < 2000:
            valid.discard("hoard")
        abilities = game.raw["activePlayer"].get("abilities")
        entries = [abilities.get(key) for key in "QWER"] if isinstance(abilities, dict) else []
        levels = [entry.get("abilityLevel") for entry in entries if isinstance(entry, dict)]
        if (len(levels) != 4 or not all(type(v) is int and v >= 0 for v in levels)
                or sum(levels) >= game.me["lvl"]):
            valid.discard("skills")
        return valid
