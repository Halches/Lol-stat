"""Visual examples of the planned match overlays."""
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from textwrap import wrap
from PySide6.QtGui import QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget
from palette import BG, LINE_STRONG
from desktop.voice_catalog import ROLES

from overlay_themes import (
    BAD, DEFAULT_THEME, FOREGROUND, GOLD, GOOD, MUTED, THEMES, alpha, asset_folder, density, draw_panel, hud_font,
)


METRICS = (
    ("Фарм/мин", "7,4", "7,1", 1),
    ("Золото/мин", "386", "421", -1),
    ("KDA", "3,2", "2,8", 1),
    ("Уровень", "11", "12", -1),
)
STANDINGS = (
    ("Jinx", "Джинкс", 8420, True), ("Darius", "Дариус", 8110, False), ("Viktor", "Виктор", 7650, True),
    ("Ahri", "Ари", 7130, False), ("LeeSin", "Ли Син", 6810, True), ("Caitlyn", "Кейтлин", 6440, False),
    ("Sett", "Сетт", 5930, True), ("Rakan", "Рэйкан", 5290, False), ("Lux", "Люкс", 4920, True),
    ("RekSai", "Рек’Сай", 4700, False),
)
LANE_DIFFS = (-2180, 2110, 520, 1980, -370)
TEAM_GOLD = (33730, 31670)
TEAM_DIFF = TEAM_GOLD[0] - TEAM_GOLD[1]
OBJECTIVES = (("Дракон", "0:48", "Личинки", "0:22", 1),
              ("Дракон", "2:14", "Герольд", "1:06", 3),
              ("Дракон", "3:24", "Барон Нашор", "2:16", 2))


def money(value):
    return f"{value:,}".replace(",", " ")


def number(value, signed=False):
    if value is None:
        return "—"
    return (f"{value:+.1f}" if signed and value else f"{value:.1f}").replace(".", ",")


def fitted(value, width, size):
    return QFontMetrics(hud_font(size)).elidedText(value, Qt.TextElideMode.ElideRight, int(width))


def text(painter, value, rect, size=15, color=FOREGROUND, alignment=Qt.AlignmentFlag.AlignLeft):
    factor = getattr(painter.device(), "font_factor", 1)
    pixels = max(8, round(size*factor))
    # Важны последние цифры цены и знак разницы. Сначала уменьшаем кегль в узкой ячейке.
    floor = max(8, round(size*.79))
    while pixels > floor and QFontMetrics(hud_font(pixels)).horizontalAdvance(value) > rect[2]:
        pixels -= 1
    painter.setFont(hud_font(pixels))
    value = painter.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, int(rect[2]))
    painter.setPen(color)
    painter.drawText(QRectF(*rect), alignment | Qt.AlignmentFlag.AlignVCenter, value)


def purchase_source_lines(data):
    provider = data.get("provider") or ("Дальше по сборке" if data["source"] == "draft" else "Выбрано в магазине")
    metrics = QFontMetrics(hud_font(12))
    lines = []
    for word in provider.split():
        if lines and metrics.horizontalAdvance(lines[-1] + " " + word) <= 211:
            lines[-1] += " " + word
        else:
            lines.append(word)
    return lines or [""]


def triangle(painter, x, y, direction, color, size=5):
    points = {
        "up": [(0, -1), (-1, .65), (1, .65)],
        "down": [(0, 1), (-1, -.65), (1, -.65)],
        "left": [(-1, 0), (.65, -1), (.65, 1)],
        "right": [(1, 0), (-.65, -1), (-.65, 1)],
    }
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawPolygon(QPolygonF([QPointF(x + sx * size, y + sy * size) for sx, sy in points[direction]]))


def trend(value):
    return GOOD if value > 0 else BAD if value < 0 else MUTED


def metric_rows(data, compact):
    rank, goal = data.get("rank"), data.get("csTarget")
    role = data.get("role")
    farm = ("Фарм/мин" + (f" · {number(goal)}" if goal else ""), number(data["csMinute"]), data.get("csDelta"))
    kda = ("KDA" + (f" · {number(rank['kda'])}" if rank and rank.get("kda") is not None else ""),
           number(data.get("kdaRatio")), data.get("kdaDelta"))
    gold = ("Наличные", money(data["gold"]), None)
    score = (f"Ур. {data['level']} · У / С / П", " / ".join(map(str, data["kda"])), None)
    rows = []
    if role == "UTILITY":
        if "vision" in data:
            rows.append(("Обзор", number(data["vision"]), None))
        if "participation" in data:
            rows.append(("Участие", f"{data['participation']}%", None))
        rows.extend((kda, gold, score))
    else:
        if role == "JUNGLE" and data.get("next"):
            event = data["next"]
            seconds = event["seconds"]
            rows.append((event["name"], f"{seconds//60}:{seconds%60:02}", None))
        rows.extend((farm, gold, kda, score))
    return rows[:2] if compact else rows


class SampleCard(QWidget):
    dimensions = {
        "metrics": (235, 134), "lane": (201, 58), "standings": (232, 339),
        "purchase": (235, 83), "objectives": (185, 61), "tab": (254, 69),
    }

    def __init__(self, _artwork, _catalog, *, kind, demo=False):
        super().__init__()
        self.kind = kind
        self.theme = THEMES[DEFAULT_THEME]
        self.scale = 1
        self.compact = False
        self.phase = 0
        self.demo_role = None
        self.font_factor = 1
        self.frames = {}
        self.artwork = _artwork
        self.artwork.changed.connect(self.update)

    def text_lines(self, content):
        return [part for line in (content.get("lines") or [])
                for part in (wrap(line, int(38 / self.font_factor)) or [""])]

    def set_content(self, _sample):
        self.live_content = _sample if _sample.get("lines") is not None else None
        self.live_lines = self.text_lines(_sample)
        self.setToolTip("\n".join(_sample.get("lines") or []))
        self.setAccessibleDescription(self.toolTip())
        self.updateGeometry()
        self.update()

    def set_appearance(self, theme, scale):
        self.theme, self.scale = theme, scale
        self.updateGeometry()
        self.update()

    def set_compact(self, compact):
        if self.compact != compact:
            self.compact = compact
            self.updateGeometry()
            self.update()

    def sizeHint(self):
        width, height = self.dimensions[self.kind]
        if getattr(self, "live_content", None):
            if self.live_content.get("visual") is not None:
                width, height = self.dimensions[self.kind]
                if self.kind == "metrics":
                    rank = self.live_content["visual"].get("rank")
                    rows = metric_rows(self.live_content["visual"], self.compact)
                    width, height = 235, 55 + len(rows)*26 + (32 if rank and not self.compact else 0)
                if self.kind == "objectives" and any(self.live_content["visual"].get(k) for k in ("alert", "countdown")):
                    width, height = 235, 54
                if self.kind == "purchase":
                    data = self.live_content["visual"]
                    height += 18 * (len(purchase_source_lines(data)) - 1)
                    if data.get("components") and not self.compact:
                        height += 21
                if self.kind == "standings":
                    height = 39 + 30 * len(self.live_content["visual"]["rows"])
            else:
                width, height = ((408, 38) if self.live_content.get("single") else
                                 (330, 42 + len(self.live_lines) * 23))
        return QSize(round(width * self.scale), round(height * self.scale))

    def pixmap(self, name):
        content = getattr(self, "live_content", None)
        if content and content.get("visual") and self.kind not in {"objectives", "tab"}:
            version = content["visual"].get("version")
            if version:
                category = "item" if str(name).isdigit() else "champion"
                return self.artwork.image(f"https://ddragon.leagueoflegends.com/cdn/{version}/img/{category}/{name}.png")
        if name not in self.frames:
            self.frames[name] = QPixmap(str(asset_folder("overlay-preview") / f"{name}.png"))
        return self.frames[name]

    def icon(self, painter, name, x, y, size):
        image = self.pixmap(name)
        if not image.isNull():
            painter.drawPixmap(QRectF(x, y, size, size), image, QRectF(image.rect()))

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        content = getattr(self, "live_content", None)
        if content and content.get("visual") is not None:
            painter.scale(self.scale, self.scale)
            self.draw_live(painter, content["visual"])
            return
        if content:
            painter.scale(self.scale, self.scale)
            draw_panel(painter, QRectF(0, 0, self.width() / self.scale, self.height() / self.scale), self.theme)
            if content.get("single"):
                text(painter, content["lines"][0], (12, 4, 384, 30), size=14, alignment=Qt.AlignmentFlag.AlignHCenter)
                return
            text(painter, content["title"], (12, 6, 306, 27), size=14)
            for index, line in enumerate(self.live_lines):
                text(painter, line, (12, 34 + index * 23, 306, 23), size=12)
            return
        width, height = self.dimensions[self.kind]
        painter.scale(self.width() / width, self.height() / height)
        if self.kind != "tab":
            draw_panel(painter, QRectF(0, 0, width, height), self.theme)
        getattr(self, f"draw_{self.kind}")(painter)

    def draw_live(self, painter, data):
        width, height = self.sizeHint().width() / self.scale, self.sizeHint().height() / self.scale
        if self.kind != "tab":
            draw_panel(painter, QRectF(0, 0, width, height), self.theme)
        if self.kind == "standings":
            self.draw_standings(painter)
        elif self.kind == "metrics":
            self.icon(painter, data["champion"], 10, 8, 34)
            rank = data.get("rank")
            title = rank["name"] if rank else ""
            text(painter, fitted(data["name"], 169, 15), (53, 5, 170, 21), 15)
            role = ROLES.get(data.get("role"), "Матч")
            subtitle = role + (" · цель помощника" if data.get("csTarget") else " · данные игры")
            if rank:
                subtitle = f"{role} · {title}"
                if rank["state"] != "ready":
                    subtitle = f"{title} · " + ("загрузка" if rank["state"] == "loading" else "нет данных")
            text(painter, subtitle, (53, 25, 170, 17), 11, MUTED)
            rows = metric_rows(data, self.compact)
            for index, (name, value, delta) in enumerate(rows):
                y = 47 + index*26
                if index % 2 == 0:
                    painter.fillRect(QRectF(8,y,219,25),alpha(self.theme.light,13))
                text(painter,name,(13,y,100,25),13,MUTED)
                text(painter,value,(109,y,55 if delta is not None else 111,25),16,FOREGROUND,Qt.AlignmentFlag.AlignRight)
                if delta is not None:
                    text(painter,number(delta, True),(165,y,55,25),14,trend(delta),Qt.AlignmentFlag.AlignRight)
            if rank and not self.compact:
                line = (f"За матч · {number(rank['cs'])} CS · {money(rank['gold'])} зол."
                        if rank.get("games") else "Ожидаем данные ранга" if rank["state"] == "loading" else "Сравнение недоступно")
                y = 49 + len(rows)*26
                text(painter, line, (11, y, 213, 18), 12, MUTED, Qt.AlignmentFlag.AlignHCenter)
                source = "Lolalytics · EUW" + ("  /  Цель CS · помощник" if data.get("csTarget") else "")
                text(painter, source, (11, y+17, 213, 17), 10, MUTED, Qt.AlignmentFlag.AlignHCenter)
        elif self.kind == "lane":
            self.icon(painter,data["champion"],10,9,40)
            text(painter,data["name"],(59,5,130,22),13)
            difference=data["difference"]
            text(painter,f"{difference:+.0f}",(59,27,130,25),19,trend(difference),Qt.AlignmentFlag.AlignRight)
        elif self.kind == "purchase":
            self.draw_purchase(painter, data)
        elif self.kind == "objectives":
            share=self.pixmap("objective-portraits")
            alert = data.get("alert") or data.get("countdown")
            if alert:
                index = alert["icon"]
                if not share.isNull():
                    w, h = share.width()/2, share.height()/2
                    painter.drawPixmap(QRectF(9, 9, 36, 36), share, QRectF(index%2*w, index//2*h, w, h))
                text(painter, alert["name"], (52, 6, 126, 42), 14)
                seconds = alert["seconds"]
                text(painter, f"{seconds//60}:{seconds%60:02}", (177, 6, 48, 42), 18, GOLD, Qt.AlignmentFlag.AlignRight)
                return
            events=data["events"]
            dragon=next((e for e in reversed(events) if e["kind"]=="DragonKill"),None)
            upper=next((e for e in reversed(events) if e["kind"]!="DragonKill"),None)
            for x,index,event in ((8,0,dragon),(98,{"HordeKill":1,"BaronKill":2,"HeraldKill":3}.get((upper or {}).get("kind"),1),upper)):
                if not share.isNull():
                    cell_w,cell_h=share.width()/2,share.height()/2
                    painter.drawPixmap(QRectF(x,11,34,34),share,QRectF(index%2*cell_w,index//2*cell_h,cell_w,cell_h))
                value=f"{event['elapsed']//60}:{event['elapsed']%60:02}" if event else "—"
                text(painter,value,(x+35,9,50,26),14)
            text(painter,"После убийства",(10,43,165,16),10,MUTED)
        elif self.kind == "tab":
            draw_team_bar(painter,QRectF(12,7,230,28),self.theme,data["gold"])
            for index,value in enumerate(data["differences"]):
                rect=QRectF(11+47*index,40,44,23)
                if value is None:
                    text(painter,"—",(rect.x(),rect.y(),rect.width(),rect.height()),13,MUTED,Qt.AlignmentFlag.AlignHCenter)
                else:
                    draw_comparison(painter,rect,self.theme,value)

    def draw_metrics(self, painter):
        text(painter, "Пример", (107, 4, 96, 22), 13, MUTED, Qt.AlignmentFlag.AlignRight)
        rows = METRICS
        if self.demo_role == "UTILITY":
            rows = (("Обзор", "24", "21", 1), ("Участие", "62%", "67%", -1), *METRICS[2:])
        elif self.demo_role == "JUNGLE":
            rows = (("Дракон", "1:24", "", 0), *METRICS[:3])
        for i, (name, current, reference, direction) in enumerate(rows):
            y = 27 + i * 25
            if i % 2 == 0:
                painter.fillRect(QRectF(8, y, 219, 25), alpha(self.theme.light, 13))
            text(painter, name, (13, y, 100, 25), 13, MUTED)
            text(painter, current, (115, y, 39, 25), 16, trend(direction), Qt.AlignmentFlag.AlignRight)
            text(painter, reference, (161, y, 42, 25), 13, MUTED, Qt.AlignmentFlag.AlignRight)
            if direction:
                triangle(painter, 217, y + 12, "up" if direction > 0 else "down", trend(direction), 4)

    def draw_lane(self, painter):
        self.icon(painter, "Ahri", 10, 9, 40)
        text(painter, "Ари", (59, 9, 58, 40), 15)
        triangle(painter, 120, 29, "up", GOOD, 5)
        text(painter, "+520", (130, 9, 59, 40), 19, GOOD, Qt.AlignmentFlag.AlignRight)

    def draw_standings(self, painter):
        live = getattr(self, "live_content", None)
        visual = live.get("visual") if live else None
        ranked = visual["rows"] if visual else STANDINGS
        if not ranked:
            return
        highest_cost = max(1, ranked[0][2] or 0)
        title = "Предметы · обновление…" if visual and visual.get("stale") else "Стоимость предметов"
        text(painter, title, (12, 6, 208, 21), 12, MUTED)
        for rank, (champion, name, cost, ally) in enumerate(ranked, 1):
            y = 31 + (rank - 1) * 30
            color = GOOD if ally else BAD
            painter.fillRect(QRectF(7, y, 218, 27), alpha(color, 31))
            painter.fillRect(QRectF(7, y, 2, 27), alpha(color, 164))
            text(painter, str(rank) if cost is not None else "—", (11, y, 17, 27), 12, MUTED, Qt.AlignmentFlag.AlignRight)
            self.icon(painter, champion, 35, y + 2, 23)
            text(painter, fitted(name, 93, 13), (65, y + 1, 93, 18), 13)
            text(painter, money(cost) if cost is not None else "—", (160, y + 1, 58, 18), 14,
                 FOREGROUND if cost is not None else MUTED, Qt.AlignmentFlag.AlignRight)
            if cost is None:
                continue
            painter.fillRect(QRectF(65, y + 21, 153, 3), alpha(FOREGROUND, 33))
            painter.fillRect(QRectF(65, y + 21, 153 * cost / highest_cost, 3), alpha(color, 190))

    def draw_purchase(self, painter, data=None):
        if data is None:
            data = dict(item=3100, name="Гроза личей", price=640, progress=.72, source="draft", provider="Lolalytics")
        self.icon(painter, str(data["item"]), 10, 12, 41)
        text(painter, fitted(data["name"], 162, 13), (60, 5, 164, 21), 13)
        source_lines = purchase_source_lines(data)
        for index, line in enumerate(source_lines):
            text(painter, fitted(line, 211, 12), (11, 58 + 18 * index, 213, 20), 12, MUTED)
        amount = f"Ещё {money(data['price'])}" if data["price"] else "Хватает"
        text(painter, amount, (60, 24, 163, 23), 16, GOLD if data["price"] else GOOD)
        if data.get("components") and not self.compact:
            text(painter, fitted("Есть · " + ", ".join(data["components"]), 211, 12), (11, 61 + 18 * len(source_lines), 213, 21), 12, MUTED)
        painter.fillRect(QRectF(60, 51, 163, 4), alpha(FOREGROUND, 40))
        painter.fillRect(QRectF(60, 51, 163 * data["progress"], 4), GOLD if data["price"] else GOOD)

    def draw_objectives(self, painter):
        share = self.pixmap("objective-portraits")
        cell_w, cell_h = share.width() / 2, share.height() / 2
        _, dragon_time, _, top_time, top_icon = OBJECTIVES[self.phase]
        for x, index, value in ((8, 0, dragon_time), (98, top_icon, top_time)):
            if not share.isNull():
                source = QRectF(index % 2 * cell_w, index // 2 * cell_h, cell_w, cell_h)
                painter.drawPixmap(QRectF(x, 11, 34, 36), share, source)
            text(painter, value, (x + 35, 11, 50, 36), 15, GOLD if value.startswith("0:") else FOREGROUND)
        painter.setPen(QPen(alpha(self.theme.light, 75), 1))
        painter.drawLine(QPointF(92, 15), QPointF(92, 46))

    def draw_tab(self, painter):
        draw_team_bar(painter, QRectF(12, 7, 230, 28), self.theme)
        for index, value in enumerate(LANE_DIFFS):
            draw_comparison(painter, QRectF(11 + 47 * index, 40, 44, 23), self.theme, value)


def draw_team_bar(painter, rect, theme, gold=None, own_left=True, caption=""):
    # Match the scoreboard's side edges and leave its own top border visible at the join.
    left, top = rect.left() + .5, rect.top() + .5
    right, bottom = rect.right() - .5, rect.bottom()
    corner = min(8, rect.height() * .28)
    outline = QPainterPath(QPointF(left, bottom))
    outline.lineTo(left, top + corner)
    outline.lineTo(left + corner, top)
    outline.lineTo(right - corner, top)
    outline.lineTo(right, top + corner)
    outline.lineTo(right, bottom)

    surface = QLinearGradient(0, top, 0, bottom)
    surface.setColorAt(0, alpha(theme.base, density(painter, 237)))
    surface.setColorAt(1, alpha(BG, density(painter, 230)))
    painter.fillPath(outline, surface)
    trim = QLinearGradient(0, top, 0, bottom)
    trim.setColorAt(0, alpha(theme.light, 209))
    trim.setColorAt(1, alpha(LINE_STRONG, 226))
    painter.setPen(QPen(trim, 1))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(outline)

    stripe = QRectF(rect.left() + 9, rect.bottom() - 8, rect.width() - 18, 4)
    gold = gold if gold is not None else TEAM_GOLD
    split = stripe.width() * (gold[0] / sum(gold) if sum(gold) else .5)
    painter.fillRect(QRectF(stripe.left(), stripe.top(), split, stripe.height()), GOOD if own_left else BAD)
    painter.fillRect(QRectF(stripe.left() + split, stripe.top(), stripe.width() - split, stripe.height()), BAD if own_left else GOOD)
    difference = (gold[0] - gold[1]) * (1 if own_left else -1)
    size = min(22, rect.height() * .57)
    if caption and rect.width() > 380:
        for edge, value, color in ((0, gold[0], GOOD if own_left else BAD), (1, gold[1], BAD if own_left else GOOD)):
            text(painter, money(value), (rect.left()+14, rect.top(), rect.width()-28, rect.height()-8), size,
                 color, Qt.AlignmentFlag.AlignRight if edge else Qt.AlignmentFlag.AlignLeft)
        if rect.width() < size * 30:
            caption = "Предметы · "
    text(painter, caption + f"{difference:+,}".replace(",", " "),
         (rect.left(), rect.top(), rect.width(), rect.height() - 8), size,
         trend(difference), Qt.AlignmentFlag.AlignHCenter)


def draw_comparison(painter, rect, theme, value, own_left=True):
    draw_panel(painter, rect, theme)
    color = trend(value)
    text(painter, f"{value:+}" if value else "0", (rect.left(), rect.top(), rect.width(), rect.height() * .60),
         min(20, rect.height() * .48), color, Qt.AlignmentFlag.AlignHCenter)
    if value:
        triangle(painter, rect.center().x(), rect.top() + rect.height() * .74, "left" if (value > 0) == own_left else "right",
                 color, min(5, rect.height() * .16))


class ScoreboardDecoration(QWidget):
    """Draw only the attached banner and the five badges in the native gutter."""

    def __init__(self, artwork=None):
        super().__init__()
        self.artwork = artwork
        if artwork:
            artwork.changed.connect(self.update)
        self.extra = 0
        self.theme = THEMES[DEFAULT_THEME]
        self.rows = 0
        self.header = 0
        self.bar = 0
        self.scale = 1
        self.live = None

    def draw_lane(self, painter):
        lane = self.live["lane"]
        painter.save()
        painter.scale(self.scale, self.scale)
        width, height = self.width() / self.scale, self.extra / self.scale
        center = width / 2
        painter.fillRect(QRectF(0, 0, width, height), alpha(self.theme.base, 237))
        for left, player in ((True, lane["me"]), (False, lane["opponent"])):
            x = 10 if left else width - 37
            if self.artwork and self.live.get("version"):
                url = f"https://ddragon.leagueoflegends.com/cdn/{self.live['version']}/img/champion/{player['champion']}.png"
                portrait = self.artwork.image(url)
                if not portrait.isNull():
                    painter.drawPixmap(QRectF(x, 4, 27, 27), portrait, QRectF(portrait.rect()))
            side = "Ты" if left else "Соперник"
            title = f"{side} · {player['name']}" if width >= 740 else side
            if width >= 960:
                title += f" · {money(player['items'])} зол."
            space = center - 213
            text(painter, fitted(title, space, 14), (44 if left else width-44-space, 0, space, height), 14,
                 FOREGROUND, Qt.AlignmentFlag.AlignLeft if left else Qt.AlignmentFlag.AlignRight)
        for x, name, key, span in ((-160, "Предметы", "items", 143), (-17, "CS", "cs", 80), (63, "Ур.", "level", 94)):
            value = lane["delta"][key]
            delta = "—" if value is None else f"{value:+}" if value else "0"
            text(painter, f"{name}  {delta}", (center+x, 0, span, height), 15,
                 trend(value or 0), Qt.AlignmentFlag.AlignHCenter)
        painter.restore()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.extra and self.live and self.live.get("lane"):
            self.draw_lane(painter)
        draw_team_bar(painter, QRectF(0, self.extra, self.width(), self.bar), self.theme,
                      self.live["gold"] if self.live else None,
                      self.live["ownLeft"] if self.live else True,
                      "Предметы команд · " if self.live else "")
        step = self.rows / 5
        label_width = min(54 * self.scale, step)
        label_height = min(33 * self.scale, step * .74)
        for index, value in enumerate(self.live["differences"] if self.live else LANE_DIFFS):
            y = self.header + (index + .5) * step - label_height / 2
            if value is not None:
                draw_comparison(painter, QRectF((self.width() - label_width) / 2, y, label_width, label_height),
                                self.theme, value, self.live["ownLeft"] if self.live else True)
