"""Read-only live cards. No demonstration values are used in a match."""
from time import monotonic
from concurrent.futures import CancelledError
from PySide6.QtCore import QObject, Signal, QTimer
from desktop.task_queue import QueueExecutor
from .voice_assistant import read_live
from .build_compatibility import normalize_patch
from .voice_rules import Catalog, game_snapshot
from .quick_buy import QuickBuyReader
from .overlay_data import fetch_tier, lane_comparison, objective_alert, purchase_card, role_metrics, upcoming
from rank_labels import TIER_RU
from .worker import foreground_game


def overlay_context(companion):
    limited = getattr(companion, "overlay_context", None)
    if isinstance(limited, dict) and limited.get("limited") is True:
        return limited
    return companion.voice_context or {}


def live_cards(raw, catalog, role="", build=None, quick_buy=None, *, options=None, comparison=None):
    # При обновлении слотов один инвентарь может отсутствовать. Отмечаем его
    # неизвестным только в карточках, исходный ответ для остальных сервисов не меняем.
    if isinstance(raw, dict) and isinstance(raw.get("allPlayers"), list):
        players = raw["allPlayers"]
        raw = dict(raw, allPlayers=[
            dict(p, items=[{"itemID": None}]) if isinstance(p, dict) and (
                not isinstance(p.get("items"), list) or not all(isinstance(i, dict) for i in p["items"])
            ) else p for p in players
        ])
    game = game_snapshot(raw, Catalog(catalog), role)
    if game is None:
        return {}
    me = game.me
    options = options or {}
    cs = "—" if me["cs"] is None else str(me["cs"])
    cards = {"metrics": {"title": "Показатели матча", "lines": [
        f"Фарм: {cs} · уровень {me['lvl']}", f"KDA: {me['k']} / {me['d']} / {me['a']}",
        f"Наличные: {int(game.gold)}"]}}
    version = catalog.get("patch")
    cards["metrics"]["visual"] = {"version": version, "champion": me["c"],
        "name": catalog.get("names", {}).get(me["c"], me["c"]), "cs": cs,
        "csMinute": round(me["cs"] / (game.t / 60), 1) if me["cs"] is not None and game.t > 0 else None,
        "gold": int(game.gold), "level": me["lvl"], "kda": [me["k"],me["d"],me["a"]],
        "role": game.role, "goldMinute": None}
    metrics = cards["metrics"]["visual"]
    metrics["checkpointDeaths"] = me["d"] if me.get("deaths_known") else None
    metrics["checkpointVision"] = me["ward"] if me.get("ward_known") else None
    limited = options.get("limited", False)
    practice = game.mode == "PRACTICETOOL" or options.get("queue") == 3140
    if limited and game.mode != "CLASSIC":
        return {}
    metrics.update(role_metrics(game, practice))
    metrics["limited"] = limited
    game_patch = normalize_patch(options.get("gamePatch"))
    metrics["guideCompatible"] = bool(version and (not game_patch or game_patch == normalize_patch(version)))
    if game.opp and sum(p["pos"] == game.role for p in game.allies) == 1:
        metrics["opponent"] = game.opp["c"]
    goal = None if limited or game.role == "UTILITY" else options.get("csTarget")
    rate = metrics["csMinute"]
    metrics["source"] = "Данные игры"
    metrics["targetSource"] = "Цель помощника" if goal else None
    metrics["csTarget"] = goal
    metrics["csDelta"] = round(rate - goal, 1) if goal and rate is not None else None
    if metrics["scoreKnown"]:
        metrics["kdaRatio"] = round((me["k"] + me["a"]) / max(1, me["d"]), 1)
    else:
        metrics.update(kda=None, kdaRatio=None)
        cards["metrics"]["lines"][1] = "KDA: —"
    rank = comparison(game, options.get("tier")) if comparison and not (limited or practice) else None
    metrics["rank"] = rank
    metrics["kdaDelta"] = (round(metrics["kdaRatio"] - rank["kda"], 1)
                           if metrics["scoreKnown"] and rank and rank.get("kda") is not None else None)
    if rank and rank.get("games"):
        cards["metrics"]["lines"].append(
            f"{rank['name']} · {rank['games']} игр · за матч {rank['cs']} CS, {rank['gold']} золота · KDA {rank['kda']}")
    events = [event for event in game.events if event.get("EventName") in {"DragonKill", "BaronKill", "HeraldKill", "HordeKill"}]
    names = {"DragonKill": "Дракон", "BaronKill": "Барон", "HeraldKill": "Герольд", "HordeKill": "Личинки"}
    cards["objectives"] = {"title": "Объекты · события", "lines": [
        f"{names[event['EventName']]}: {max(0, int(game.t - event['EventTime']))} с назад"
        for event in events[-3:]] or ["Событий объектов пока нет"]}
    cards["objectives"]["visual"] = {"events": [{"kind": e["EventName"], "elapsed": max(0,int(game.t-e["EventTime"]))}
                                                for e in events]}
    nearest = upcoming(game)
    cards["objectives"]["visual"]["nearest"] = nearest
    if game.role == "JUNGLE" and nearest:
        metrics["next"] = nearest
    alert = objective_alert(game, options.get("advance", 60), options.get("duration", 10))
    cards["objectives"]["visual"]["alert"] = alert
    if alert:
        cards["objectives"]["lines"].insert(0, f"{alert['name']} через {alert['seconds']} с")
    items = catalog.get("items", {})
    def value(player):
        # Incomplete item costs must not look like zero inventory value.
        for item in player["items"]:
            entry = items.get(str(item)) or {}
            cost = entry.get("g", (entry.get("gold") or {}).get("total"))
            if type(cost) not in (int, float) or not 0 <= cost < float("inf"):
                return None
        return player["igold"]
    if game.opp and value(game.me) is not None and value(game.opp) is not None:
        lane = lane_comparison(game, catalog.get("names", {}))
        if lane:
            cards["lane"] = {"title": "Предметы на линии", "lines": [f"Разница: {game.lane_diff():+.0f}"]}
            cards["lane"]["visual"] = {"version": version, "champion": game.opp["c"],
                "name": lane["opponent"]["name"], "difference": game.lane_diff(), "lane": lane}
    rows = [[p["c"], catalog.get("names", {}).get(p["c"], p["c"]), value(p), p["team"] == game.my_team]
            for p in game.players]
    rows.sort(key=lambda row: (row[2] is None, -(row[2] or 0)))
    missing = [row[0] for row in rows if row[2] is None]
    cards["standings"] = {
        "title": "Стоимость предметов",
        "lines": [f"{name} · {cost if cost is not None else '—'}" for _, name, cost, _ in rows],
        "visual": {"version": version, "rows": rows, "unknown": missing, "stale": False},
    }
    complete = len(game.allies) == len(game.enemies) == 5 and len({p["riot"] for p in game.players if p["riot"]}) == 10
    if not missing and game.enemies and (options.get("queue") not in (420, 440) or complete):
        cards["tab"] = {"title": "Предметы команд · Tab", "lines": [f"Перевес: {game.gold_diff():+.0f}"]}
        differences = []
        for role_key in ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"):
            ours = [p for p in game.allies if p["pos"] == role_key]
            theirs = [p for p in game.enemies if p["pos"] == role_key]
            differences.append(ours[0]["igold"]-theirs[0]["igold"] if len(ours)==len(theirs)==1 else None)
        cards["tab"]["visual"] = {"gold": [sum(p["igold"] for p in game.allies),sum(p["igold"] for p in game.enemies)],
                                   "differences": differences, "version": version, "myTeam": game.my_team,
                                   "players": [{"c": p["c"], "team": p["team"], "gold": p["igold"]} for p in game.players]}
        cards["tab"]["visual"]["lane"] = cards.get("lane", {}).get("visual", {}).get("lane")
    if limited:
        return {key: cards[key] for key in ("metrics", "standings", "objectives")}
    if options.get("purchaseEnabled", True) and value(me) is not None:
        purchase = purchase_card(game, catalog, build, quick_buy, options.get("purchaseSource", "quick_buy"),
                                 options.get("gamePatch"))
        if purchase:
            cards["purchase"] = purchase
    return cards


class LiveFeed(QObject):
    changed = Signal(dict)

    def __init__(self, companion, parent=None):
        super().__init__(parent)
        self.companion = companion
        self.executor = QueueExecutor(max_workers=1, priority=5)
        self.job = None
        self.requested_at = None
        self.closed = False
        self.contents = {}
        self.raw_snapshot = None
        self.observed = 0
        self.standings_at = None
        self.build = None
        self.build_session = None
        self.options = lambda: {}
        self.rank_executor = QueueExecutor(max_workers=1, priority=60)
        self.rank_job = None
        self.rank_cache = {}
        self.quick_buy = QuickBuyReader()
        self.purchase_enabled = lambda: False
        self.purchase_status = {"state": "inactive", "source": "screen"}
        self.session = None
        self.clock = None
        self.clock_at = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(1000)

    def comparison(self, game, tier):
        if tier not in TIER_RU or not game.role:
            return None
        catalog = self.companion.catalog
        champion = game.me["c"]
        patch = ".".join((catalog.get("patch") or "").split(".")[:2])
        cid = next((k for k, c in catalog.get("ids", {}).items() if c == champion), None)
        key = (patch, champion, cid, game.role, tier)
        result = dict(tier=tier, name=TIER_RU[tier], state="unavailable")
        if not cid or not patch:
            return result
        if self.rank_job and self.rank_job[1].done():
            previous, job = self.rank_job
            self.rank_job = None
            try:
                data = job.result()
            except (OSError, TypeError, ValueError, AttributeError, KeyError, RuntimeError):
                data = None
            self.rank_cache[previous] = (monotonic() + (3600 if data else 60), data)
        until, data = self.rank_cache.get(key, (0, None))
        if monotonic() < until:
            return dict(data, state="ready") if data else result
        if not self.rank_job:
            self.rank_job = key, self.rank_executor.submit(fetch_tier, *key)
        return dict(result, state="loading")

    def interrupted(self, now):
        """Пережить один пропущенный ответ в том же матче. Остальные карточки требуют свежих данных."""
        previous = self.contents.get("standings")
        self.contents = {}
        self.raw_snapshot = None
        if previous and self.standings_at is not None and 0 <= now - self.standings_at <= 2.5:
            self.contents["standings"] = dict(previous, visual=dict(previous["visual"], stale=True))

    def poll(self):
        if self.closed:
            return
        context = overlay_context(self.companion)
        now = monotonic()
        active = context.get("active") and context.get("gameId") and now - context.get("observedAt", 0) < 4
        session = (context.get("generation"), context.get("gameId"))
        limited = context.get("limited", False)
        options = dict(self.options(), limited=limited, queue=context.get("queue", getattr(self.companion, "queue_id", None)),
                       purchaseEnabled=not limited and self.purchase_enabled(),
                       gamePatch=getattr(self.companion, "game_patch", None))
        draft = options.get("purchaseSource") == "draft"
        bounds = foreground_game() if active and options["purchaseEnabled"] and not draft else None
        rect = tuple(bounds[key] for key in ("x","y","width","height")) if bounds else None
        self.purchase_status = self.quick_buy.poll(rect, session, self.companion.catalog)
        if self.job and (not active or self.job[0] != session
                         or self.requested_at is not None and now - self.requested_at > 3):
            self.job[1].cancel()
            self.job = None
            self.requested_at = None
        if session != self.session:
            self.session = session
            self.standings_at = None
            self.contents = {}
            self.raw_snapshot = None
            self.clock = None
        if not active or monotonic() - self.observed > 3:
            self.contents = {}
            self.raw_snapshot = None
        if self.job and self.job[1].done():
            requested, job = self.job
            self.job = None
            try:
                if active and requested == session:
                    raw = job.result()
                    if raw is None:
                        raise OSError("Нет ответа игры")
                    clock = (raw.get("gameData") or {}).get("gameTime") if isinstance(raw, dict) else None
                    if clock != self.clock:
                        self.clock, self.clock_at = clock, monotonic()
                    build = self.build if self.build_session == session else None
                    self.contents = (live_cards(raw, self.companion.catalog, context.get("role", ""), build,
                                                self.purchase_status, options=options, comparison=self.comparison)
                                     if monotonic() - self.clock_at < 3 else {})
                    self.observed = monotonic()
                    self.raw_snapshot = raw if self.contents else None
                    if "standings" in self.contents:
                        self.standings_at = now
                    if self.contents.get("tab"):
                        self.contents["tab"]["visual"]["session"] = session
            except (OSError, CancelledError):
                self.interrupted(now)
            except (ValueError, TypeError, KeyError, AttributeError, IndexError):
                self.contents = {}
                self.raw_snapshot = None
        if (self.contents.get("standings", {}).get("visual", {}).get("stale")
                and now - self.standings_at > 2.5):
            self.contents = {}
        if active and self.job is None and not self.closed:
            self.requested_at = now
            self.job = session, self.executor.submit(read_live)
        if draft:
            state = ("inactive" if not active or not options["purchaseEnabled"] else
                     "ready" if self.contents.get("purchase", {}).get("visual", {}).get("source") == "draft"
                     else "unavailable")
            self.purchase_status = {"state": state, "source": "draft"}
        self.changed.emit(self.contents)

    def close(self):
        self.closed = True
        self.timer.stop()
        self.quick_buy.close()
        self.rank_executor.shutdown(wait=False, cancel_futures=True)
        self.executor.shutdown(wait=False, cancel_futures=True)
