"""Координаты в физических пикселях относительно видимой части игрового окна."""

import configparser
import math
from pathlib import Path

from PySide6.QtCore import QRectF


def game_layout(roots=None):
    """Читаем только геометрию из game.cfg. Клиент и его учётные данные не нужны."""
    if roots is None:
        roots = [Path(drive + ":/Riot Games/League of Legends") for drive in "CDWE"]
        roots.append(Path.home() / "Riot Games/League of Legends")
    candidates = []
    for root in roots:
        path = root / "Config/game.cfg"
        try:
            stat = path.stat()
            if stat.st_size > 256 * 1024:
                continue
            cfg = configparser.ConfigParser(interpolation=None, strict=False)
            cfg.read_string(path.read_text(encoding="utf-8-sig"))
            width = cfg.getint("General", "Width", fallback=0)
            height = cfg.getint("General", "Height", fallback=0)
            values = {}
            if 800 <= width <= 15360 and 600 <= height <= 8640:
                values["display"] = (width, height)
            for key, setting in (("hud", "GlobalScale"), ("map", "MinimapScale")):
                if cfg.has_option("HUD", setting):
                    scale = cfg.getfloat("HUD", setting)
                    if math.isfinite(scale) and 0 <= scale <= (1 if key == "hud" else 3):
                        values[key] = round(scale * 100)
            if cfg.has_option("HUD", "FlipMiniMap"):
                values["left"] = cfg.getboolean("HUD", "FlipMiniMap")
            if values:
                candidates.append((stat.st_mtime, values))
        except (OSError, UnicodeError, configparser.Error, ValueError):
            continue
    return max(candidates, key=lambda entry: entry[0])[1] if candidates else {}


def regions(width, height, config, frame=None):
    # Ползунок HUD и ползунок мини-карты в клиенте независимы.
    extent = min(width * 0.48, height * (0.19 + 0.0008 * config["map"]))
    factor = 0.70 + 0.003 * config["hud"]
    result = {"Карта": QRectF(0 if config["left"] else width - extent, height - extent, extent, extent)}
    for key, ratio in (("Tab", 1.07), ("Магазин", 1.17)):
        w, h = min(width * 0.81, height * ratio * factor), height * 0.66 * factor
        result[key] = QRectF((width - w) / 2, (height - h) / 2, w, h)
    if frame:
        x0, _, x1, bottom, top = frame
        result["Tab"] = QRectF(x0, top, x1 - x0, bottom - top)
    return result


def near_map(width, height, w, h, config):
    mini = regions(width, height, config)["Карта"]
    space = height - h
    if mini.top() < h + 10 or w > width:
        return None
    return (0.012 if config["left"] else 0.988, (mini.top() - h - 10) / space)


def free_side(width, height, w, h, blocked):
    """Ищем вертикальный зазор на краях, не задевая закрытые области."""
    margin = 10
    if width < w + margin * 2 or height < h + margin * 2:
        return None
    ys = sorted({margin, *(math.ceil(rect.bottom()) + margin for rect in blocked)})
    for y in ys:
        if y + h > height - margin:
            break
        for x, side in ((margin, "left"), (width - w - margin, "right")):
            panel = QRectF(x, y, w, h).adjusted(-4, -4, 4, 4)
            if not any(panel.intersects(rect) for rect in blocked):
                return side, (x / (width - w), y / (height - h))
    return None


def nearest_gap(width, height, w, h, preferred, blocked):
    """Ближайшее свободное место. Позиция профиля при этом остаётся неизменной."""
    dx, dy = width - w, height - h
    if min(dx, dy) < 0:
        return None
    left, top = (round(d * v) for d, v in zip((dx, dy), preferred))
    obstacles = [r.adjusted(-5, -5, 5, 5) for r in blocked]

    def clear(x, y):
        box = QRectF(x, y, w, h)
        return not any(box.intersects(rect) for rect in obstacles)

    if clear(left, top):
        return preferred
    xs, ys = {0, left, dx}, {0, top, dy}
    for rect in obstacles:
        xs.update((math.floor(rect.left()-w), math.ceil(rect.right())))
        ys.update((math.floor(rect.top()-h), math.ceil(rect.bottom())))
    candidates = sorted(((x-left)**2 + (y-top)**2, x, y)
                        for x in xs if 0 <= x <= dx for y in ys if 0 <= y <= dy)
    for _, x, y in candidates:
        if clear(x, y):
            return x/max(1, dx), y/max(1, dy)
    return None
