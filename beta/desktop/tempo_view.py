"""Ролевой вид «Темпа игры». Для отрисовки и локального API используется одна модель."""
from PySide6.QtCore import Qt, QRectF, QSize
from PySide6.QtGui import QColor

from desktop.voice_catalog import ROLES
from overlay_themes import FOREGROUND, GOLD, MUTED, alpha, draw_panel
from overlay_text import money, number, text, trend

# Локальные портреты входят в комплект. Пример никогда не заменяет потерянный снимок.
EXAMPLES = {
    "TOP": ("Sett", "Сетт"), "MIDDLE": ("Viktor", "Виктор"), "JUNGLE": ("RekSai", "Рек’Сай"),
    "BOTTOM": ("Jinx", "Джинкс"), "UTILITY": ("Rakan", "Рэйкан"),
}


def example(role):
    role = role if role in EXAMPLES else "TOP"
    champion, name = EXAMPLES[role]
    data = dict(role=role, champion=champion, name=name, level=11, gold=1660, kda=[2, 1, 5],
                kdaRatio=7.0, cs=74, csMinute=7.4, csTarget=8.0, csDelta=-0.6)
    if role == "UTILITY":
        data.update(kda=[3, 1, 5], kdaRatio=8.0, vision=18, participation=73, gold=840)
    if role == "JUNGLE":
        data["next"] = dict(name="Дракон", seconds=65)
    return data


def tempo_model(data, view, compact=False):
    """Не подставлять нули при недоступных счётчиках или ориентиры от другой роли."""
    rows = []

    def add(key, label, value, hint="", delta=None):
        rows.append(dict(key=key, label=label, value=value, hint=hint, delta=delta))

    role = data.get("role")
    support = role == "UTILITY"
    if support:
        if data.get("vision") is not None:
            add("vision", "Обзор", f"{data['vision']:g}".replace(".", ","))
        if data.get("participation") is not None:
            add("participation", "Участие", f"{data['participation']}%")
    else:
        goal = data.get("csTarget")
        if data.get("csMinute") is not None:
            add("csMinute", "CS/мин", number(data["csMinute"]),
                "Цель " + number(goal) if goal else "", data.get("csDelta") if goal else None)
        if (view == "table" or not rows) and str(data.get("cs")).isdigit():
            add("cs", "Миньоны", str(data["cs"]))
        if role == "JUNGLE" and data.get("next"):
            event = data["next"]
            seconds = event["seconds"]
            add("next", event["name"], f"{seconds//60}:{seconds%60:02}")

    score = ""
    rank = data.get("rank") or {}
    if data.get("scoreKnown", True) and data.get("kdaRatio") is not None:
        score = " / ".join(map(str, data["kda"]))
        compare = view == "table" and rank.get("state") == "ready" and rank.get("kda") is not None
        add("kdaRatio", "KDA", number(data["kdaRatio"]),
            "Ранг " + number(rank["kda"]) if compare else score,
            data.get("kdaDelta") if compare else None)
    add("gold", "Золото" if view == "strip" else "Золото на руках", money(data["gold"]),
        "На руках" if view == "strip" else "")
    # Лес и поддержка могут занять все три колонки. Золото тогда остаётся под первой.
    if view == "strip" and len(rows) > 3:
        gold = rows.pop()
        target = next(row for row in rows if row["key"] != "csMinute")
        target["hint"] = "Золото " + gold["value"]
    note = ""
    if view == "table":
        for row in rows:
            if row["key"] == "kdaRatio" and row["hint"] == score:
                row["hint"] = ""
        if rank.get("state") == "ready":
            note = f"{rank['name']} · за матч {rank['cs']:g} CS, {money(rank['gold'])} зол."
        elif rank:
            note = rank["name"] + (" · загрузка" if rank.get("state") == "loading" else " · нет данных")
    return dict(view=view, role=role, name=data["name"], champion=data["champion"],
                level=data["level"], score=score, rows=rows, rankNote=note, compact=compact)


def tempo_size(model):
    if model["view"] == "strip":
        return QSize(62 + 92 * len(model["rows"]), 57 if model["compact"] else 78)
    return QSize(264, 58 + 25 * len(model["rows"]) + (24 if model["rankNote"] else 0))


def draw_tempo(card, painter, model):
    theme = card.theme
    size = tempo_size(model)
    draw_panel(painter, QRectF(0, 0, size.width(), size.height()), theme)
    right = Qt.AlignmentFlag.AlignRight
    accent = QColor(theme.light)
    rows = model["rows"]
    card.icon(painter, model["champion"], 10, 10, 36)
    if model["view"] == "strip":
        width = 92
        for i, row in enumerate(rows):
            x = 57 + i * width
            if i:
                painter.fillRect(QRectF(x - 6, 11, 1, size.height() - 22), alpha(theme.light, 52))
            text(painter, row["label"], (x, 4, width - 10, 19), 12, MUTED)
            delta = row["delta"]
            color = GOLD if row["key"] == "gold" else FOREGROUND
            text(painter, row["value"], (x, 21, width - (48 if delta is not None else 10), 28), 20, color)
            if delta is not None:
                text(painter, number(delta, True), (x + width - 47, 22, 38, 28), 13, trend(delta))
            if not model["compact"]:
                text(painter, row["hint"], (x, 48, width - 11, 23), 12, accent)
        if not model["compact"]:
            text(painter, "Ур. " + str(model["level"]), (7, 48, 44, 23), 12, MUTED)
        return

    score = model["score"]
    text(painter, model["name"], (54, 6, 105 if score else 197, 22), 15)
    role = ROLES.get(model["role"], "Матч")
    text(painter, f"{role} · ур. {model['level']}", (54, 26, 195, 19), 12, MUTED)
    text(painter, score, (160, 8, 91, 22), 13, accent, right)
    painter.fillRect(QRectF(11, 50, 242, 1), alpha(theme.light, 52))
    for i, row in enumerate(rows):
        y = 51 + i * 25
        if i % 2 == 0:
            painter.fillRect(QRectF(7, y, 250, 25), alpha(theme.light, 12))
        delta = row["delta"]
        color = GOLD if row["key"] == "gold" else FOREGROUND
        text(painter, row["label"], (12, y, 80 if row["hint"] else 152, 25), 13, MUTED)
        text(painter, row["value"], (92, y, 53 if row["hint"] else 159, 25), 16, color, right)
        if row["hint"]:
            text(painter, row["hint"], (151, y, 57 if delta is not None else 100, 25), 12, accent, right)
        if delta is not None:
            text(painter, number(delta, True), (209, y, 42, 25), 13, trend(delta), right)
    if model["rankNote"]:
        text(painter, model["rankNote"], (12, size.height()-29, 240, 23), 12, MUTED)
