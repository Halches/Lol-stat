"""Журнал, справка об умениях и отдельное упражнение в тренировке."""
from collections import deque
from html import unescape
import re
from time import monotonic
from textwrap import shorten

from desktop.task_queue import QueueExecutor
from worker import DDRAGON, get_json
from desktop.draft_analysis import CAPABILITIES


def clock(sec):
    return f"{int(sec//60)}:{int(sec%60):02d}"


PAIR_NOTES = {
    ("Sett", "Darius"): ("Сетт против Дариуса · Сохрани рывок R или притяжение E, чтобы уйти с края его Q.",
                         "Не растягивай размен до пяти меток. Направляй центр W после оглушения от E."),
    ("Darius", "Sett"): ("Дариус против Сетта · После его E смести Q так, чтобы задеть краем.",
                         "Сместись в сторону от центра W Сетта. Притяжение лучше сохранить до его отхода."),
    ("Jhin", "Caitlyn"): ("Джин против Кейтлин · Подготовь четвёртый выстрел к её подходу за миньоном.",
                          "После её отскока E проверь линию для W по уже отмеченной цели."),
    ("Jhin", "Ezreal"): ("Джин против Эзреаля · За миньонами легче перезарядиться вне линии его Q.",
                        "Дождись перемещения E Эзреаля перед W по отмеченной цели."),
}


def pair_notes(me, enemy, own, other):
    if (me, enemy) in PAIR_NOTES:
        return list(PAIR_NOTES[me, enemy])
    # Сопоставляем только опубликованные характеристики этих двух чемпионов.
    a, b = own.get("stats", {}).get("attackrange"), other.get("stats", {}).get("attackrange")
    notes = []
    if all(type(v) in (int, float) and 0 < v < 2000 for v in (a, b)) and a != b:
        action = "Используй дистанцию для размена." if a > b else "Учитывай дистанцию при добивании."
        notes.append(f"Дальность атаки {a:g} против {b:g}. {action}")
    own_speed, enemy_speed = own.get("stats", {}).get("movespeed"), other.get("stats", {}).get("movespeed")
    if all(type(v) in (int, float) and 0 < v < 1000 for v in (own_speed, enemy_speed)) and own_speed != enemy_speed:
        action = "Есть запас для отхода." if own_speed > enemy_speed else "Оставь себе путь отхода."
        notes.append(f"Базовая скорость {own_speed:g} против {enemy_speed:g}. {action}")
    if len(notes) < 2:
        for field, label in (("hp", "Здоровье"), ("armor", "Броня"), ("attackdamage", "Сила атаки")):
            x, y = own.get("stats", {}).get(field), other.get("stats", {}).get(field)
            if all(type(v) in (int, float) and 0 < v < 5000 for v in (x, y)) and x != y:
                notes.append(f"{label} на первом уровне без бонусов · {x:g} против {y:g}")
                if len(notes) == 2:
                    break
    return notes


def reference(patch, champion, me=None):
    if (not isinstance(patch, str) or not isinstance(champion, str)
            or not re.fullmatch(r"\d+\.\d+\.\d+", patch) or not re.fullmatch(r"[A-Za-z0-9]+", champion)):
        return None
    response = get_json(f"{DDRAGON}/cdn/{patch}/data/ru_RU/champion/{champion}.json")
    details = response["data"][champion]
    if (response.get("version") != patch or details.get("id") != champion
            or not isinstance(details.get("spells"), list) or len(details["spells"]) != 4):
        return None
    def clean(value, size):
        return shorten(unescape(re.sub("<[^>]*>", " ", value)), size, placeholder="…")
    lines = []
    for key, spell in zip("QWER", details["spells"]):
        cd = spell.get("cooldownBurn")
        duration = f" · {cd} с" if cd else ""
        lines += [f"{key}  {spell['name']}{duration}", clean(spell["description"], 89)]
    tips = []
    pair = None
    if isinstance(me, str) and me != champion and re.fullmatch(r"[A-Za-z0-9]+", me):
        try:
            source = get_json(f"{DDRAGON}/cdn/{patch}/data/ru_RU/champion/{me}.json")
            own = source["data"][me]
            if source.get("version") == patch and own.get("id") == me:
                tips = pair_notes(me, champion, own, details)
                if tips:
                    pair = dict(me=me, enemy=champion, count=len(tips))
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            pass
    topic = "allytips" if me == champion else "enemytips"
    tips.extend(clean(tip, 96) for tip in details.get(topic, [])[:2-len(tips)])
    if not tips:
        tips = [name for name, heroes in CAPABILITIES.items() if champion in heroes][:2]
    title = own["name"] + " против " + details["name"] if pair else details["name"]+" · базовые умения"
    return dict(title=title, lines=lines+tips, patch=patch, matchup=pair, source="Data Dragon")


class MatchTools:
    def __init__(self):
        self.executor = QueueExecutor(max_workers=1, priority=65)
        self.job = self.request = self.guide = self.session = None
        self.retry_at = 0
        self.log = deque(maxlen=30)
        self.seen = set()
        self.pending = deque(maxlen=8)
        self.last_tip = None
        self.now = 0
        self.plan = self.score = None
        self.queue = None
        self.ended = False
        self.available = False

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    def clear(self):
        self.log.clear()
        self.seen.clear()
        self.pending.clear()
        self.last_tip = None
        self.plan = self.score = self.guide = self.request = None
        self.ended = False
        self.retry_at = self.now = 0
        if self.job:
            self.job.cancel()
            self.job = None

    def record(self, key, text, when):
        if key not in self.seen:
            self.seen.add(key)
            self.log.appendleft(dict(sec=int(when), text=text))

    def notify(self, key, text, title, seconds, priority, *, detail=None):
        if key in self.seen:
            return
        self.record(key, detail or text, self.now)
        self.pending.append(dict(title=title, text=text, priority=priority, until=self.now+seconds))

    def notification(self):
        if not self.available:
            return None
        return max((item for item in self.pending if self.now < item["until"]),
                   key=lambda item: item["priority"], default=None)

    def restart(self, reset=True):
        if self.available and self.queue == 3140 and self.score is not None and self.target:
            self.plan = dict(start=self.now if reset else 0, initial=self.score if reset else 0,
                             goal=self.target, elapsed=0, count=0, finished=False, valid=True)
            self.ended = False

    def observe(self, session, queue, raw, cards, prefs, comparison=None):
        self.queue = queue
        if session != self.session:
            self.clear()
            self.session = session
        stamp = ((raw or {}).get("gameData") or {}).get("gameTime")
        self.available = session is not None and type(stamp) in (int, float) and 0 <= stamp < float("inf") and "metrics" in cards
        if not self.available:
            self.pending.clear()
            self.last_tip = None
            return
        if stamp + 2 < self.now:
            self.clear()
        self.now = stamp
        self.pending = deque((n for n in self.pending if stamp < n["until"]), maxlen=8)
        metrics = cards["metrics"]["visual"]
        cs = metrics.get("cs")
        self.score = int(cs) if str(cs).isdigit() else None
        if queue in (420, 440):
            for minute in (10, 15):
                point = (comparison or {}).get(str(minute))
                if not point or not 0 <= stamp - minute*60 <= 3:
                    continue
                fields = (("cs", self.score, "CS"), ("deaths", metrics.get("checkpointDeaths"), "смерт."),
                          ("vision", metrics.get("checkpointVision"), "обзор"))
                comparisons, summary = [], []
                for key, value, unit in fields:
                    ref = point.get(key) or (point if key == "cs" and "median" in point else None)
                    if ref and type(value) in (int, float) and value >= 0:
                        summary.append(f"{unit} {value-ref['median']:+g}")
                        comparisons.append(f"{value:g} {unit} ({value-ref['median']:+g} за {ref['count']} игр)")
                if comparisons:
                    message = f"{minute} мин · к медиане · " + " · ".join(comparisons)
                    notice = f"{minute} мин · к медиане · " + " · ".join(summary)
                    self.notify(("point", minute), notice, "Личная норма", 8, 2, detail=message)
        self.target = prefs.training_goal.currentData()
        if queue == 3140 and self.target and self.score is not None:
            if not self.plan or self.plan["goal"] != self.target:
                self.restart(False)
            if not self.ended:
                p = self.plan
                seconds = stamp - p["start"]
                if self.score < p["initial"]:
                    self.restart()
                    p, seconds = self.plan, 0
                if seconds <= 602:
                    p.update(elapsed=min(600, int(seconds)), count=self.score-p["initial"])
                if seconds >= 600:
                    self.ended = True
                    p.update(finished=True, valid=seconds <= 602 or p["elapsed"] >= 598)
        elif queue != 3140 or not self.target:
            self.plan = None
        lines = cards.get("advice", {}).get("lines") or []
        tip = lines[0] if lines else None
        if tip and tip != self.last_tip and not any(
                entry["text"] == tip and stamp-entry["sec"] < 15 for entry in self.log):
            self.notify(("tip", tip, stamp), tip, "Подсказка", 8, 1)
        self.last_tip = tip
        alert = cards.get("objectives", {}).get("visual", {}).get("alert")
        if alert:
            self.record((alert["kind"], alert["spawn"]), f"{alert['name']} в {clock(alert['spawn'])}", stamp)
        names = {"DragonKill": "Дракон убит", "BaronKill": "Барон убит", "HeraldKill": "Герольд убит",
                 "HordeKill": "Личинки убиты", "TurretKilled": "Башня разрушена", "InhibKilled": "Ингибитор разрушен"}
        for event in ((raw or {}).get("events") or {}).get("Events", []):
            if not isinstance(event, dict):
                continue
            name, when = event.get("EventName"), event.get("EventTime")
            if name in names and type(when) in (int, float) and 0 <= when <= stamp:
                self.record((name, when), names[name], when)
        lane = cards.get("lane", {}).get("visual") or {}
        target = lane.get("champion") or metrics.get("opponent") or metrics.get("champion")
        key = ((metrics.get("version"), target, metrics.get("champion"))
               if prefs.guide.currentData() and target and not metrics.get("limited")
               and metrics.get("guideCompatible", True) else None)
        if key != self.request:
            if self.job:
                self.job.cancel()
            self.request, self.guide, self.job, self.retry_at = key, None, None, 0
        if self.job and self.job.done():
            try:
                self.guide = self.job.result()
            except (OSError, KeyError, ValueError, TypeError, AttributeError, RuntimeError):
                self.guide = None
            self.retry_at = monotonic() + 60
            self.job = None
        if key and not self.job and not self.guide and monotonic() >= self.retry_at:
            self.job = self.executor.submit(reference, *key)

    def history(self):
        return dict(title="Журнал матча", lines=[clock(e["sec"])+"  "+e["text"] for e in
                    sorted(self.log, key=lambda event: event["sec"], reverse=True)[:6]] or ["Пока нет событий"])

    def exercise(self):
        p = self.plan
        if not p or not self.available or self.score is None:
            return None
        count, goal = p["count"], p["goal"]
        label = "Цель достигнута" if count >= goal else "Время вышло" if p["finished"] else clock(600-p["elapsed"])
        return dict(title="Тренировка · "+label, lines=[f"Фарм   {count} / {goal} CS" if p["valid"] else "Нет данных на 10-й минуте"])
