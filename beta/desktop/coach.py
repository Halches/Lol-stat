"""Личный разбор матчей без внешнего сайта."""
from datetime import datetime
import json
import re
import time

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget, QVBoxLayout, QBoxLayout, QHBoxLayout, QComboBox

from desktop.coach_data import GOALS, checkpoint, eligible, evaluate_goal, group, insights
from palette import MUTED, LINE, ACTIVE, GOOD, BAD
from widgets import button, label, panel
from worker import ROLES


def clock(sec):
    return f"{int(sec//60)}:{int(sec%60):02d}"


def signed(n):
    return f"{n:+}" if n is not None else "—"


def title(row):
    day = datetime.fromtimestamp((row.get("playedAt") or 0)/1000).strftime("%d.%m  %H:%M")
    return f"{day}    {row.get('champion') or '—'}   ·   {'Победа' if row['win'] else 'Поражение'}"


def group_name(key):
    return ("Solo/Duo" if key[0] == 420 else "Flex") + "   ·   " + ROLES.get(key[1], "Позиция неизвестна")


class LeadChart(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(138)
        self.setAccessibleName("Разница золота по времени")
        self.series = []
        self.highlight = {}

    def paintEvent(self, event):
        field = self.highlight.get("field", "team")
        values = [abs(point[field]) for point in self.series if point.get(field) is not None]
        if not values:
            return
        peak = max(1, max(values))
        duration = max(1, self.series[-1]["sec"])
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width() - 86
        def x(sec):
            return 60 + width * sec / duration
        if self.highlight:
            start = x(self.highlight["start"])
            p.fillRect(QRectF(start, 6, x(self.highlight["end"])-start, 108), QColor(ACTIVE))
        p.setPen(QColor(LINE))
        for y in (10, 60, 110):
            p.drawLine(60, y, 60+width, y)
        p.setPen(QColor(MUTED))
        for y, text in ((15, f"+{peak}"), (64, "0"), (114, f"−{peak}")):
            p.drawText(2, y, text)
        for t in range(0, duration+1, 300 if width > 570 else 600):
            p.drawText(round(x(t))-12, 133, clock(t))
        last = None
        for item in self.series:
            v = item.get(field)
            if v is None:
                last = None
                continue
            point = QPointF(x(item["sec"]), 60 - 50*v/peak)
            if last and item["sec"] - last[0] <= 90:
                p.setPen(QPen(QColor(GOOD if v >= 0 else BAD), 2))
                p.drawLine(last[1], point)
            last = item["sec"], point
        p.end()


class CoachPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.rows = []
        self.model = {}
        self.account = None
        self.session_goals = {}
        self.controls = {}
        self.setMaximumWidth(1120)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)
        def section(name):
            frame, layout = panel("homePanel")
            layout.addWidget(label(name, "homeSection"))
            box.addWidget(frame)
            return layout
        def field(parent, key, name):
            combo = QComboBox()
            combo.setAccessibleName(name)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.controls[key] = name, combo, "choice"
            parent.addWidget(combo, 1)
            return combo
        def action(parent, key, name, callback):
            control = button(name, callback, "tab")
            self.controls[key] = name, control, "button"
            parent.addWidget(control)
            return control
        def note(parent):
            widget = label("", "homeSecondary", wrap=True)
            parent.addWidget(widget)
            return widget
        self.matches = field(box, "match", "Рейтинговый матч для разбора")
        box.setStretch(0, 0)
        self.matches.currentIndexChanged.connect(self.choose)
        layout = section("Ключевые отрезки")
        self.summary = note(layout)
        self.chart = LeadChart()
        layout.addWidget(self.chart)
        self.moments = field(layout, "moment", "Участок графика золота")
        layout.setStretch(layout.count()-1, 0)
        self.moments.currentIndexChanged.connect(self.highlight)
        self.events = note(layout)
        self.bench = note(layout)
        self.objects = note(layout)
        self.examples = field(layout, "object_match", "Открыть похожий эпизод из другого матча")
        layout.setStretch(layout.count()-1, 0)
        self.examples.activated.connect(lambda *_: self.goto(self.examples.currentData()))
        self.lane = note(layout)
        self.duels = field(layout, "duel", "Предыдущая встреча на этой линии")
        layout.setStretch(layout.count()-1, 0)
        self.duels.activated.connect(lambda *_: self.goto(self.duels.currentData()))
        layout = section("Цель на пять матчей")
        self.progress = note(layout)
        controls = self.goal_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.goal = field(controls, "goal", "Цель серии", )
        for key, caption in GOALS.items():
            self.goal.addItem(caption, key)
        actions = QHBoxLayout()
        self.start = action(actions, "start", "Начать серию", self.start_goal)
        self.stop = action(actions, "stop", "Отменить", self.stop_goal)
        controls.addLayout(actions)
        layout.addLayout(controls)
        layout = section("Динамика результатов")
        self.week = note(layout)
        self.revisit = action(layout, "revisit", "Открыть матч с потерей перевеса", self.revisit_match)
        box.addStretch()
        self.populate({}, None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.goal_row.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < 610
                                   else QBoxLayout.Direction.LeftToRight)

    def register(self, api):
        for key, entry in self.controls.items():
            api.add("coach_" + key, *entry)

    def populate(self, profile, account, *, current_account=None):
        self.generation = self.window.snapshot.get("flowGeneration")
        self.current_account = current_account
        rows = [r for r in profile.get("matches", []) if eligible(r)]
        previous = self.matches.currentData() if self.account == account else None
        if self.account != account or [r["id"] for r in rows] != [r["id"] for r in self.rows]:
            with QSignalBlocker(self.matches):
                self.matches.clear()
                for row in rows:
                    self.matches.addItem(title(row), row["id"])
                self.matches.setCurrentIndex(max(0, self.matches.findData(previous)))
        self.account, self.rows = account, rows
        self.matches.setPlaceholderText("Пока нет рейтинговых матчей для разбора")
        self.matches.setEnabled(bool(rows))
        self.choose()

    def goto(self, mid):
        index = self.matches.findData(mid) if mid else -1
        if index >= 0:
            self.matches.setCurrentIndex(index)
            self.window.scroll.verticalScrollBar().setValue(0)

    def revisit_match(self):
        self.goto(self.model.get("week", {}).get("revisit"))

    def choose(self):
        mid = self.matches.currentData()
        self.window.companion.coach_target = mid
        row = next((r for r in self.rows if r["id"] == mid), None)
        report = (row or {}).get("review") or {}
        self.model = insights(self.rows, row) if row else {}
        self.model.update(match=mid, report=report)
        self.chart.series = report.get("series", [])
        status = "Для разбора нужна история Solo/Duo или Flex."
        if row:
            status = group_name(group(row))
            if not report:
                status += ("   ·   Получаем хронологию…" if self.window.snapshot.get("analysisPending")
                           and mid not in self.window.snapshot.get("analysisUnavailable", []) else
                           "   ·   Клиент пока не предоставил хронологию матча.")
        self.summary.setText(status)
        old = self.moments.currentData() if getattr(self, "last_match", None) == mid else None
        self.last_match = mid
        with QSignalBlocker(self.moments):
            self.moments.clear()
            self.moments.addItem("Командный перевес за весь матч", "all")
            for m in report.get("moments", []):
                self.moments.addItem(f"{clock(m['start'])} – {clock(m['end'])}    {m['title']}   ·   {signed(m['change'])} зол.",
                                     m["title"])
            self.moments.setCurrentIndex(max(0, self.moments.findData(old)))
        self.highlight()
        lines = []
        for minute in (10, 15):
            point = checkpoint(row or {}, minute)
            if not point:
                continue
            refs = self.model["benchmarks"].get(str(minute), {})
            stats = []
            for key, name in (("cs", "CS"), ("deaths", "Смертей"), ("vision", "Обзор"),
                              ("wards", "Вардов поставлено"), ("cleared", "Снято")):
                if point.get(key) is None:
                    continue
                ref = refs.get(key)
                comparison = f" (медиана {ref['median']:g} за {ref['count']} игр)" if ref else ""
                stats.append(f"{name} {point[key]:g}{comparison}")
            if point.get("gold") is not None:
                stats.append(f"На линии {signed(point['gold'])} зол.")
            if stats:
                lines.append(f"{minute} мин    " + "   ·   ".join(stats))
        self.bench.setText("\n".join(lines))
        texts = []
        by_id = {r["id"]: r for r in self.rows}
        self.examples.clear()
        self.examples.addItem("Сравнить с другим матчем", "")
        for obj in self.model.get("objectComparisons", []):
            text = (f"{obj['name']} в {clock(obj['sec'])}   ·   {clock(obj['start'])} – {clock(obj['end'])}"
                    f"    Башен взято {obj['towers']}   ·   Перевес {signed(obj['change'])} зол.")
            if obj["examples"]:
                text += (f"\nМедиана за {len(obj['examples'])} похожих игр   ·   "
                         f"Башен взято {obj['medianTowers']:g}   ·   Перевес {obj['medianChange']:+g} зол.")
            texts.append(text)
            for other in obj["examples"]:
                if self.examples.findData(other["id"]) < 0:
                    self.examples.addItem(f"{title(by_id[other['id']])}   ·   {other['name']} в {clock(other['sec'])}"
                                          f"   ·   {signed(other['change'])} зол.", other["id"])
        self.objects.setText("\n".join(texts))
        self.examples.setVisible(self.examples.count() > 1)
        duels = self.model.get("matchup", [])
        known = [r for r in duels if r.get("gold") is not None]
        deaths = [r["d14"] for r in duels if r.get("d14") is not None]
        self.lane.setText((f"Против {report.get('name')}    ·    Побед {sum(r['win'] for r in duels)} из {len(duels)}"
                           + (f"    ·    Впереди по золоту к 15 мин в {sum(r['gold']>0 for r in known)} из {len(known)}" if known else ""))
                           + (f"    ·    Смертей до 14 мин {sum(deaths)} за {len(deaths)} игр" if deaths else "")
                          if duels else "")
        with QSignalBlocker(self.duels):
            self.duels.clear()
            self.duels.addItem("Другие встречи на этой позиции", "")
            for duel in duels:
                if duel["id"] != mid:
                    self.duels.addItem(title(next(r for r in self.rows if r["id"] == duel["id"]))
                                       + f"   ·   15 мин   {signed(duel.get('diff'))} CS   {signed(duel.get('gold'))} зол."
                                       + (f"   ·   Смертей до 14 мин {duel['d14']}" if duel.get("d14") is not None else ""),
                                       duel["id"])
        self.duels.setVisible(self.duels.count() > 1)
        for item in (self.bench, self.objects, self.lane):
            item.setVisible(bool(item.text()))
        week = self.model.get("week")
        message = "Для сравнения нужны четыре игры на одной позиции в той же очереди."
        if week:
            period = (f"Игр за 7 дней {week['recent']}, за предыдущие 7 дней {week['previous']}"
                      if week["mode"] == "weeks" else
                      f"Мало игр за две недели. Сравниваем последние {week['recent']} с предыдущими {week['previous']}.")
            messages = [f"{group_name(group(row))}   ·   {period}"]
            messages += [f"{c['name']}   {signed(c['change'])}" for c in week["changes"]]
            if week["measured"]:
                before = (f", ранее в {week['previousEarly']} из {week['previousMeasured']}"
                          if week["previousMeasured"] else "")
                messages.append(f"Две смерти и больше до 14-й минуты в {week['early']} из {week['measured']} игр{before}.")
            message = "\n".join(messages)
        self.week.setText(message)
        self.revisit.setVisible(bool(week and week.get("revisit")))
        self.refresh_goal(row)

    def highlight(self):
        selected = self.moments.currentData()
        moment = next((m for m in self.model["report"].get("moments", []) if m["title"] == selected), {})
        self.chart.highlight = moment
        self.model["highlight"] = moment
        visible = any(p.get(moment.get("field", "team")) is not None for p in self.chart.series)
        self.chart.setVisible(visible)
        self.chart.update()
        self.moments.setVisible(self.moments.count() > 1)
        self.events.setVisible(bool(moment))
        self.events.setText("   ·   ".join(clock(e["sec"])+"  "+e["name"] for e in moment.get("events", []))
                            or "За этот отрезок связанных событий в данных нет.")

    def goal_key(self):
        return "coach/goal/" + str(self.account)

    def bound(self):
        return bool(self.account and self.generation == self.window.snapshot.get("flowGeneration")
                    and (self.current_account is None or self.current_account() == self.account))

    def can_edit_goal(self):
        return self.window.is_home() and self.bound()

    def goal_data(self):
        if not self.account:
            return "{}"
        if not self.window.privacy.days:
            return self.session_goals.get(self.goal_key(), "{}")
        return self.window.settings.value(self.goal_key(), "{}", type=str)

    def save_goal(self, goal):
        if not self.can_edit_goal():
            return
        if not self.window.privacy.days:
            self.session_goals[self.goal_key()] = json.dumps(goal)
        else:
            self.window.settings.setValue(self.goal_key(), json.dumps(goal))

    def start_goal(self):
        index = self.matches.currentIndex()
        if not self.can_edit_goal() or not self.start.isEnabled() or not 0 <= index < len(self.rows):
            return
        row = self.rows[index]
        self.save_goal(dict(goal=self.goal.currentData(), group=group(row), since=int(time.time()*1000), games={}))
        self.refresh_goal(row)

    def stop_goal(self):
        if not self.can_edit_goal() or not self.stop.isEnabled():
            return
        if self.window.privacy.days:
            self.window.settings.remove(self.goal_key())
        else:
            self.session_goals.pop(self.goal_key(), None)
        self.choose()

    def refresh_goal(self, row):
        try:
            raw = self.goal_data()
            goal = json.loads(raw) if len(raw) <= 2048 else {}
            if not (isinstance(goal, dict) and set(goal) == {"goal", "group", "games", "since"}
                    and goal["goal"] in GOALS and isinstance(goal["group"], list) and len(goal["group"]) == 2
                    and goal["group"][0] in (420, 440) and goal["group"][1] in ROLES
                    and type(goal["since"]) is int and 0 < goal["since"] < 4_102_444_800_000
                    and (not self.window.privacy.days or self.window.privacy.allows(goal["since"] / 1000))
                    and isinstance(goal["games"], dict) and len(goal["games"]) <= 5
                    and all(re.fullmatch(r"EUW1_[0-9]{1,20}", mid) and isinstance(item, list)
                            and len(item) == 2 and type(item[0]) is int and type(item[1]) is bool
                            for mid, item in goal["games"].items())):
                goal = {}
        except (ValueError, TypeError, RecursionError):
            goal = {}
        if goal and self.account:
            for r in reversed(self.rows):
                if r["playedAt"] < goal["since"] or list(group(r)) != goal["group"]:
                    continue
                result = evaluate_goal(r, goal["goal"])
                if result is not None:
                    goal["games"][r["id"]] = [r["playedAt"], result]
            goal["games"] = dict(sorted(goal["games"].items(), key=lambda p:p[1][0])[:5])
            if json.dumps(goal) != raw:
                self.save_goal(goal)
        self.model["goal"] = goal
        editable = self.can_edit_goal()
        self.stop.setEnabled(bool(editable and goal))
        self.start.setEnabled(bool(editable and row and group(row)[1] and (not goal or len(goal["games"]) == 5)))
        self.start.setToolTip("Чтобы сменить цель, отмените текущую серию. Нужна известная позиция и профиль.")
        self.goal.setEnabled(self.start.isEnabled())
        if goal:
            n = len(goal["games"])
            done = sum(v[1] for v in goal["games"].values())
            if n < 5:
                self.goal.setCurrentIndex(self.goal.findData(goal["goal"]))
            text = (f"{group_name(goal['group'])}   ·   {GOALS[goal['goal']]}\n"
                    + ("Серия завершена" if n == 5 else "Серия идёт") + f"    ·    Сыграно {n}/5    ·    Цель выполнена {done} раз")
        else:
            prefix = (group_name(group(row))+"    ·    ") if row else ""
            text = prefix+"Выберите матч на нужной позиции. Учитываются следующие пять игр в той же очереди с доступной статистикой."
        self.progress.setText(text)
