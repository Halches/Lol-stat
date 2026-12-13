# Связь с клиентом LoL (LCU) и с игрой (Live Client Data). Только чтение, кроме импорта рун, заклинаний и наборов предметов.
import base64, json, os, re, ssl, subprocess, urllib.parse, urllib.request
import uuid
from match_history import history_match
import profile_ranks
import rune_catalog

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE   # у клиента и игры самоподписанный сертификат riotgames на 127.0.0.1
LOCAL_CLIENT = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=CTX))


def _req(url, method='GET', body=None, auth=None, timeout=2):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    r.add_header('Accept', 'application/json')
    if data is not None: r.add_header('Content-Type', 'application/json')
    if auth: r.add_header('Authorization', 'Basic ' + base64.b64encode(f'riot:{auth}'.encode()).decode())
    with LOCAL_CLIENT.open(r, timeout=timeout) as f:
        raw = f.read()
        if f.headers.get_content_type().startswith('image/'): return raw
        return json.loads(raw) if raw else None


def live_data():
    """Снимок текущей игры или None, если данные недоступны."""
    try:
        return _req('https://127.0.0.1:2999/liveclientdata/allgamedata', timeout=1)
    except Exception:
        return None


NOWIN = 0x08000000  # CREATE_NO_WINDOW: не мигать консолью


class LCU:
    def __init__(self):
        self.port = self.token = None
        self.last_error = ''

    def find(self):
        """Порт и пароль клиента: из командной строки LeagueClientUx, иначе из lockfile."""
        if os.name == 'nt':
            try:
                out = subprocess.run(['powershell', '-NoProfile', '-Command',
                                      "Get-CimInstance Win32_Process -Filter \"name='LeagueClientUx.exe'\" | Select -Expand CommandLine"],
                                     capture_output=True, text=True, timeout=8, creationflags=NOWIN).stdout
                p, t = re.search(r'--app-port=(\d+)', out), re.search(r'--remoting-auth-token=([\w-]+)', out)
                if p and t:
                    self.port, self.token = p.group(1), t.group(1); return True
            except Exception:
                pass
        for d in (r'C:\Riot Games\League of Legends', r'D:\Riot Games\League of Legends', os.path.expanduser('~/Riot Games/League of Legends')):
            try:
                parts = open(os.path.join(d, 'lockfile')).read().split(':')
                self.port, self.token = parts[2], parts[3]; return True
            except Exception:
                pass
        self.port = self.token = None
        return False

    def call(self, path, method='GET', body=None):
        if not self.port and not self.find():
            self.last_error = 'клиент недоступен'
            if method != 'GET':
                raise ConnectionError(self.last_error)
            return None
        try:
            return _req(f'https://127.0.0.1:{self.port}{path}', method, body, self.token, timeout=2 if method == 'GET' else 10)
        except urllib.error.HTTPError as e:
            try: msg = json.loads(e.read() or b'{}').get('message', '')
            except Exception: msg = ''
            self.last_error = f'{method} {path.split("?")[0]}: {e.code} {msg}'.strip()
            if e.code == 401:
                # После перезапуска клиента порт иногда сохраняется, а авторизация меняется.
                # Повторно ищем клиент только при следующем обращении. Запись не повторяем.
                self.port = self.token = None
            if e.code == 404 and method == 'GET': return None
            raise
        except Exception as e:
            self.port = None   # клиент перезапустили: найдём заново
            if method != 'GET':
                self.last_error = f'{method} {path}: {type(e).__name__} {e}'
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
            st = p.get('stats') or {}
            allies = [ally['championId'] for ally in g.get('participants') or []
                      if ally.get('participantId') != pid and p.get('teamId') in (100, 200)
                      and ally.get('teamId') == p['teamId'] and ally.get('championId')
                      and g.get('queueId') not in (1700, 1710, 1740, 1750)]
            out.append({'win': st.get('win') if type(st.get('win')) is bool else None,
                        'allies': allies, 'champ': p.get('championId'), 'k': st.get('kills', 0), 'd': st.get('deaths', 0),
                        'a': st.get('assists', 0), 'q': g.get('queueId'), 't': g.get('gameCreation', 0),
                        'lane': ((p.get('timeline') or {}).get('lane') or ''), 'role': ((p.get('timeline') or {}).get('role') or ''),
                        'remake': bool(st.get('gameEndedInEarlySurrender')), 'visionScore': st.get('visionScore'),
                        'gid': g.get('gameId'), 'dur': g.get('gameDuration') or 0,
                        'cs': st.get('totalMinionsKilled', 0) + st.get('neutralMinionsKilled', 0),
                        'dmg': st.get('totalDamageDealtToChampions', 0), 'vis': st.get('visionScore', 0), 'gold': st.get('goldEarned', 0),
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
        if isinstance(value, str) and re.fullmatch(r'[0-9]+\.[0-9]+(?:\.[0-9]+)*', value):
            return '.'.join(value.split('.')[:2])
        return None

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

    def set_runes(self, name, prim, sec, perks, shards=None, *, draft_session=None):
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
    def _legacy_helper_item_set(page, champ_id):
        """Распознаём старые автосборки по шаблону заголовка и блоков."""
        title = page.get('title')
        if (not isinstance(title, str) or not re.fullmatch(r'LoL Helper: .+: (?:популярная|лучший винрейт)', title)
                or page.get('associatedChampions') != [champ_id] or page.get('type') != 'custom'
                or page.get('startedFrom') != 'blank' or page.get('preferredItemSlots')):
            return False
        blocks = page.get('blocks')
        if not isinstance(blocks, list) or len(blocks) < 2 or not all(
                isinstance(block, dict) and isinstance(block.get('type'), str) for block in blocks):
            return False
        wards = blocks[-1].get('items')
        if (blocks[-1]['type'] != 'Тотемы' or not isinstance(wards, list)
                or not all(isinstance(item, dict) for item in wards)
                or [(item.get('id'), item.get('count')) for item in wards] != [('2055', 1), ('3340', 1), ('3364', 1)]):
            return False
        start = 1 if blocks[0]['type'] == 'Старт' else 0
        labels = [block['type'] for block in blocks[start:-1]]
        return bool(labels and re.fullmatch(r'Основа(?: \(\d+ игр, \d+%\))?', labels[0]) and all(
            label in ('Предмет 4', 'Предмет 5', 'Предмет 6') or label.startswith('Ситуативно: ')
            for label in labels[1:]))

    def set_items(self, summoner_id, champ_id, title, blocks, map_id=11, *, draft_session=None):
        """Наборы предметов в магазине для чемпиона. blocks: [(название, [id предметов])]; несколько наборов — title=[(название, blocks)]."""
        if not summoner_id:
            s = self.call('/lol-summoner/v1/current-summoner') or {}
            summoner_id = s.get('summonerId') or s.get('accountId')
        if not summoner_id: self.last_error = 'клиент не отдал id призывателя'; return False
        path = f'/lol-item-sets/v1/item-sets/{summoner_id}/sets'
        self.last_error = ''
        try:
            collection = self.call(path)
        except Exception as error:
            self.last_error = self.last_error or str(error)
            return False
        pages = collection.get('itemSets') if isinstance(collection, dict) else None
        if not isinstance(pages, list) or not all(isinstance(p, dict) for p in pages):
            self.last_error = 'клиент не отдал список наборов предметов'
            return False

        incoming = [(title, blocks)] if isinstance(title, str) else list(title)
        champ_id = int(champ_id)
        # Постоянные слоты заменяем. Старые автосборки текущего чемпиона могут иметь другие UID.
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
        # в конец без указания приоритета. Сортировкой занимается только LoL.
        replacements = {page['uid']: page for page in imported}
        personal_pages = []
        updated = []
        seen_by_uid = {}
        for page in pages:
            uid = page.get('uid')
            if uid in slot_ids:
                if uid in replacements:
                    updated.append(replacements.pop(uid))
                continue
            if self._legacy_helper_item_set(page, champ_id):
                continue
            # Повтор одной записи узнаём по UID и содержимому. Номер позиции может отличаться.
            if isinstance(uid, str) and uid:
                seen = seen_by_uid.setdefault(uid, [])
                content = {key: value for key, value in page.items() if key != 'sortrank'}
                if content in seen:
                    continue
                seen.append(content)
            personal_pages.append(page)
            updated.append(page)
        updated.extend(replacements.values())
        try:
            if draft_session is not None and not draft_session():
                self.last_error = 'драфт изменился во время импорта'
                return False
            if pages == updated:
                return True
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
        return True
