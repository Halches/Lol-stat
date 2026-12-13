"""Read the queued shop item from the standard bottom HUD, without game writes."""
import io
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from time import monotonic
from urllib.request import Request

from desktop.game_capture import capture_client
from desktop.task_queue import QueueExecutor
from response_limits import IMAGE_BYTES, parse_json, read_limited, urlopen


def _cached_asset(path, url, decode):
    """Кешируем только разобранные данные. При сбое прежний корректный файл не меняется."""
    if path.is_symlink() or path.is_junction():
        raise ValueError("Переадресация файла кеша запрещена")
    if path.is_file():
        try:
            with path.open("rb") as stream:
                data = read_limited(stream, IMAGE_BYTES)
            return decode(data)
        except ValueError:
            path.unlink(missing_ok=True)
            raise
    with urlopen(Request(url, headers={"User-Agent": "LoL Helper"}), timeout=4) as reply:
        data = read_limited(reply, IMAGE_BYTES)
    result = decode(data)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    return result


def load_templates(version, item_ids, cache=None):
    import cv2
    import numpy as np
    from PIL import Image
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}", version):
        raise ValueError("Неверная версия каталога")
    root = (Path(cache) if cache else Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "LoLHelper/quick-buy") / version
    if any(folder.is_symlink() or folder.is_junction() for folder in (root, root.parent, root.parent.parent)):
        raise ValueError("Перенаправление папки шаблонов запрещено")
    root.mkdir(parents=True, exist_ok=True)
    base = f"https://ddragon.leagueoflegends.com/cdn/{version}/"

    def catalog(raw):
        metadata = parse_json(raw)
        if (not isinstance(metadata, dict) or metadata.get("version") != version
                or not isinstance(metadata.get("data"), dict) or not 1 <= len(metadata["data"]) <= 10_000):
            raise ValueError("Неверный каталог предметов")
        valid = {}
        for key, item in metadata["data"].items():
            if not re.fullmatch("[0-9]{1,10}", key) or not isinstance(item, dict):
                continue
            info, parts = item.get("image"), item.get("from", [])
            gold = item.get("gold") or {}
            if (not isinstance(info, dict) or not isinstance(info.get("sprite"), str)
                    or not re.fullmatch(r"item[0-9]{1,3}\.png", info["sprite"])
                    or not isinstance(item.get("name", ""), str) or not isinstance(gold, dict)
                    or type(gold.get("total", 0)) not in (int, float) or not isinstance(parts, list)
                    or len(parts) > 16 or not all(isinstance(component, (int, str)) for component in parts)):
                continue
            x, y, w, h = (info.get(k) for k in ("x", "y", "w", "h"))
            if (all(type(value) is int for value in (x, y, w, h))
                    and 0 <= x < x+w <= 2048 and 0 <= y < y+h <= 2048 and max(w, h) <= 128):
                valid[key] = item
        if not valid or len({item["image"]["sprite"] for item in valid.values()}) > 64:
            raise ValueError("Некорректный список шаблонов")
        return valid

    pixels_left = 20_000_000

    def sprite(raw):
        nonlocal pixels_left
        try:
            with Image.open(io.BytesIO(raw), formats=["PNG"]) as image:
                pixels = image.width * image.height
                if (max(image.size) > 2048 or pixels > pixels_left or image.is_animated):
                    raise ValueError("Недопустимые размеры шаблона")
                pixels_left -= pixels
                return cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
        except (OSError, Image.DecompressionBombError, cv2.error) as error:
            raise ValueError("Повреждённый шаблон предмета") from error

    metadata = _cached_asset(root / "items.json", base + "data/ru_RU/item.json", catalog)
    sprites, templates, equivalent = {}, {}, set()
    for key in sorted(item_ids, key=int):
        if key not in metadata:
            continue
        item = metadata[key]
        info = item["image"]
        name = info["sprite"]
        x, y, w, h = (info[k] for k in ("x", "y", "w", "h"))
        if name not in sprites:
            sprites[name] = _cached_asset(root / name, base + "img/sprite/" + name, sprite)
        icon = sprites[name][y:y+h, x:x+w]
        if icon.shape == (h, w):
            # Some internal IDs have exactly the same face, name, price and
            # recipe. Keep their canonical ID without creating false ambiguity.
            signature = (icon.tobytes(), item.get("name"), (item.get("gold") or {}).get("total"), tuple(item.get("from", [])))
            if signature in equivalent:
                continue
            equivalent.add(signature)
            templates[int(key)] = icon
    if not templates:
        raise ValueError("Нет пригодных шаблонов предметов")
    return templates


def hud_region(width, height):
    # Запас вокруг зоны поиска для полного значка даже у границы.
    margin = round(height * .042) + 2
    x, y = max(0, round(width * .43) - margin), max(0, round(height * .92) - margin)
    return x, y, min(width, round(width * .76) + margin) - x, height - y


def detect_item(image, templates, *, full_size=None):
    """Require the lower circular HUD button and an unambiguous item face."""
    import cv2
    import numpy as np
    cv2.setNumThreads(1)
    w, h = full_size or image.size
    if h < 480 or w < 640:
        return None
    left, top = hud_region(w, h)[:2] if full_size else (0, 0)
    rgb = np.asarray(image.convert("RGB"))
    x0, y0 = round(w*.43), round(h*.92)
    gray = cv2.cvtColor(rgb[y0-top:, x0-left:round(w*.76)-left], cv2.COLOR_RGB2GRAY)
    circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, 1, max(10, h*.012),
                              param1=100, param2=23, minRadius=max(8, round(h*.008)), maxRadius=round(h*.027))
    if circles is None:
        return None
    candidates = []
    for x, y, radius in circles[0]:
        if not h-radius*2.2 < y+y0 < h-radius*.6:
            continue
        if not any(abs(xx-x) < radius*.3 and radius*1.8 < y-yy < radius*3.5
                   and .6 < rr/radius < 1.5 for xx, yy, rr in circles[0]):
            continue
        candidates.append((round(x+x0), round(y+y0), round(radius)))
    # The queued item is the rightmost paired button, below Recall. Restrict
    # work to two candidates; never search inventory squares for a recommendation.
    ranks = {}
    locations = {}
    for x, y, radius in sorted(candidates, reverse=True)[:2]:
        edge = min(round(radius*1.5), x, y, w-x-1, h-y-1)
        patch = cv2.cvtColor(rgb[y-top-edge:y-top+edge+1, x-left-edge:x-left+edge+1], cv2.COLOR_RGB2GRAY)
        if patch.shape != (edge*2+1, edge*2+1):
            continue
        def score(source, sizes, patch=patch, edge=edge, radius=radius):
            best = -1.
            for size in sizes:
                icon = cv2.resize(source, (size, size), interpolation=cv2.INTER_AREA)
                margin = round(size*.2)
                face = icon[margin:-margin, margin:-margin]
                if face.std() < 8 or face.shape[0] > patch.shape[0]:
                    continue
                scores = cv2.matchTemplate(patch, face, cv2.TM_CCOEFF_NORMED)
                # Accommodate a few physical pixels of the ring/face offset.
                centre = edge - face.shape[0]//2
                delta = max(2, round(radius*.2))
                local = scores[max(0,centre-delta):centre+delta+1, max(0,centre-delta):centre+delta+1]
                if local.size:
                    best = max(best, float(local.max()))
            return best
        coarse = {key: score(source, sorted({max(14,round(radius*f)) for f in (1.45,1.65,1.85,2.05)}))
                  for key,source in templates.items()}
        for key in sorted(coarse, key=coarse.get, reverse=True)[:12]:
            best = score(templates[key], range(max(14,round(radius*1.2)),round(radius*2.3)+1,2))
            if best > ranks.get(key, -1):
                ranks[key], locations[key] = best, (x,y,radius)
    ordered = sorted(ranks, key=ranks.get, reverse=True)
    if not ordered or ranks[ordered[0]] < .78 or len(ordered) > 1 and ranks[ordered[0]]-ranks[ordered[1]] < .10:
        return None
    key = ordered[0]
    return {"item": key, "confidence": ranks[key], "circle": locations[key], "source": "screen"}


def capture_item(rect, templates, valid=None):
    from cv2 import error
    w, h = rect[2:]
    image = capture_client(rect, region=hud_region(w, h), valid=valid)
    if image is None:
        return None
    with image:
        try:
            return detect_item(image, templates, full_size=(w, h))
        except error:
            return None


class QuickBuyReader:
    def __init__(self):
        self.executor = QueueExecutor(max_workers=1, priority=60)
        self.job = None
        self.templates = None
        self.version = None
        self.context = None
        self.candidate = None
        self.after = self.seen = 0
        self.status = {"state": "inactive", "source": "screen"}

    def poll(self, rect, session, catalog):
        version = catalog.get("patch")
        context = rect, session, version
        now = monotonic()
        if context != self.context:
            self.context, self.candidate = context, None
            self.status = {"state": "searching" if rect else "inactive", "source": "screen"}
            self.after = 0
        if self.candidate is not None and now-self.seen > 2.5:
            self.status = {"state": "searching", "source": "screen"}
            self.candidate = None
        if version != self.version:
            self.version, self.templates = version, None
        if self.job and self.job[2].done():
            requested, kind, job = self.job
            self.job = None
            try:
                result = job.result()
                if kind == "templates" and requested == version:
                    self.templates = result
                elif kind == "capture" and requested == context and rect:
                    self.status = {"state": "searching", "source": "screen"}
                    if result and result["item"] == self.candidate:
                        self.status = dict(result, state="ready")
                    self.seen = now
                    self.candidate = result["item"] if result else None
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, ImportError, AttributeError):
                if requested == context or kind == "templates" and requested == version:
                    self.candidate = None
                    self.status = {"state": "unavailable", "source": "screen"}
                    self.after = now + (15 if kind == "templates" else 1)
        if rect and not self.job and now >= self.after:
            if self.templates is None:
                self.status = {"state": "loading_templates", "source": "screen"}
                self.job = version, "templates", self.executor.submit(load_templates, version, tuple(catalog.get("items", {})))
            else:
                self.after = now+.65
                request = self.context
                self.job = request, "capture", self.executor.submit(
                    capture_item, rect, self.templates, lambda: self.context is request)
        return self.status if rect else {"state": "inactive", "source": "screen"}

    def close(self):
        self.context = None
        self.executor.shutdown(wait=False, cancel_futures=True)


def remaining_price(item_id, owned, items, *, credited=None):
    """Credit each actually owned recipe component at most once."""
    from collections import Counter
    bag = Counter(map(str, owned))
    consumed = []
    visits = 0

    def cost(key, path=(), component=False):
        nonlocal visits
        visits += 1
        if key in path or len(path) > 12 or visits > 512:
            raise ValueError("Некорректная схема сборки предмета")
        if component and bag[key]:
            bag[key] -= 1
            consumed.append(key)
            return 0
        item = items.get(key, {})
        total = item.get("g", (item.get("gold") or {}).get("total"))
        if type(total) not in (int, float) or not 0 <= total <= 1_000_000:
            raise ValueError("Неизвестная цена")
        parts = item.get("from", [])
        if not isinstance(parts, list) or len(parts) > 16:
            raise ValueError("Некорректные компоненты")
        child_total = sum(items.get(str(k), {}).get("g", (items.get(str(k), {}).get("gold") or {}).get("total", -1)) for k in parts)
        if child_total > total:
            raise ValueError("Invalid component prices")
        return total-child_total+sum(cost(str(k), (*path,key), True) for k in parts)
    try:
        result = cost(str(item_id))
        if credited is not None:
            credited.extend(consumed)
        return result
    except (ValueError, TypeError, AttributeError):
        return None
