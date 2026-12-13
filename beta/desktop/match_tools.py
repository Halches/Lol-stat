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


def reference(patch, champion):
    if not re.fullmatch(r"\d+\.\d+\.\d+", patch or "") or not re.fullmatch(r"[A-Za-z0-9]+", champion or ""):
        return None
    response = get_json(f"{DDRAGON}/cdn/{patch}/data/ru_RU/champion/{champion}.json")
    details = response["data"][champion]
    if response.get("version") != patch or details.get("id") != champion:
        return None
    def clean(value, size):
        return shorten(unescape(re.sub("<[^>]*>", " ", value)), size, placeholder="…")
    lines = []
    for key, spell in zip("QWER", details["spells"]):
        cd = spell.get("cooldownBurn")
        duration = f" · {cd} с" if cd else ""
        lines += [f"{key}  {spell['name']}{duration}", clean(spell["description"], 89)]
    tips = [clean(tip, 96) for tip in details.get("enemytips", [])[:2]]
    if not tips:
        tips = [name for name, heroes in CAPABILITIES.items() if champion in heroes][:2]
    return dict(title=details["name"]+" · базовые умения", lines=lines+tips, patch=patch)


class MatchTools:
    def __init__(self):
        self.executor = QueueExecutor(max_workers=1, priority=65)
        self.job = self.request = self.guide = self.session = None
        self.retry_at = 0
        self.log = deque(maxlen=30)
        self.seen = set()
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

    def restart(self, reset=True):
        if self.available and self.queue == 3140 and self.score is not None:
            self.plan = dict(start=self.now if reset else 0, initial=self.score if reset else 0,
                             goal=self.target, elapsed=0, count=0, finished=False, valid=True)
            self.ended = False

    def observe(self, session, queue, raw, cards, prefs, comparison=None):
        self.queue = queue
        if session != self.session:
            self.clear()
            self.session = session
        stamp = ((raw or {}).get("gameData") or {}).get("gameTime")
        self.available = type(stamp) in (int, float) and stamp >= 0 and "metrics" in cards
        if not self.available:
            return
        if stamp + 2 < self.now:
            self.clear()
        self.now = stamp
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
                comparisons = []
                for key, value, unit in fields:
                    ref = point.get(key) or (point if key == "cs" and "median" in point else None)
                    if ref and type(value) in (int, float) and value >= 0:
                        comparisons.append(f"{value:g} {unit} ({value-ref['median']:+g} за {ref['count']} игр)")
                if comparisons:
                    message = f"{minute} мин · к медиане · " + " · ".join(comparisons)
                    self.record(("point", minute), message, stamp)
        self.target = prefs.training_goal.currentData()
        if queue == 3140 and self.target and self.score is None:
            return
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
        else:
            self.plan = None
        lines = cards.get("advice", {}).get("lines") or []
        if lines and (not self.log or self.log[0]["text"] != lines[0] or stamp - self.log[0]["sec"] > 15):
            self.record(("tip", lines[0], int(stamp)), lines[0], stamp)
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
        target = lane.get("champion") or metrics.get("champion")
        key = (metrics.get("version"), target) if prefs.guide.currentData() and target else None
        if key != self.request:
            if self.job:
                self.job.cancel()
            self.request, self.guide, self.job, self.retry_at = key, None, None, 0
        if self.job and self.job.done():
            try:
                self.guide = self.job.result()
            except (OSError, KeyError, ValueError, TypeError, AttributeError):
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
        if not p or not self.available:
            return None
        count, goal = p["count"], p["goal"]
        label = "Цель достигнута" if count >= goal else "Время вышло" if p["finished"] else clock(600-p["elapsed"])
        return dict(title="Тренировка · "+label, lines=[f"Фарм   {count} / {goal} CS" if p["valid"] else "Нет данных на 10-й минуте"])
