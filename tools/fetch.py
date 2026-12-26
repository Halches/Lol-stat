"""Download matches and keep eligible IDs pending until analysis includes them."""
import json
import os
import sys
import tempfile
import time
import urllib.error
from pathlib import Path

from players import puuids
from site_http import match_id, retry_after, riot_json

MATCH_API = 'https://europe.api.riotgames.com/lol/match/v5/matches/'
QUEUES = {400, 420, 430, 440, 480, 490}
SEEN = Path('seen.json')
PENDING = Path('pending_matches.json')
ARCHIVE = Path('games.json')
DATA = Path('data')


def has_result(info):
    teams, players = info.get('teams'), info.get('participants')
    if not isinstance(teams, list) or len(teams) != 2 or not isinstance(players, list) or not players:
        return False
    return (all(isinstance(row, dict) and type(row.get('win')) is bool for row in teams + players)
            and teams[0]['win'] != teams[1]['win'])


def valid_timeline(info, participants=None):
    """Загрузчик и анализатор одинаково проверяют новые ответы и старый кеш."""
    frames = info.get('frames') if isinstance(info, dict) else None
    if not isinstance(frames, list) or len(frames) < 2:
        return False
    ids = None
    if participants is not None:
        if not all(isinstance(p, dict) and type(p.get('participantId')) is int for p in participants):
            return False
        ids = {str(p['participantId']) for p in participants}
        if len(ids) != len(participants):
            return False

    def position_ok(row):
        if 'position' not in row:
            return True
        pos = row['position']
        return isinstance(pos, dict) and all(type(pos.get(k)) is int for k in ('x', 'y'))

    stats = ('totalGold', 'xp', 'minionsKilled', 'jungleMinionsKilled', 'level')
    for frame in frames:
        if not isinstance(frame, dict):
            return False
        rows, events = frame.get('participantFrames'), frame.get('events')
        if not isinstance(rows, dict) or not rows or not isinstance(events, list):
            return False
        if ids is None:
            ids = set(rows)
        if rows.keys() != ids:
            return False
        for pid, row in rows.items():
            if (not isinstance(pid, str) or not pid.isdecimal() or not isinstance(row, dict)
                    or not position_ok(row) or any(type(row.get(k)) is not int for k in stats)):
                return False
        for event in events:
            if not isinstance(event, dict) or not isinstance(event.get('type'), str):
                return False
            kind = event['type']
            if kind in ('CHAMPION_KILL', 'ITEM_PURCHASED', 'ELITE_MONSTER_KILL', 'BUILDING_KILL'):
                if type(event.get('timestamp')) is not int:
                    return False
            if kind == 'CHAMPION_KILL':
                assists = event.get('assistingParticipantIds') or []
                if (type(event.get('victimId')) is not int or str(event['victimId']) not in ids
                        or type(event.get('killerId', 0)) is not int or not position_ok(event)
                        or not isinstance(assists, list) or any(type(a) is not int for a in assists)):
                    return False
            if kind == 'ITEM_PURCHASED' and type(event.get('itemId')) is not int:
                return False
            if kind == 'SKILL_LEVEL_UP' and event.get('levelUpType') == 'NORMAL' and type(event.get('skillSlot')) is not int:
                return False
    return True


def has_saved_timeline(game):
    """У старых игр подробные траектории удалены намеренно, графики команды остаются."""
    gold, xp = game.get('gd'), game.get('xd')
    if not isinstance(gold, list) or len(gold) < 2 or not isinstance(xp, list) or len(xp) != len(gold):
        return False
    if not all(type(v) is int for series in (gold, xp) for v in series):
        return False
    if not game.get('full'):
        return True
    parts, positions = game.get('parts'), game.get('ppos')
    return (isinstance(parts, list) and isinstance(positions, list) and len(parts) == len(positions)
            and isinstance(game.get('kall'), list)
            and all(isinstance(row, list) and len(row) == len(gold) for row in positions)
            and all(isinstance(p.get(k), list) and len(p[k]) == len(gold)
                    for p in parts for k in ('sg', 'sx', 'sc')))


def save(path, value):
    temp = tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False)
    try:
        with temp:
            json.dump(value, temp)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def get(url, key):
    for attempt in range(6):
        try:
            payload = riot_json(url, key)
            time.sleep(1.25)
            return payload
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            if error.code != 429 or attempt == 5:
                raise
            time.sleep(retry_after(error))


def listed_ids(accounts, key, start_time, incremental, known):
    ids = set()
    count = 20 if incremental else 100
    for puuid in accounts.values():
        player_ids = set()
        for queue_type in ('ranked', 'normal'):
            start = 0
            while True:
                url = (f'{MATCH_API}by-puuid/{puuid}/ids?type={queue_type}'
                       f'&startTime={start_time}&start={start}&count={count}')
                page = get(url, key)
                if not isinstance(page, list) or len(page) > count:
                    raise ValueError('Некорректный список матчей')
                player_ids.update(match_id(mid) for mid in page)
                if len(page) < count or (incremental and known.intersection(page)):
                    break
                start += count
        print('Найдено матчей:', len(player_ids), file=sys.stderr)
        ids.update(player_ids)
    return ids


def match_payload(mid, key, timeline=False, participants=None):
    match_id(mid)
    path = DATA / (mid + ('_tl.json' if timeline else '.json'))
    def valid(value):
        if (not isinstance(value, dict) or not isinstance(value.get('metadata'), dict)
                or value['metadata'].get('matchId') != mid):
            return False
        info = value.get('info')
        if not isinstance(info, dict):
            return False
        if timeline:
            return valid_timeline(info, participants)
        if type(info.get('queueId')) is not int or type(info.get('gameDuration')) is not int:
            return False
        # Не сохраняем промежуточный ответ в кеше. Следующий запуск повторит запрос.
        return info['queueId'] not in QUEUES or info['gameDuration'] < 600 or has_result(info)

    if path.exists():
        try:
            cached = json.loads(path.read_text(encoding='utf-8'))
            if valid(cached):
                return cached
        except ValueError:
            pass
    try:
        payload = get(MATCH_API + mid + ('/timeline' if timeline else ''), key)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not valid(payload):
        return None
    save(path, payload)
    return payload


def run(acknowledge=False):
    games = json.loads(ARCHIVE.read_text(encoding='utf-8')) if ARCHIVE.exists() else []
    archived = {g['id'] for g in games if has_saved_timeline(g)}
    seen = set(json.loads(SEEN.read_text())) if SEEN.exists() else set()
    # Older versions also marked missing timelines as seen. Recheck legacy IDs
    # absent from the archive once, including any intentionally excluded queues.
    pending = set(json.loads(PENDING.read_text())) if PENDING.exists() else seen - archived
    # Оставляем старую запись в архиве до получения полноценной замены.
    pending.update(g['id'] for g in games if g['id'] not in archived)
    seen.update(archived)
    pending.difference_update(archived)
    seen.difference_update(pending)
    if acknowledge:
        save(SEEN, sorted(seen))
        save(PENDING, sorted(pending))
        return

    key = os.environ.get('RIOT_API_KEY', '').strip().strip('"')
    incremental = os.environ.get('INCREMENTAL') == '1'
    accounts = puuids(key)
    ids = listed_ids(accounts, key, int(os.environ.get('SEASON_START', '1767830400')),
                     incremental, seen | pending)
    pending.update(ids - seen if incremental else ids)
    save(PENDING, sorted(pending))
    DATA.mkdir(exist_ok=True)
    # Временная карта только для анализатора. Не входит в передаваемые файлы.
    save(DATA / 'profiles.json', {pid: who for who, pid in accounts.items()})
    ready = 0
    for mid in sorted(pending):
        match = match_payload(mid, key)
        if match is None:
            continue
        info = match['info']
        if info['queueId'] not in QUEUES or info['gameDuration'] < 600:
            pending.remove(mid)
            seen.add(mid)
        elif match_payload(mid, key, timeline=True, participants=info['participants']) is not None:
            ready += 1

    save(SEEN, sorted(seen))
    save(PENDING, sorted(pending))
    print(f'Готово к анализу: {ready}. Ожидают данных: {len(pending) - ready}', file=sys.stderr)
    if output := os.environ.get('GITHUB_OUTPUT'):
        with open(output, 'a') as stream:
            print(f'new={ready}', file=stream)


if __name__ == '__main__':
    run(acknowledge=sys.argv[1:] == ['--acknowledge'])
