# Связь с клиентом LoL (LCU) и с игрой (Live Client Data). Только чтение, кроме импорта рун, заклинаний и наборов предметов.
import base64, json, os, re, ssl, subprocess, urllib.error, urllib.parse
from copy import deepcopy
from http.client import HTTPSConnection
from pathlib import Path
import uuid
from match_history import history_match
import profile_ranks
import rune_catalog
from response_limits import IMAGE_BYTES, parse_json, read_limited
from riot_ca import RIOT_CA

# Корень Riot старого формата X.509 v1. Без системного набора CA и без изменений
# доверия в Windows. Имя в сертификате клиента не обязано содержать IP-адрес.
CTX = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
CTX.check_hostname = False
CTX.load_verify_locations(cadata=RIOT_CA)
LOCAL_IP = "127.0.0.1"
LIVE_URL = "https://127.0.0.1:2999/liveclientdata/allgamedata"
LCU_BYTES = 16_000_000
LIVE_BYTES = 2_000_000
ITEM_SETS_CHANGED = 'Наборы предметов изменились в клиенте. Импорт отменён, проверьте список.'
WRITES = {
    "PATCH": r"/lol-champ-select/v1/session/my-selection",
    "POST": r"/lol-perks/v1/pages",
    "PUT": r"/lol-perks/v1/(?:pages/[0-9]+|currentpage)|/lol-item-sets/v1/item-sets/[0-9]+/sets",
}


def _valid_credentials(port, token):
    return bool(isinstance(port, str) and re.fullmatch("[1-9][0-9]{0,4}", port)
                and 0 < int(port) <= 65535 and int(port) != 2999
                and isinstance(token, str) and re.fullmatch(r"[-a-zA-Z0-9_+=/.]{1,512}", token))


def _command_credentials(output):
    # Пара должна принадлежать одному процессу. Не склеиваем строки разных сеансов.
    pairs = set()
    for line in output.splitlines():
        ports = re.findall(r'(?:^|\s)"?--app-port=([^\s"]+)"?(?=\s|$)', line)
        tokens = re.findall(r'(?:^|\s)"?--remoting-auth-token=([^\s"]+)"?(?=\s|$)', line)
        if len(ports) == len(tokens) == 1 and _valid_credentials(ports[0], tokens[0]):
            pairs.add((ports[0], tokens[0]))
    if len(pairs) > 1:
        raise ValueError("Найдено несколько клиентов")
    return next(iter(pairs), None)


def _client_directory(output, credentials):
    """Путь только из строки того процесса, которым подтверждён сеанс LCU."""
    roots = set()
    for line in output.splitlines():
        if _command_credentials(line) != credentials:
            continue
        match = re.match(r'^\s*"?([^"]+?[/\\]LeagueClientUx\.exe)"?(?=\s|$)', line, re.I)
        if not match:
            return None
        root = Path(match[1]).parent
        if not root.is_absolute() or '..' in root.parts or root.drive.startswith('\\\\'):
            return None
        roots.add(root)
    return next(iter(roots)) if len(roots) == 1 else None


def _lock_credentials(path):
    with path.open("rb") as stream:
        fields = read_limited(stream, 2048).decode("ascii").rstrip("\r\n").split(":")
    if (len(fields) == 5 and fields[0] == "LeagueClient" and re.fullmatch("[1-9][0-9]{0,9}", fields[1])
            and fields[4] == "https" and _valid_credentials(fields[2], fields[3])):
        return fields[2], fields[3]
    return None


def _req(url, method='GET', body=None, auth=None, timeout=2, *, current=None):
    match = re.fullmatch(r"https://127\.0\.0\.1:([1-9][0-9]{0,4})(/[\x21-\x7e]+)", url)
    if not match:
        raise ValueError("Недопустимый адрес клиента")
    port, path = match.groups()
    live = url == LIVE_URL
    if live:
        if auth is not None or method != "GET" or body is not None:
            raise ValueError("Live доступен только для чтения без авторизации")
    elif (not _valid_credentials(port, auth) or not path.startswith(("/lol-", "/riotclient/", "/player-account/"))
          or "\\" in path or "#" in path or ".." in path.split("?", 1)[0]
          or (method == "GET" and body is not None)
          or (method != "GET" and (body is None or not re.fullmatch(WRITES.get(method, ""), path)))):
        raise ValueError("Недопустимый запрос к клиенту")

    data = json.dumps(body, allow_nan=False).encode() if body is not None else None
    # HTTPSConnection не использует системный прокси и не следует перенаправлениям.
    connection = HTTPSConnection(LOCAL_IP, int(port), timeout=timeout, context=CTX)
    try:
        connection.connect()
        connection.auto_open = False
        if connection.sock.getpeername() != (LOCAL_IP, int(port)) or (current and not current()):
            raise ConnectionError("Адрес клиента не подтверждён")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if not live:
            headers["Authorization"] = "Basic " + base64.b64encode(f"riot:{auth}".encode()).decode()
        connection.request(method, path, data, headers)
        with connection.getresponse() as response:
            if current and not current():
                raise ConnectionError("Подключение к клиенту изменилось")
            if not 200 <= response.status < 300:
                raise urllib.error.HTTPError(None, response.status, "Запрос клиента отклонён", {}, None)
            if not live and response.headers.get_content_type().startswith("image/"):
                return read_limited(response, IMAGE_BYTES)
            raw = read_limited(response, LIVE_BYTES if live else LCU_BYTES)
            return parse_json(raw) if raw else None
    finally:
        connection.close()


def live_data():
    """Снимок текущей игры или None, если данные недоступны."""
    try:
        snapshot = _req(LIVE_URL, timeout=1)
        return snapshot if isinstance(snapshot, dict) else None
    except Exception:
        return None


NOWIN = 0x08000000  # CREATE_NO_WINDOW: не мигать консолью


class LCU:
    def __init__(self):
        self.port = self.token = self.install_dir = None
        self.last_error = ''

    def find(self):
        """Порт и пароль клиента: из командной строки LeagueClientUx, иначе из lockfile."""
        self.port = self.token = self.install_dir = None
        if os.name == 'nt':
            try:
                shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
                out = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command",
                                      "Get-CimInstance Win32_Process -Filter \"name='LeagueClientUx.exe'\" | Select-Object -ExpandProperty CommandLine"],
                                     capture_output=True, text=True, errors="replace", timeout=8, check=True,
                                     creationflags=NOWIN).stdout
                if credentials := _command_credentials(out):
                    self.port, self.token = credentials
                    self.install_dir = _client_directory(out, credentials)
                    return True
            except ValueError:
                return False
            except (OSError, subprocess.SubprocessError, KeyError):
                pass
        pairs = {}
        for d in (r'C:\Riot Games\League of Legends', r'D:\Riot Games\League of Legends', os.path.expanduser('~/Riot Games/League of Legends')):
            try:
                if credentials := _lock_credentials(Path(d) / "lockfile"):
                    pairs.setdefault(credentials, set()).add(Path(d))
            except (OSError, ValueError):
                pass
        if len(pairs) == 1:
            (self.port, self.token), directories = pairs.popitem()
            if len(directories) == 1:
                self.install_dir = directories.pop()
            return True
        return False

    def call(self, path, method='GET', body=None):
        if not self.port and (method != 'GET' or not self.find()):
            self.last_error = 'клиент недоступен'
            if method != 'GET':
                raise ConnectionError(self.last_error)
            return None
        port, token = self.port, self.token

        def current():
            return (self.port, self.token) == (port, token)

        try:
            if not _valid_credentials(port, token) or not path.startswith("/"):
                raise ValueError("Не подтверждено подключение к клиенту")
            return _req(f'https://127.0.0.1:{port}{path}', method, body, token,
                        timeout=2 if method == 'GET' else 10, current=current)
        except urllib.error.HTTPError as e:
            self.last_error = f'Клиент отклонил запрос (HTTP {e.code})'
            if e.code == 401 and current():
                # После перезапуска клиента порт иногда сохраняется, а авторизация меняется.
                # Повторно ищем клиент только при следующем обращении. Запись не повторяем.
                self.port = self.token = self.install_dir = None
            if e.code == 404 and method == 'GET': return None
            raise
        except Exception as e:
            if current():
                self.port = self.token = self.install_dir = None   # клиент перезапустили: найдём заново
            self.last_error = f'Не подтверждено подключение к клиенту ({type(e).__name__})'
            if method != 'GET':
                raise
            return None

    def me(self):
        s = self.call('/lol-summoner/v1/current-summoner')
        if not s: return None
        name = s.get('gameName') or s.get('displayName') or ''
        return {'riot': f"{name}#{s.get('tagLine', '')}", 'id': s.get('summonerId'), 'puuid': s.get('puuid'),
                'icon': s.get('profileIconId'), 'level': s.get('summonerLevel')}

    def image(self, path):
        """Картинка из ресурсов клиента (иконка профиля, новый чемпион): байты или None."""
        try:
            b = self.call(path)
            return b if isinstance(b, (bytes, bytearray)) else None
        except Exception:
            return None

    def puuid(self, riot):
        name, _, tag = (riot or '').partition('#')
        q = urllib.parse.urlencode({'gameName': name, 'tagLine': tag})
        for path in (f'/lol-summoner/v1/alias/lookup?{q}', f'/player-account/aliases/v1/lookup?{q}'):
            try:
                r = self.call(path)
            except Exception:
                continue
            if isinstance(r, list): r = r[0] if r else None
            if r and r.get('puuid'): return r['puuid']
        return None

    def region(self):
        """Платформа клиента; локаль интерфейса не определяет регион аккаунта."""
        try:
            result = self.call('/riotclient/region-locale')
            return (result or {}).get('region') if isinstance(result, dict) else None
        except Exception: return None

    def ranked_overview(self):
        """Текущие соло/флекс/TFT одним чтением; отсутствие очереди не означает нулевой ранг."""
        try: raw = self.call('/lol-ranked/v1/current-ranked-stats')
        except Exception: raw = None
        return profile_ranks.parse(raw)

    def rank(self, puuid=None):
        """Одиночный рейтинг: {'tier': 'EMERALD', 'div': 'IV', 'lp': 17, 'w': 221, 'l': 211} или None."""
        try:
            r = self.call(f'/lol-ranked/v1/ranked-stats/{puuid}' if puuid else '/lol-ranked/v1/current-ranked-stats')
        except Exception:
            return None
        q = ((r or {}).get('queueMap') or {}).get('RANKED_SOLO_5x5') or {}
        if not q.get('tier') or q['tier'] in ('NONE', ''): return None
        return {'tier': q['tier'], 'div': q.get('division', ''), 'lp': q.get('leaguePoints', 0), 'w': q.get('wins', 0), 'l': q.get('losses', 0)}

    def history(self, puuid, n=20):
        """Последние игры игрока из клиента (как во вкладке «История» профиля):
        [{'win', 'champ' (id), 'k', 'd', 'a', 'q', 'lane'}], новые первыми."""
        page = self.history_page(puuid, n=n)
        return page[0] if page is not None else None

    def champion_mastery(self, puuid):
        return self.call(f'/lol-champion-mastery/v1/{puuid}/champion-mastery')

    def history_page(self, puuid, *, n=20, offset=0):
        """Return parsed games and whether the raw page reached the requested size."""
        try:
            r = self.call(f'/lol-match-history/v1/products/lol/{puuid}/matches?begIndex={offset}&endIndex={offset + n - 1}')
        except Exception:
            return None
        page = r.get('games') if isinstance(r, dict) else None
        games = page.get('games') if isinstance(page, dict) else None
        if not isinstance(games, list):
            return None
        out = []
        for g in games:
            if not history_match(g, 'queueId'):
                continue
            pid = next((x.get('participantId') for x in g.get('participantIdentities') or []
                        if (x.get('player') or {}).get('puuid') == puuid), None)
            p = next((x for x in g.get('participants') or [] if x.get('participantId') == pid), None)
            if not p or (g.get('gameDuration') or 0) < 300: continue
            st = p.get('stats') if isinstance(p.get('stats'), dict) else {}
            def count(field):
                value = st.get(field)
                return value if type(value) is int and value >= 0 else None

            minions, monsters = count('totalMinionsKilled'), count('neutralMinionsKilled')
            allies = [ally['championId'] for ally in g.get('participants') or []
                      if ally.get('participantId') != pid and p.get('teamId') in (100, 200)
                      and ally.get('teamId') == p['teamId'] and ally.get('championId')
                      and g.get('queueId') not in (1700, 1710, 1740, 1750)]
            out.append({'win': st.get('win') if type(st.get('win')) is bool else None,
                        'allies': allies, 'champ': p.get('championId'), 'k': count('kills'), 'd': count('deaths'),
                        'a': count('assists'), 'q': g.get('queueId'), 't': g.get('gameCreation', 0),
                        'lane': ((p.get('timeline') or {}).get('lane') or ''), 'role': ((p.get('timeline') or {}).get('role') or ''),
                        'remake': bool(st.get('gameEndedInEarlySurrender')), 'visionScore': count('visionScore'),
                        'gid': g.get('gameId'), 'dur': g.get('gameDuration') or 0,
                        'cs': minions + monsters if None not in (minions, monsters) else None,
                        'dmg': count('totalDamageDealtToChampions'), 'vis': count('visionScore'), 'gold': count('goldEarned'),
                        'items': [st.get(f'item{i}', 0) for i in range(7)], 'spells': [p.get('spell1Id'), p.get('spell2Id')],
                        'lvl': st.get('champLevel', 0), 'perk': st.get('perk0')})
        out.sort(key=lambda x: -x['t'])
        return out, len(games) >= n

    def game(self, gid):
        """Подробности одной игры: все десять участников."""
        try:
            game = self.call(f'/lol-match-history/v1/games/{gid}')
            return game if history_match(game, 'queueId') else None
        except Exception:
            return None

    def loading(self):
        """Составы на экране загрузки (в драфте противники скрыты, здесь уже видны все десять):
        [{'pu', 'champ' (id), 'pos' ('top'…), 'team' (100/200), 'name'}] или None."""
        try: s = self.call('/lol-gameflow/v1/session')
        except Exception: return None
        gd = (s or {}).get('gameData') or {}
        out = []
        for team, key in ((100, 'teamOne'), (200, 'teamTwo')):
            for p in gd.get(key) or []:
                out.append({'pu': p.get('puuid') or None, 'champ': p.get('championId') or 0, 'team': team,
                            'pos': (p.get('selectedPosition') or '').lower(), 'name': (p['gameName']+'#'+p['tagLine']) if p.get('gameName') and p.get('tagLine') else (p.get('gameName') or p.get('summonerName') or '')})
        return out or None

    def queue_and_map(self):
        try:
            session = self.call('/lol-gameflow/v1/session') or {}
            game = session.get('gameData') or {}
            queue = game.get('queue') or {}
            map_id = queue.get('mapId') or (session.get('map') or {}).get('id') or game.get('mapId')
            return queue.get('id'), map_id if type(map_id) is int and map_id > 0 else None
        except Exception:
            return None, None

    def queue(self):
        return self.queue_and_map()[0]

    def live_match_id(self):
        return self.live_match_context()[0]

    def live_match_context(self):
        try:
            session = self.call('/lol-gameflow/v1/session') or {}
        except Exception:
            return None, None
        if session.get('phase') in ('GameStart', 'InProgress', 'Reconnect', 'WaitingForStats', 'PreEndOfGame', 'EndOfGame'):
            game = session.get('gameData') or {}
            gid = game.get('gameId')
            queue = (game.get('queue') or {}).get('id')
            return (gid if type(gid) is int and gid > 0 else None,
                    queue if type(queue) is int else None)
        return None, None

    def timeline(self, gid):
        """Таймлайн игры из клиента: кадры по минутам с событиями и координатами (для карты смертей)."""
        try: return self.call(f'/lol-match-history/v1/game-timelines/{gid}')
        except Exception: return None

    def phase(self):
        """Фаза клиента. None означает отсутствие ответа, строка 'None' — ответ клиента."""
        try:
            return self.call('/lol-gameflow/v1/gameflow-phase')
        except urllib.error.HTTPError:
            return None

    def champ_select(self):
        return self.call('/lol-champ-select/v1/session')

    def recommended_pages(self, champion_id, role, map_id=11):
        """Читает рекомендованные страницы для указанного чемпиона, позиции и карты."""
        if type(champion_id) is not int or champion_id <= 0 or type(map_id) is not int:
            return []
        if map_id == 11 and role in ('TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'UTILITY'):
            position = role
        elif map_id == 12 and role == 'ARAM':
            position = 'NONE'
        else:
            return []
        pages = self.call(f'/lol-perks/v1/recommended-pages/champion/{champion_id}/position/{position}/map/{map_id}')
        return pages if isinstance(pages, list) else []

    def game_version(self):
        """Возвращает патч установленной игры, если клиент сообщил версию."""
        value = self.call('/lol-patch/v1/game-version')
        if not isinstance(value, str) or len(value) > 256:
            return None
        # В новых клиентах к номеру сборки добавлено имя ветки выпуска.
        # Номер патча в ветке должен совпасть с числовой частью ответа.
        version = re.fullmatch(
            r'([0-9]{1,4})\.([0-9]{1,3})(?:\.[0-9]+)*'
            r'(?:\+branch\.releases-\1-\2(?:\.[a-zA-Z0-9_-]+)*)?', value)
        return '.'.join(version.groups()) if version else None

    def set_spells(self, a, b, *, expected_pick=None, draft_session=None):
        """Заклинания призывателя в драфте. Скачок остаётся на той клавише, где он у тебя сейчас."""
        def local_selection():
            session = draft_session() if draft_session is not None else self.champ_select()
            if not isinstance(session, dict) or not isinstance(session.get('myTeam'), list):
                return None
            cell = session.get('localPlayerCellId')
            me = next((p for p in session['myTeam'] if isinstance(p, dict) and p.get('cellId') == cell), None)
            if not me or type(cell) is not int:
                return None
            if expected_pick is not None:
                game_id, champion_id = expected_pick
                groups = session.get('actions')
                if (type(game_id) is not int or game_id <= 0 or session.get('gameId') != game_id
                        or me.get('championId') != champion_id or not isinstance(groups, list)
                        or not any(action.get('actorCellId') == cell and action.get('type') == 'pick'
                                   and action.get('completed') is True for group in groups if isinstance(group, list)
                                   for action in group if isinstance(action, dict))):
                    return None
            return me

        me = local_selection()
        if not me:
            return False
        if 4 in (a, b) and me.get('spell2Id') == 4 and a == 4: a, b = b, a
        if 4 in (a, b) and me.get('spell1Id') == 4 and b == 4: a, b = b, a
        self.call('/lol-champ-select/v1/session/my-selection', 'PATCH', {'spell1Id': a, 'spell2Id': b})
        if expected_pick is None and draft_session is None:
            return True
        readback = local_selection() or {}
        return (readback.get('spell1Id'), readback.get('spell2Id')) == (a, b)

    def set_runes(self, name, prim, sec, perks, shards=None, *, draft_session=None, repair_target=None):
        """Изменяем только страницу помощника и проверяем активный набор после записи."""
        self.last_error = ''
        perks = list(perks or [])
        shards = list([5008, 5008, 5011] if shards is None else shards)
        if not rune_catalog.valid_page(prim, sec, perks, shards):
            self.last_error = 'проверь ветки, шесть рун и три осколка сборки'
            return False

        path = '/lol-perks/v1/pages'
        current = '/lol-perks/v1/currentpage'
        selected = perks + shards
        body = {'name': f'LoL Helper: {name}'[:25], 'primaryStyleId': prim,
                'subStyleId': sec, 'selectedPerkIds': selected, 'current': draft_session is None}

        def can_write():
            if draft_session is None or draft_session():
                return True
            self.last_error = 'драфт изменился во время импорта'
            return False

        def matches(page):
            ids = page.get('selectedPerkIds')
            return (page.get('primaryStyleId') == prim and page.get('subStyleId') == sec
                    and isinstance(ids, list) and len(ids) == 9 and ids[:4] == selected[:4]
                    and set(ids[4:6]) == set(selected[4:6]) and ids[6:] == selected[6:])

        try:
            pages = self.call(path)
            if not isinstance(pages, list):
                self.last_error = 'клиент недоступен'
                return False
            mine = next((p for p in pages if p.get('isEditable', p.get('isDeletable'))
                         and p.get('id') and p.get('name', '').startswith('LoL Helper: ')), None)
            if repair_target is not None and (not draft_session or mine != repair_target):
                self.last_error = 'неполная страница изменилась после проверки'
                return False
            if mine and mine.get('isValid') is False and repair_target is None:
                self.last_error = 'не удалось подтвердить неполную страницу'
                return False
            if mine:
                pid = mine['id']
                if mine.get('name') != body['name'] or not matches(mine):
                    if not can_write():
                        return False
                    self.call(f'{path}/{pid}', 'PUT', dict(body, id=pid))
            else:
                if not can_write():
                    return False
                saved = self.call(path, 'POST', body) or {}
                pid = saved.get('id')
                if not pid:
                    # Некоторые клиенты принимают POST без тела ответа.
                    pages = self.call(path) or []
                    found = [p for p in pages if p.get('name') == body['name'] and matches(p)]
                    pid = found[0].get('id') if len(found) == 1 else None
                if not pid:
                    self.last_error = 'клиент не подтвердил сохранение страницы'
                    return False
        except Exception as error:
            self.last_error = self.last_error or str(error)
            return False
        try:
            if not can_write():
                return False
            self.call(current, 'PUT', pid)
        except Exception:
            pass  # Клиент мог применить запись до обрыва связи. Проверяем фактический выбор.
        try:
            active = self.call(current)
        except Exception:
            active = None
        if not active:
            self.last_error = 'страница сохранена, активная страница не подтверждена'
        elif active.get('id') != pid:
            self.last_error = 'страница сохранена, но не выбрана'
        elif not matches(active):
            self.last_error = 'активная страница отличается от выбранной сборки'
        else:
            self.last_error = ''
            return True
        return False

    @staticmethod
    def _unique_item_sets(pages):
        """LCU иногда повторяет один и тот же UID и содержимое с другим номером позиции."""
        seen_by_uid = {}
        for page in pages:
            uid = page.get('uid')
            if isinstance(uid, str) and uid:
                seen = seen_by_uid.setdefault(uid, [])
                content = {key: value for key, value in page.items() if key != 'sortrank'}
                if content in seen:
                    continue
                seen.append(content)
            yield page

    def set_items(self, summoner_id, champ_id, title, blocks, map_id=11, *, draft_session=None, on_saved=None):
        """Наборы предметов в магазине для чемпиона. blocks: [(название, [id предметов])]; несколько наборов — title=[(название, blocks)]."""
        if not summoner_id:
            s = self.call('/lol-summoner/v1/current-summoner') or {}
            summoner_id = s.get('summonerId') or s.get('accountId')
        if not summoner_id: self.last_error = 'клиент не отдал id призывателя'; return False
        path = f'/lol-item-sets/v1/item-sets/{summoner_id}/sets'
        self.last_error = ''
        try:
            collection = deepcopy(self.call(path))
        except Exception as error:
            self.last_error = self.last_error or str(error)
            return False
        pages = collection.get('itemSets') if isinstance(collection, dict) else None
        if not isinstance(pages, list) or not all(isinstance(p, dict) for p in pages):
            self.last_error = 'клиент не отдал список наборов предметов'
            return False

        incoming = [(title, blocks)] if isinstance(title, str) else list(title)
        champ_id = int(champ_id)
        # Копию и старую автосборку нельзя различить по названию и блокам.
        # Обновляем только наши постоянные слоты для этого аккаунта.
        slot_ids = [str(uuid.uuid5(uuid.NAMESPACE_URL, f'LoLHelper/item-sets/{summoner_id}/{i}'))
                    for i in range(max(2, len(incoming)))]
        owned = {page['uid']: page for page in pages if page.get('uid') in slot_ids}
        imported = []
        for slot, (name, groups) in enumerate(incoming):
            item_blocks = [{'type': label, 'items': [{'id': str(i), 'count': 1} for i in items]}
                           for label, items in groups if items]
            if not item_blocks:
                self.last_error = 'в наборе нет предметов'
                return False
            previous = owned.get(slot_ids[slot], {})
            # LCU добавляет условия показа блоков. Если содержимое прежнее,
            # сохраняем эти поля и не перезаписываем коллекцию при каждом импорте.
            old_blocks = previous.get('blocks')
            if (previous.get('associatedChampions') == [champ_id] and isinstance(old_blocks, list)
                    and len(old_blocks) == len(item_blocks)
                    and all(isinstance(old, dict) and old.get('type') == new['type'] and old.get('items') == new['items']
                            for old, new in zip(old_blocks, item_blocks))):
                item_blocks = old_blocks
            # UID принадлежит позиции помощника, чтобы следующий импорт обновлял ту же страницу.
            imported.append({**previous, 'uid': slot_ids[slot],
                             'title': f'LoL Helper: {name}'[:75], 'associatedChampions': [champ_id],
                             'associatedMaps': [map_id] if map_id else [], 'type': 'custom', 'map': 'any', 'mode': 'any',
                             'startedFrom': 'blank', 'blocks': item_blocks})
        if not imported:
            self.last_error = 'нет наборов для импорта'
            return False

        # Существующие слоты сохраняют позицию и поля клиента. Новые добавляем
        # в конец без указания приоритета. Приоритет магазина задаётся отдельно.
        replacements = {page['uid']: page for page in imported}
        unique = list(self._unique_item_sets(pages))
        personal_pages = [page for page in unique if page.get('uid') not in slot_ids]
        updated = []
        for page in unique:
            uid = page.get('uid')
            if uid in slot_ids:
                if uid in replacements:
                    updated.append(replacements.pop(uid))
                continue
            updated.append(page)
        updated.extend(replacements.values())
        if [page for page in updated if page.get('uid') not in slot_ids] != personal_pages:
            self.last_error = 'не удалось сохранить состав личных наборов'
            return False
        try:
            if draft_session is not None and not draft_session():
                self.last_error = 'драфт изменился во время импорта'
                return False
            if pages == updated:
                if on_saved:
                    on_saved(summoner_id, imported[0])
                return True
            # PUT заменяет всю коллекцию. Проверяем и ревизию, и сами страницы
            # после запросов подтверждения драфта, непосредственно перед записью.
            if self.call(path) != collection:
                self.last_error = ITEM_SETS_CHANGED
                return False
            self.call(path, 'PUT', dict(collection, itemSets=updated))
            saved = self.call(path)
        except Exception as error:
            self.last_error = self.last_error or str(error)
            return False

        saved_pages = saved.get('itemSets') if isinstance(saved, dict) else None
        if (not isinstance(saved_pages, list) or len(saved_pages) != len(updated)
                or not all(isinstance(page, dict) for page in saved_pages)):
            self.last_error = 'клиент не подтвердил сохранение наборов предметов'
            return False
        # Ответ может быть упорядочен заново. Проверяем каждый слот по UID.
        remaining = saved_pages.copy()
        for expected in imported:
            matches = [page for page in remaining if page.get('uid') == expected['uid']]
            fields = ('title', 'associatedChampions', 'associatedMaps')
            if len(matches) != 1 or any(matches[0].get(k) != expected[k] for k in fields):
                self.last_error = 'клиент не подтвердил выбранный набор предметов'
                return False
            actual = matches[0]
            remaining.remove(actual)
            # Клиент может дополнить блоки полями для заклинаний. Сверяем содержимое магазина.
            if not isinstance(actual.get('blocks'), list) or not all(isinstance(b, dict) for b in actual['blocks']):
                self.last_error = 'клиент вернул повреждённые блоки предметов'
                return False
            actual_blocks = [(b.get('type'), b.get('items')) for b in actual['blocks']]
            if actual_blocks != [(b['type'], b['items']) for b in expected['blocks']]:
                self.last_error = 'предметы на сохранённой странице отличаются от выбранной сборки'
                return False
        for original in personal_pages:
            match = next((page for page in remaining if all(
                page.get(k) == v for k, v in original.items() if k not in ('sortrank', 'priority'))), None)
            if match is None:
                self.last_error = 'клиент не подтвердил сохранение личных наборов'
                return False
            remaining.remove(match)
        if on_saved:
            on_saved(summoner_id, imported[0])
        return True
