"""Единый отбор матчей клиента и сохранённого журнала."""

from datetime import datetime


def history_match(row, queue_field="queue"):
    # В LCU это queueId, в разобранной строке q, в журнале и кеше queue.
    # Очередь 0 используется в пользовательских играх. Неизвестную не угадываем.
    if not isinstance(row, dict):
        return False
    queue = row.get(queue_field)
    return (type(queue) is int and queue > 0
            and str(row.get("gameType", "")).strip().upper() not in ("CUSTOM_GAME", "CUSTOM")
            and not row.get("isCustomGame") and not row.get("isCustom") and not row.get("customGame"))


def match_result(row):
    """Ремейк остаётся в календаре, но у него нет зачётного исхода."""
    win = row.get("win")
    return win if not row.get("remake") and type(win) is bool else None


def activity_days(matches, year, month, end):
    days = {}
    for row in matches:
        stamp = row.get("playedAt")
        if type(stamp) is int and 0 < stamp <= end and stamp < 4_102_444_800_000:
            day = datetime.fromtimestamp(stamp / 1000).date()
            if day.year == year and day.month == month:
                days[day.day] = days.get(day.day, 0) + 1
    return days


def journal_profile(profile):
    """Старый кеш может хранить одновременно строки и уже подсчитанные дни."""
    rows = profile.get("matches", [])
    matches = [row for row in rows if history_match(row)]
    if len(matches) == len(rows):
        return profile
    month = profile.get("month") or {}
    if not month.get("year") or not month.get("month"):
        return dict(profile, matches=matches, month={})
    period = profile.get("range")
    end = period[-1] if isinstance(period, (list, tuple)) and period else None
    days = activity_days(matches, month["year"], month["month"],
                         end if type(end) is int and end > 0 else 4_102_444_800_000)
    return dict(profile, matches=matches, month=dict(month, days=days))
