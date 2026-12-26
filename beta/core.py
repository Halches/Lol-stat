# Логика LoL Helper без интерфейса и без Windows: драфт, разбор живой игры, подсказки.
# Всё здесь проверяется тестами на любой системе (beta/tests/).
import json, math, re
from collections import defaultdict
import rune_catalog

ROLES = ['TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'UTILITY']
ROLE_RU = {'TOP': 'топ', 'JUNGLE': 'лес', 'MIDDLE': 'мид', 'BOTTOM': 'бот', 'UTILITY': 'саппорт', '': '—', 'ARAM': 'ARAM'}
LCU_ROLE = {'top': 'TOP', 'jungle': 'JUNGLE', 'middle': 'MIDDLE', 'bottom': 'BOTTOM', 'utility': 'UTILITY'}

# Время объектов сезона 2026 (секунды). Меняются в настройках, если Riot их поправит.
OBJ = {'crab': 175, 'dragon_first': 300, 'dragon_respawn': 300, 'elder_respawn': 360, 'grubs': 480, 'herald': 900,
       'baron_first': 1200, 'baron_respawn': 360, 'inhib_respawn': 300}

def smooth(w, n, k=10, base=.5):
    return (w + k * base) / (n + k)


def plural(n, one, few, many):
    m = n % 100
    w = one if m % 10 == 1 and m != 11 else few if 2 <= m % 10 <= 4 and not 12 <= m <= 14 else many
    return f'{n} {w}'


def mmss(sec):
    sec = max(0, int(sec))
    return f'{sec // 60}:{sec % 60:02d}'


class Data:
    """data.json: статистика обоих игроков, имена, предметы, lolalytics."""

    def __init__(self, d):
        self.d = d
        self.names = d['names']
        # При совпадении перевода с ключом Data Dragon приоритет у ключа.
        self.champion_aliases = {_norm(name): key for key, name in self.names.items()}
        self.champion_aliases.update((_norm(key), key) for key in self.names)
        self.ids = d['ids']                    # '62' -> 'MonkeyKing'
        self.items = d['items']
        self.lola = d['lola']
        self.champs = d.get('champs', {})        # 'Sett' -> {'tags': ['Fighter', 'Tank'], 'atk': 8, 'mag': 1, 'def': 5} (Data Dragon)
        self.lanes = {}                        # 'Seraphine' -> {'UTILITY': 52000, 'MIDDLE': 9000, ...} — игры на линиях, все чемпионы

    def lane_n(self, c, r):
        """Сколько игр у чемпиона на линии (Изумруд+): таблица по всем чемпионам, иначе lolalytics из data.json."""
        n = self.lanes.get(c, {}).get(r)
        return n if n is not None else self.lola.get(f'{c}|{r}', {}).get('n', 0)

    @classmethod
    def load(cls, path):
        return cls(json.load(open(path, encoding='utf-8')))

    def cn(self, key):
        return self.names.get(key, key or '?')

    def iname(self, iid):
        it = self.items.get(str(iid))
        return it['n'] if it else str(iid)

    def igold(self, iid):
        it = self.items.get(str(iid))
        return it['g'] if it else 0

    def items_value(self, ids):
        """Стоимость предметов как в таблице Tab: все слоты, включая особый слот сапог; без зелий, вардов и тотемов."""
        skip = {'Consumable', 'Trinket'}
        return sum(it['g'] for i in ids for it in [self.items.get(str(i))] if it and not skip & set(it.get('tags') or []))

    def who_by_riot(self, riot):
        r=(riot or '').casefold()
        if not r:return None
        matches=[who for who,p in self.d['players'].items() if p.get('riot','').casefold()==r] if '#' in r else [who for who,p in self.d['players'].items() if p.get('riot','').split('#')[0].casefold()==r]
        return matches[0] if len(matches)==1 else None

    def role_of_champ(self, c):
        """Самая частая роль чемпиона по lolalytics (сколько игр на каждой)."""
        best = max(((self.lane_n(c, r), r) for r in ROLES), default=(0, ''))
        return best[1] if best[0] else ''


class Player:
    """Статистика одного игрока: нормы, матчапы, лучшие руны и сборки."""

    def __init__(self, data, who):
        self.data, self.who = data, who
        self.games = data.d['players'][who]['g']
        self.pool = data.d['pools'].get(who, {})

    def on(self, c=None, pos=None):
        return [g for g in self.games if (c is None or g['c'] == c) and (pos is None or g['pos'] == pos)]

    def norm(self, c, pos=None):
        gs = self.on(c, pos) or self.on(c)
        if len(gs) < 3: gs = self.on(pos=pos) if pos else self.games
        def avg(k):
            xs = [g[k] for g in gs if g.get(k) is not None]
            return sum(xs) / len(xs) if xs else None
        kda = [(g['k'] + g['a']) / max(1, g['d']) for g in gs if g.get('k') is not None and g.get('d') is not None]
        return {'n': len(gs), 'csm': avg('csm'), 'cs10': avg('cs10'), 'ed': avg('ed'), 'vsm': avg('vsm'), 'd': avg('d'),
                'gpm': avg('gpm'), 'kp': avg('kp'), 'kda': sum(kda) / len(kda) if kda else None}

    def vs(self, mine, enemy):
        gs = [g for g in self.games if g['opp'] == enemy and (mine is None or g['c'] == mine)]
        w = sum(g['w'] for g in gs)
        g15 = [g['g15'] for g in gs if g['g15'] is not None]
        return {'n': len(gs), 'w': w, 'g15': sum(g15) / len(g15) if g15 else None}

    def matchup_tip(self, enemy):
        """Личный совет по матчапу из твоих игр против него: смерти до 14 минуты и как заканчивались игры."""
        gs = [g for g in self.games if g['opp'] == enemy and g.get('ed') is not None]
        if len(gs) < 2: return None
        ed = sum(g['ed'] for g in gs) / len(gs)
        base = [g['ed'] for g in self.games if g.get('ed') is not None]
        usual = sum(base) / len(base) if base else 0
        lost = [g for g in gs if not g['w']]
        early_lost = sum(1 for g in lost if g['ed'] >= 2)
        if lost and early_lost * 2 >= len(lost) and early_lost >= 2:
            return f'В {early_lost} из {len(lost)} проигрышей против {self.data.cn(enemy)} ты умирал дважды до 14 минуты: первые уровни играй от фарма и варда'
        if ed >= usual + .7:
            return f'Против {self.data.cn(enemy)} ты умираешь до 14 минуты чаще обычного ({ed:.1f} против {usual:.1f} за игру): не начинай размен первым'
        if ed <= usual - .5 and sum(g['w'] for g in gs) * 2 > len(gs):
            return f'Против {self.data.cn(enemy)} ты обычно спокойно стоишь линию ({ed:.1f} смерти до 14 мин): можно давить'
        return None

    def bad_enemies(self, min_n=3):
        by = {}
        for g in self.games:
            if g['opp']:
                o = by.setdefault(g['opp'], [0, 0]); o[0] += 1; o[1] += g['w']
        return sorted([(c, n, w) for c, (n, w) in by.items() if n >= min_n and w / n < .5], key=lambda x: smooth(x[2], x[1], 5))

    def best_runes(self, c):
        """Страница рун с лучшим сглаженным винрейтом (от 3 игр), иначе самая частая."""
        by = {}
        for g in self.on(c):
            if len(g['pk']) != 6 or not g['pr']: continue
            k = (tuple(g['pk']), g['pr'], g['sc'])
            o = by.setdefault(k, [0, 0]); o[0] += 1; o[1] += g['w']
        if not by: return None
        pick = max(by.items(), key=lambda kv: (kv[1][0] >= 3, smooth(kv[1][1], kv[1][0], 5), kv[1][0]))
        (pk, pr, sc), (n, w) = pick
        return {'perks': list(pk), 'prim': pr, 'sec': sc, 'n': n, 'w': w}

    def best_build(self, c):
        """Порядок законченных предметов: самые частые первые два + частые в итоговой сборке."""
        gs = self.on(c)
        if not gs: return []
        first, final = {}, {}
        for g in gs:
            for i, it in enumerate(g['f'][:3]):
                o = first.setdefault(it, [0, 0, 0]); o[0] += 1; o[1] += g['w']; o[2] += i
            for it in set(g['it']):
                if self.data.items.get(str(it), {}).get('done'):
                    o = final.setdefault(it, [0, 0]); o[0] += 1; o[1] += g['w']
        order = [it for it, _ in sorted(first.items(), key=lambda kv: (kv[1][2] / kv[1][0], -kv[1][0])) if first[it][0] >= max(2, len(gs) // 6)]
        rest = [it for it, _ in sorted(final.items(), key=lambda kv: -smooth(kv[1][1], kv[1][0], 5)) if it not in order and final[it][0] >= 2]
        return (order + rest)[:6]


# ---------------- Драфт ----------------

def champ_profile(data, c, dmg=None):
    """Тип урона и живучесть чемпиона: {'ap': доля магического урона 0..1, 'front': танк/брузер}.
    dmg — урон по lolalytics (точнее), иначе оценка Data Dragon (атака и магия по 10-балльной шкале)."""
    info = (getattr(data, 'champs', {}) or {}).get(c) or {}
    if dmg and dmg.get('ad', 0) + dmg.get('ap', 0) > 0: ap = dmg['ap'] / (dmg['ad'] + dmg['ap'])
    elif info: ap = info.get('mag', 0) / max(1, info.get('atk', 0) + info.get('mag', 0))
    else: ap = None
    tags = info.get('tags') or []
    front = 'Tank' in tags or ('Fighter' in tags and info.get('def', 0) >= 6)
    return {'ap': ap, 'front': front, 'known': bool(info) or ap is not None}


def team_comp(data, champs, dmgs=None):
    """Состав команды: доля AP-урона, сколько фронтлайна и сколько чемпионов учтено."""
    pr = [champ_profile(data, c, (dmgs or {}).get(c)) for c in champs if c]
    aps = [x['ap'] for x in pr if x['ap'] is not None]
    return {'n': len(pr), 'ap': sum(aps) / len(aps) if aps else None, 'front': sum(x['front'] for x in pr)}


def comp_advice(data, allies, role, pool, dmgs=None):
    """Чего не хватает команде без тебя и кто из пула это закрывает: (текст, [чемпионы пула]) или None."""
    tc = team_comp(data, allies, dmgs)
    if tc['n'] < 2 or tc['ap'] is None: return None
    need, fit = [], lambda c: True
    if tc['ap'] < .3:
        need.append('почти весь урон физический — нужен магический')
        fit = lambda c, f=fit: f(c) and (champ_profile(data, c, (dmgs or {}).get(c))['ap'] or 0) >= .5
    elif tc['ap'] > .7:
        need.append('почти весь урон магический — нужен физический')
        fit = lambda c, f=fit: f(c) and (champ_profile(data, c, (dmgs or {}).get(c))['ap'] or 1) <= .5
    if tc['front'] == 0 and tc['n'] >= 3 and role in ('TOP', 'JUNGLE', 'UTILITY'):
        need.append('нет фронтлайна — нужен танк или брузер')
        fit = lambda c, f=fit: f(c) and champ_profile(data, c)['front']
    if not need: return None
    return 'У союзников ' + ', '.join(need), [c for c in pool if fit(c)]

def guess_enemy_roles(data, champs):
    """Распределить вражеских чемпионов по ролям, максимизируя частоту по lolalytics."""
    champs = [c for c in champs if c]
    # В этих составах нельзя однозначно сопоставить ключи чемпионов и роли.
    if len(champs) > len(ROLES) or len(set(champs)) != len(champs):
        return {}

    # Частоты могут обновиться между снимками. Внутри одного расчёта читаем их один раз.
    options = []
    for champ in champs:
        counts = [(role, data.lane_n(champ, role)) for role in ROLES]
        counts.sort(key=lambda pair: pair[1], reverse=True)
        options.append([(role, math.log1p(count)) for role, count in counts])

    best_roles = ()
    best_score = -1

    def assign(roles, score):
        nonlocal best_roles, best_score
        if len(roles) == len(champs):
            if score > best_score:
                best_roles, best_score = roles, score
            return
        for role, weight in options[len(roles)]:
            if role not in roles:
                assign((*roles, role), score + weight)

    assign((), 0)
    return dict(zip(champs, best_roles))


def draft_suggest(player, role, enemies=(), unavailable=(), top=3, scope=None):
    """Кого взять: винрейт на роли со сглаживанием + матчап против вероятного оппонента + Изумруд+."""
    data = player.data
    roles = guess_enemy_roles(data, enemies)
    opp = next((c for c, r in roles.items() if r == role), None)
    pool = set(player.pool.get(role, []))
    role_results = defaultdict(list)
    matchup_results = defaultdict(list)
    for game in player.games:
        champ = game['c']
        if role is None or game['pos'] == role:
            role_results[champ].append(game['w'])
        if opp and game['opp'] == opp:
            matchup_results[champ].append(game['w'])

    if scope == 'pool':
        cands = pool
    elif scope == 'all':
        cands = {c for c in data.ids.values() if data.lane_n(c, role) > 0}
    else:
        cands = pool | set(role_results.keys())
    out = []
    for c in cands:
        if c in unavailable: continue
        results = role_results.get(c, ())
        n, w = len(results), sum(results)
        in_pool = c in pool
        if n < 2 and not in_pool and scope != 'all': continue
        s = smooth(w, n, 20)
        matchup = matchup_results.get(c, ())
        if matchup:
            wins = sum(matchup)
            s = s * .6 + smooth(wins, len(matchup), 2) * .4
        lo = data.lola.get(f'{c}|{role}')
        if lo: s += (lo['wr'] - 50) / 400
        if in_pool: s += .01
        if n:
            history_note = f'{plural(n, "игра", "игры", "игр")} на роли, {round(w / n * 100)}%'
        else:
            history_note = 'в пуле, игр на роли нет' if in_pool else 'статистика роли, личных игр нет'
        why = [history_note]
        if matchup: why.append(f'с {data.cn(opp)} {wins}–{len(matchup) - wins}')
        if lo: why.append(f'Изумруд+ {lo["wr"]:.1f}%')
        out.append({'c': c, 'name': data.cn(c), 's': s, 'why': ', '.join(why), 'pool': in_pool})
    out.sort(key=lambda x: -x['s'])
    return {'opp': opp, 'roles': roles, 'picks': out[:top]}


def parse_champ_select(sess, data):
    """Сессия выбора чемпионов из LCU -> удобный вид."""
    me_cell = sess.get('localPlayerCellId')
    my = sess.get('myTeam') or []
    mine = next((p for p in my if p.get('cellId') == me_cell), {})
    cid = lambda i: data.ids.get(str(i)) if i else None
    picked = {cid(p.get('championId')) for p in my + (sess.get('theirTeam') or [])} - {None}
    bans = sess.get('bans') or {}
    banned = {cid(b) for b in (bans.get('myTeamBans') or []) + (bans.get('theirTeamBans') or [])} - {None}
    for grp in sess.get('actions') or []:
        for a in grp:
            if a.get('type') == 'ban' and a.get('completed'): banned.add(cid(a.get('championId')))
    banned.discard(None)
    locked = any(a.get('actorCellId') == me_cell and a.get('type') == 'pick' and a.get('completed')
                 for grp in sess.get('actions') or [] for a in grp)
    aram = bool(sess.get('benchEnabled'))   # скамейка чемпионов есть только в ARAM-режимах
    if aram: locked = bool(mine.get('championId'))
    return {'role': LCU_ROLE.get((mine.get('assignedPosition') or '').lower(), ''), 'aram': aram, 'map_id': sess.get('mapId'),
            'bench': [c for c in (cid(b.get('championId') if isinstance(b, dict) else b) for b in sess.get('benchChampions') or []) if c],
            'me': cid(mine.get('championId')) or cid(mine.get('championPickIntent')),
            'enemies': [c for c in (cid(p.get('championId')) for p in sess.get('theirTeam') or []) if c],
            'unavailable': picked | banned,
            'phase': (sess.get('timer') or {}).get('phase', ''), 'locked': locked, 'arena': False,
            'left': ((sess.get('timer') or {}).get('adjustedTimeLeftInPhase') or 0) / 1000,
            'my_ids': {cid(p.get('championId')): p.get('championId') for p in my if p.get('championId')}}


# ---------------- Живая игра ----------------

def _norm(s):
    return re.sub(r'[\W_]', '', (s or '').lower())


def champ_key(p, data):
    """Ключ чемпиона (как в Data Dragon) из любых вариантов имени, которые отдаёт игра:
    game_character_displayname_Seraphine, Character_Seraphine_Name, русское имя и т.п."""
    for cand in (p.get('rawChampionName'), p.get('championName')):
        c = (cand or '').replace('game_character_displayname_', '')
        m = re.search(r'Character_([A-Za-z]+?)_Name', c)
        if m: c = m.group(1)
        n = _norm(c)
        if n and n in data.champion_aliases:
            return data.champion_aliases[n]
    raw = (p.get('rawChampionName') or '').replace('game_character_displayname_', '')
    return raw or p.get('championName', '')


def inventory_ranking(players):
    """Все чемпионы по стоимости инвентаря; при равенстве — стабильный порядок по Riot ID.

    Не учитывать наличное золото и не переставлять исходный список игроков/линий.
    """
    return sorted(players, key=lambda p: (-p['igold'], p['riot'].casefold(), p['c']))


class Game:
    """Снимок allgamedata, разобранный для подсказок и окон."""

    def __init__(self, raw, data):
        self.raw, self.data = raw, data
        gd = raw.get('gameData') or {}
        self.t = float(gd.get('gameTime') or 0)
        self.mode = gd.get('gameMode', '')
        self.sr = self.mode in ('CLASSIC','') and gd.get('mapNumber',11) == 11
        self.arena = self.mode == 'CHERRY'   # Арена: нет линий, лесников и объектов Ущелья
        ap = raw.get('activePlayer') or {}
        self.my_riot = ap.get('riotId') or ap.get('summonerName') or ''
        self.gold = float(ap.get('currentGold') or 0)
        self.players = []
        for p in raw.get('allPlayers') or []:
            its = [x.get('itemID') for x in p.get('items') or []]
            inventory_known = isinstance(p.get('items'), list) and all(type(i) is int and i > 0 for i in its)
            sp = p.get('summonerSpells') or {}
            spells = ' '.join((sp.get(k) or {}).get('rawDisplayName', '') for k in ('summonerSpellOne', 'summonerSpellTwo'))
            sc = p.get('scores') or {}
            cs = sc.get('creepScore')
            riot = p.get('riotId') or (f"{p.get('riotIdGameName', '')}#{p.get('riotIdTagLine', '')}" if p.get('riotIdGameName') else p.get('summonerName', ''))
            self.players.append({
                'riot': riot, 'c': champ_key(p, data), 'team': p.get('team'), 'pos': p.get('position') or '', 'lvl': p.get('level', 1),
                'items': its, 'igold': data.items_value(its), 'inventory_known': inventory_known,
                'k': sc.get('kills', 0), 'd': sc.get('deaths', 0), 'a': sc.get('assists', 0), 'cs': cs if type(cs) is int and cs >= 0 else None, 'ward': sc.get('wardScore', 0), 'ward_known': isinstance(sc.get('wardScore'),(int,float)),
                'deaths_known': type(sc.get('deaths')) is int and sc['deaths'] >= 0,
                'dead': p.get('isDead', False), 'respawn': p.get('respawnTimer', 0), 'smite': 'Smite' in spells, 'tp': 'Teleport' in spells,
                'spells': re.findall(r'(Summoner(?!Spell)[A-Za-z]+?)(?:_|\b)', spells),
                'keystone': ((p.get('runes') or {}).get('keystone') or {}).get('id'),
                'sec_tree': ((p.get('runes') or {}).get('secondaryRuneTree') or {}).get('id'),
            })
        identity=self.my_riot.casefold()
        matches=[p for p in self.players if p['riot'].casefold()==identity] if '#' in identity else [p for p in self.players if p['riot'].split('#')[0].casefold()==identity]
        self.me=matches[0] if identity and len(matches)==1 else None
        self.my_team = self.me['team'] if self.me else 'ORDER'
        self.allies = [p for p in self.players if p['team'] == self.my_team]
        self.enemies = [p for p in self.players if p['team'] != self.my_team]
        self.events = (raw.get('events') or {}).get('Events') or []
        self.opp = None
        if self.me:
            if self.me['pos']:
                self.opp = next((p for p in self.enemies if p['pos'] == self.me['pos']), None)
            if not self.opp:  # обычные игры без позиций: угадываем по lolalytics
                myrole = data.role_of_champ(self.me['c'])
                roles = guess_enemy_roles(data, [p['c'] for p in self.enemies])
                self.opp = next((p for p in self.enemies if roles.get(p['c']) == myrole), None)
        self.role = (self.me or {}).get('pos') or (data.role_of_champ(self.me['c']) if self.me else '')

    def team_gold(self, team):
        return sum(p['igold'] for p in self.players if p['team'] == team)

    def gold_diff(self):
        return self.team_gold(self.my_team) - sum(p['igold'] for p in self.enemies)

    def lane_diff(self):
        return (self.me['igold'] - self.opp['igold']) if self.me and self.opp else None

    def by_name(self, name):
        n=(name or '').casefold()
        if not n:return None
        matches=[p for p in self.players if p['riot'].casefold()==n] if '#' in n else [p for p in self.players if p['riot'].split('#')[0].casefold()==n or p['c'].casefold()==n]
        return matches[0] if len(matches)==1 else None

    def objectives(self, *, practice=False):
        """Таймеры: дракон, личинки, Герольд, барон (по событиям убийства)."""
        if not self.sr and not (practice and self.mode == 'PRACTICETOOL'):return {}
        o = {}
        drakes = [e for e in self.events if e.get('EventName') == 'DragonKill']
        elder = [e for e in drakes if e.get('DragonType') == 'Elder']
        teams={};unknown=0
        for event in drakes:
            if event.get('DragonType')=='Elder':continue
            killer=self.by_name(event.get('KillerName'))
            if killer and killer.get('team'):teams[killer['team']]=teams.get(killer['team'],0)+1
            else:unknown+=1
        soul=bool(elder) or any(n>=4 for n in teams.values())
        soul_unknown=not soul and unknown>0 and max(teams.values(),default=0)+unknown>=4
        if drakes:
            last = drakes[-1]['EventTime']
            o['dragon'] = None if soul_unknown else last + (OBJ['elder_respawn'] if soul else OBJ['dragon_respawn'])
            o['dragon_name'] = 'Дракон: тип не подтверждён' if soul_unknown else 'Древний дракон' if soul else 'Дракон'
        else:
            o['dragon'], o['dragon_name'] = OBJ['dragon_first'], 'Дракон'
        barons = [e for e in self.events if e.get('EventName') == 'BaronKill']
        o['baron'] = barons[-1]['EventTime'] + OBJ['baron_respawn'] if barons else OBJ['baron_first']
        if not any(e.get('EventName') == 'HordeKill' for e in self.events) and self.t < OBJ['herald'] - 15: o['grubs'] = OBJ['grubs']
        if not any(e.get('EventName') == 'HeraldKill' for e in self.events) and self.t < OBJ['herald'] + 285: o['herald'] = OBJ['herald']
        return o

    def next_cannon(self):
        """Ранние осадные волны; после 14:00 точная фаза изменённого расписания не подтверждена."""
        if not self.sr or self.t>=840:return None
        n = max(1, math.ceil((self.t - 30) / 30) + 1)
        for k in range(n, n + 12):
            ts = 30 + 30 * (k - 1)
            every = 3 if ts < 900 else 2 if ts < 1500 else 1
            if k % every == 0 and self.t <= ts < 840: return ts
        return None


# ---------------- Факты матча для голосового помощника ----------------


class Hint:
    def __init__(self, hid, text, phrase=None):
        self.id, self.text = hid, text
        self.phrase = phrase or hid


class Engine:
    """События матча. Цель фарма и свободные очки проверяются в VoiceRules."""

    def __init__(self, data, player, goals=None, enabled=None):
        self.data, self.player = data, player
        self.goals = goals or {'vsm': .8, 'early': 1, 'csm': 7}
        self.enabled = enabled
        self.done = set()
        self.last_gold = None
        self.prev = None
        self.fired = []

    def _due(self, at, game, grace=2):
        return 0 <= game.t - at <= grace and (self.prev is None or self.prev.t < at)

    def tick(self, g):
        if not g.me or not g.sr:
            return []
        out = []

        def add(topic, text, *, phrase=None, once=None):
            if once is not None:
                if once in self.done:
                    return
                self.done.add(once)
            if self.enabled is None or self.enabled.get(topic, False):
                out.append(Hint(topic, text, phrase))

        t, me, previous = g.t, g.me, self.prev
        if t < 840 and not me['dead']:
            deaths = sum(1 for event in g.events if event.get('EventName') == 'ChampionKill'
                         and 0 <= event.get('EventTime', -1) <= t and g.by_name(event.get('VictimName')) is me)
            if deaths >= 2:
                add('early_deaths', 'Две ранние смерти.', once='early_deaths')
        if (g.gold >= 2000 and t > 300 and not me['dead']
                and (self.enabled is None or self.enabled.get('hoard', False))
                and (self.last_gold is None or t - self.last_gold >= 120)):
            add('hoard', f'{g.gold:.0f} золота не потрачено')
            self.last_gold = t

        # Событие покупки требует двух снимков одного и того же участника.
        if previous:
            for current, old, topic, phrase in ((g.opp, previous.opp, 'enemy_item', 'enemy_item'),
                                                (me, previous.me, 'powerspike', 'item')):
                if (not current or not old or not current['riot'] or current['riot'] != old['riot']
                        or not current['inventory_known'] or not old['inventory_known']):
                    continue
                for item in set(current['items']) - set(old['items']):
                    if self.data.items.get(str(item), {}).get('done'):
                        add(topic, f'{self.data.cn(current["c"])} собрал {self.data.iname(item)}',
                            phrase=phrase, once=(topic, item))

        timers = g.objectives()
        for key, name in (('dragon', timers.get('dragon_name')), ('grubs', 'Личинки'),
                          ('herald', 'Герольд'), ('baron', 'Барон')):
            at = timers.get(key)
            if not at:
                continue
            for lead in (60, 30):
                if self._due(at - lead, g):
                    obj = 'elder' if key == 'dragon' and name == 'Древний дракон' else key
                    add('objectives', f'{name} через {round(at-t)} с ({mmss(at)})',
                        phrase=f'{obj}_{lead}', once=(key, at, lead))
        for event in g.events:
            if event.get('EventName') == 'InhibKilled':
                back = event['EventTime'] + OBJ['inhib_respawn']
                if self._due(back - 60, g):
                    add('inhib', f'Ингибитор восстановится через {round(back-t)} с',
                        once=('inhib', event.get('EventID'), back))
        cannon = g.next_cannon()
        if cannon and self._due(cannon - 3, g):
            add('cannon', 'Осадная волна скоро появится на базе.', once=('cannon', cannon))

        self.prev = g
        self.fired.extend((t, hint) for hint in out)
        return out


def postgame(engine, g, player):
    """Итог: цели, выполненные и нет, и одна главная ошибка."""
    if not g or not g.me: return None
    me, mins = g.me, max(1, g.t / 60)
    early = len([e for e in g.events if e.get('EventName') == 'ChampionKill' and e.get('EventTime', 0) < 840 and g.by_name(e.get('VictimName')) is me])
    team_k = sum(p['k'] for p in g.allies) or 1
    goals = engine.goals
    rows = [
        ('CS в минуту', me['cs'] / mins if me['cs'] is not None else None, goals.get('csm', 7), '>=', 1),
        ('Смертей до 14 минуты', early, goals.get('early', 1), '<=', 0),
        ('Смертей за игру', me['d'], goals.get('d', 5), '<=', 0),
        ('Обзор в минуту', me['ward'] / mins, goals.get('vsm', .8), '>=', 2),
        ('Участие в убийствах, %', (me['k'] + me['a']) / team_k * 100, goals.get('kp', 50), '>=', 0),
    ]
    if g.role == 'UTILITY': rows = rows[1:]
    res = [(n, v, th, (v >= th) if op == '>=' else (v <= th), dec) for n, v, th, op, dec in rows if v is not None]
    # невыполненные цели от самой сильной недостачи: «больше» — насколько не дотянул, «меньше» — насколько перебрал
    gap = lambda r: (1 - r[1] / r[2] if r[2] else 1) if r[0] in MORE else (r[1] - r[2]) / max(1, r[2])
    bad = sorted((r for r in res if not r[3]), key=gap, reverse=True)
    mistakes = [(r[0], r[1], r[2], ADVICE[r[0]](r[1], r[2], mins)) for r in bad[:3]]
    norm = player.norm(me['c'], g.role) if player else {}
    return {'goals': res, 'main': bad[0][0] if bad else None, 'mistakes': mistakes, 'hints': list(engine.fired), 'me': me, 'min': mins,
            'role': g.role, 'norm': norm, 'opp': g.opp['c'] if g.opp else None}


# цель итога -> поле нормы игрока (Player.norm) для сравнения «обычно у тебя»
GOAL_NORM = {'CS в минуту': 'csm', 'Смертей до 14 минуты': 'ed', 'Смертей за игру': 'd', 'Обзор в минуту': 'vsm', 'Участие в убийствах, %': 'kp'}


def game_pid(game, puuid):
    return next((x.get('participantId') for x in (game or {}).get('participantIdentities') or []
                 if (x.get('player') or {}).get('puuid') == puuid), None)


def frame_of(fr, pid):
    """Кадр игрока в минуте таймлайна (клиент отдаёт словарь по номерам, Riot API — список)."""
    pf = fr.get('participantFrames') or {}
    if isinstance(pf, dict): return pf.get(str(pid)) or pf.get(pid) or {}
    return next((x for x in pf if x.get('participantId') == pid), {})


def gold_series(tl, game, puuid, opp_cid=None):
    """Золото по минутам: ты и оппонент по линии. Оппонент — по чемпиону из игры, иначе по линии в итогах клиента."""
    pid = game_pid(game, puuid)
    ps = (game or {}).get('participants') or []
    me = next((p for p in ps if p.get('participantId') == pid), None)
    if not me: return None
    foes = [p for p in ps if p.get('teamId') != me.get('teamId')]
    opp = next((p for p in foes if opp_cid and p.get('championId') == opp_cid), None)
    if not opp:
        lane = lambda p: ((p.get('timeline') or {}).get('lane'), (p.get('timeline') or {}).get('role') if (p.get('timeline') or {}).get('lane') == 'BOTTOM' else '')
        c = [p for p in foes if lane(p) == lane(me)]
        opp = c[0] if len(c) == 1 else None
    if not opp: return None
    frames = (tl or {}).get('frames') or []
    a = [frame_of(f, pid).get('totalGold') or 0 for f in frames]
    b = [frame_of(f, opp['participantId']).get('totalGold') or 0 for f in frames]
    return {'me': a, 'opp': b, 'oc': opp.get('championId')} if len(a) > 2 else None


def gold_note(gs):
    """Подпись к графику золота: разница на 10 и 15 минуте, в конце и где было хуже всего."""
    d = [x - y for x, y in zip(gs['me'], gs['opp'])]
    out = [f'{m} мин: {d[m]:+}' for m in (10, 15) if len(d) > m]
    out.append(f'конец: {d[-1]:+}')
    w = min(range(len(d)), key=d.__getitem__)
    if d[w] < -500 and w != len(d) - 1: out.append(f'хуже всего {d[w]:+} на {w} мин')
    return ' · '.join(out)


def timeline_marks(tl, game, puuid):
    """Точки для карты смертей из таймлайна клиента: [(x, y, секунда, 'death' | 'kill')]. Координаты карты 0..15000."""
    pid = game_pid(game, puuid)
    if not pid: return []
    out = []
    for fr in (tl or {}).get('frames') or []:
        for e in fr.get('events') or []:
            if e.get('type') != 'CHAMPION_KILL' or not e.get('position'): continue
            kind = 'death' if e.get('victimId') == pid else 'kill' if e.get('killerId') == pid or pid in (e.get('assistingParticipantIds') or []) else None
            if kind: out.append((e['position'].get('x', 0), e['position'].get('y', 0), (e.get('timestamp') or 0) // 1000, kind))
    return out


MORE = ('CS в минуту', 'Обзор в минуту', 'Участие в убийствах, %')
# Совет к невыполненной цели итога: (значение, цель, минут игры) -> текст
ADVICE = {
    'CS в минуту': lambda v, th, m: f'недобрал около {round((th - v) * m)} миньонов, это примерно {round((th - v) * m * 21 / 100) * 100:.0f} золота. '
                                    'Перед уходом на базу добивай волну, а в середине игры забирай волны на боковых линиях.',
    'Смертей до 14 минуты': lambda v, th, m: f'{plural(round(v), "смерть", "смерти", "смертей")} на линии. Перед разменом проверь, где лесник врага, '
                                             'и не дави без варда в реке.',
    'Смертей за игру': lambda v, th, m: f'{plural(round(v), "смерть", "смерти", "смертей")} за игру. После линии не заходи в туман без обзора и держись ближе к команде.',
    'Обзор в минуту': lambda v, th, m: f'обзор {v:.1f} в минуту против цели {th}. Покупай контрольный вард каждый заход на базу и ставь тотем, как только он готов.',
    'Участие в убийствах, %': lambda v, th, m: f'участие {v:.0f}% против цели {th}%. Смотри на мини-карту и приходи на драконов и стычки у реки.',
}


def history_kda(rows):
    measured = [row for row in rows if all(type(row.get(key)) is int and row[key] >= 0 for key in ('k', 'd', 'a'))]
    if measured:
        return round(sum(row['k'] + row['a'] for row in measured) / max(1, sum(row['d'] for row in measured)), 1)
    return None


def summarize_history(hist, champ_id, pos=None):
    """Характеристика игрока по последним играм: серия, винрейт, игры на чемпионе, KDA и паттерны —
    тильт, в чём силён, в чём слаб (фарм, смерти, урон, обзор)."""
    if not hist: return None
    w = sum(h['win'] for h in hist)
    st = 0
    for h in hist:
        if st == 0 or (st > 0) == h['win']: st += 1 if h['win'] else -1
        else: break
    on = [h for h in hist if str(h['champ']) == str(champ_id)] if champ_id else []
    out = {'n': len(hist), 'w': w, 'streak': st, 'on': len(on), 'on_w': sum(x['win'] for x in on), 'kda': history_kda(on or hist)}
    tags = []
    if len(on) >= len(hist) * .7 and len(on) >= 5: tags.append('играет почти только на нём')
    elif champ_id and not on: tags.append('не играл на нём недавно')
    if st >= 3: tags.append(f'серия побед {st}')
    if st <= -3: tags.append(f'серия поражений {-st}')
    out['tags'] = tags
    out['tilt'], out['good'], out['bad'] = history_patterns(hist, pos)
    return out


def history_patterns(hist, pos=None):
    """Тильт, сильные и слабые стороны по последним играм клиента. Пороги — для Изумруда, у саппорта и леса свои."""
    tilt, good, bad = [], [], []
    st = 0
    for h in hist:
        if st == 0 or (st > 0) == h['win']: st += 1 if h['win'] else -1
        else: break
    if st <= -3: tilt.append(f'{plural(-st, "поражение", "поражения", "поражений")} подряд')
    last5 = hist[:5]
    if len(last5) == 5 and sum(not h['win'] for h in last5) >= 4 and st > -3: tilt.append(f'{sum(not h["win"] for h in last5)} из 5 последних проиграны')
    ds = [h.get('d') for h in hist]
    if len(ds) >= 6 and all(type(d) is int for d in ds):
        recent, before = sum(ds[:3]) / 3, sum(ds[3:]) / len(ds[3:])
        if recent >= before + 2 and recent >= 6: tilt.append(f'смертей всё больше: {recent:.0f} за игру против {before:.0f} раньше')
    if st >= 3: good.append(f'в форме, {plural(st, "победа", "победы", "побед")} подряд')
    games = [h for h in hist if h.get('dur', 0) >= 600]
    if len(games) < 3: return tilt, good, bad
    mins = sum(h['dur'] for h in games) / 60
    if all(type(h.get('d')) is int for h in games):
        avg_d = sum(h['d'] for h in games) / len(games)
        if avg_d <= 4: good.append(f'редко умирает ({avg_d:.1f} за игру)')
        elif avg_d >= 7: bad.append(f'часто умирает ({avg_d:.1f} за игру)')
    if all(all(type(h.get(key)) is int for key in ('k', 'd', 'a')) for h in games):
        kda = sum(h['k'] + h['a'] for h in games) / max(1, sum(h['d'] for h in games))
        if kda >= 4: good.append(f'KDA {kda:.1f}')
        elif kda <= 2: bad.append(f'KDA {kda:.1f}')
    if all(all(type(h.get(key)) in (int, float) for key in ('cs', 'vis', 'dmg')) for h in games):
        sup = pos == 'UTILITY'
        csm = sum(h['cs'] for h in games) / mins
        if not sup:
            hi, lo = (6.5, 4.8) if pos == 'JUNGLE' else (7.5, 5.8)
            if csm >= hi: good.append(f'хорошо фармит ({csm:.1f} CS/мин)')
            elif csm <= lo: bad.append(f'слабый фарм ({csm:.1f} CS/мин)')
        dmg = sum(h['dmg'] for h in games) / mins
        if dmg >= (700 if sup else 900): good.append(f'много урона ({dmg:.0f}/мин)')
        elif not sup and dmg <= 450: bad.append(f'мало урона ({dmg:.0f}/мин)')
        vis = sum(h['vis'] for h in games) / mins
        hi, lo = (2.2, 1.3) if sup else (1.2, .45)
        if vis >= hi: good.append(f'сильный обзор ({vis:.1f}/мин)')
        elif vis <= lo: bad.append(f'мало обзора ({vis:.1f}/мин)')
    return tilt, good, bad


def item_remaining(data, it, owned):
    """Сколько золота докупить до предмета it, если owned (список id) уже есть. Использованные компоненты убираются из owned."""
    it = str(it)
    if it in owned:
        owned.remove(it); return 0
    info = data.items.get(it) or {}
    comps = [str(x) for x in info.get('from', [])]
    if not comps: return info.get('g', 0)
    own_cost = info.get('g', 0) - sum((data.items.get(x) or {}).get('g', 0) for x in comps)
    return own_cost + sum(item_remaining(data, x, owned) for x in comps)


def next_item_plan(data, player, champ, items, gold):
    """Следующий крупный предмет по лучшей сборке игрока: что докупить сейчас и сколько не хватает.
    -> {'item', 'need' (до предмета), 'comp', 'comp_need' (до компонента)} или None."""
    if not player: return None
    have = [str(i) for i in items]
    target = next((i for i in player.best_build(champ) if str(i) not in have), None)
    if not target: return None
    owned = list(have)
    need = item_remaining(data, target, owned)
    comps = []
    for x in (data.items.get(str(target)) or {}).get('from', []):
        o = list(have)
        r = item_remaining(data, x, o)
        if r > 0: comps.append((str(x), r))
    afford = [c for c in comps if c[1] <= gold]
    comp = max(afford, key=lambda c: c[1]) if afford else (min(comps, key=lambda c: c[1]) if comps else (str(target), need))
    return {'item': str(target), 'need': max(0, need - gold), 'total': need, 'comp': comp[0], 'comp_need': max(0, comp[1] - gold)}


# ---------------- Сборки по Европе (lolalytics, EUW, Изумруд+) ----------------

LOLA_LANE = {'TOP': 'top', 'JUNGLE': 'jungle', 'MIDDLE': 'middle', 'BOTTOM': 'bottom', 'UTILITY': 'support'}
LOLA_FIX = {'MonkeyKing': 'wukong'}
SPELL_KEY = {1: 'SummonerBoost', 3: 'SummonerExhaust', 4: 'SummonerFlash', 6: 'SummonerHaste', 7: 'SummonerHeal', 11: 'SummonerSmite',
             12: 'SummonerTeleport', 13: 'SummonerMana', 14: 'SummonerDot', 21: 'SummonerBarrier', 32: 'SummonerSnowball'}
SPELL_ID = {v: k for k, v in SPELL_KEY.items()}
SPELL_RU = {'SummonerFlash': 'Скачок', 'SummonerDot': 'Воспламенение', 'SummonerTeleport': 'Телепорт', 'SummonerSmite': 'Кара',
            'SummonerHeal': 'Исцеление', 'SummonerBarrier': 'Барьер', 'SummonerExhaust': 'Изнурение', 'SummonerHaste': 'Призрак',
            'SummonerBoost': 'Очищение', 'SummonerMana': 'Ясность', 'SummonerSnowball': 'Метка'}


def lola_url(champ, role):
    if role == 'ARAM': return f"https://lolalytics.com/lol/{LOLA_FIX.get(champ, champ.lower())}/aram/build/?tier=all"
    return (f"https://lolalytics.com/lol/{LOLA_FIX.get(champ, champ.lower())}/build/"
            f"?lane={LOLA_LANE.get(role, 'top')}&tier=emerald_plus&region=euw")


def rune_tree(perk):
    return rune_catalog.TREE.get(perk)


def restore_lola_styles(build):
    """Обновляем ранее закэшированные сборки, где ветки выводились из цифр ID."""
    # В старом кэше одинаковые варианты могли возникнуть при подстановке популярной сборки.
    if 'win_from_source' not in build and build.get('pick') and build.get('win') == build['pick']:
        build['win'] = None
    for variant in (build, build.get('pick'), build.get('win')):
        if isinstance(variant, dict):
            perks = variant.get('perks')
            if isinstance(perks, list) and len(perks) == 6:
                variant['prim'] = rune_tree(perks[0])
                variant['sec'] = rune_tree(perks[4])
    return build


def parse_lola_build(html):
    """Страница сборки lolalytics -> руны, заклинания и предметы, которые там выделены, с числом игр."""
    toks = re.findall(r'<img[^>]*?(rune68|item64|spell64|statmod\w*)/(\d+)\.webp[^>]*?class="([^"]*)"|>([^<>]{2,40})<', html)
    seq = []
    for kind, i, cls, txt in toks:
        if kind:
            if 'grayscale' not in cls: seq.append((kind[:4], int(i)))
        elif txt.strip(): seq.append(('t', txt.strip()))
    def section(name, stop):
        """Выделенные иконки после заголовка name до заголовка stop, плюс первые «N Games» и «% Win Rate» в ней."""
        try: a = next(k for k, s in enumerate(seq) if s == ('t', name))
        except StopIteration: return [], None, None
        ids, n, wr = [], None, None
        for k in range(a + 1, len(seq)):
            kind, v = seq[k]
            if kind == 't':
                if v in stop: break
                m = re.match(r'([\d,]+) Games$', v)
                if m and n is None: n = int(m.group(1).replace(',', ''))
                if v == '% Win Rate' and wr is None and k and re.match(r'[\d.]+$', str(seq[k - 1][1])): wr = float(seq[k - 1][1])
            else: ids.append(v)
            if kind == 't' and re.match(r'[\d.,]+$', v) and v not in stop:
                if wr is None and '.' in v: wr = float(v)
                elif n is None and '.' not in v: n = int(v.replace(',', ''))
        return ids, n, wr
    t = ' '.join(str(v) for _, v in seq)
    m = re.search(r'([\d.]+) Win Rate [\d.]+ WR Delta', t)
    games = re.search(r'Ban Rate ([\d,]+) Games', t)
    spells, _, _ = section('Summoner Spells', {'Skill Order', 'Primary Runes'})
    prim, nr, wrr = section('Primary Runes', {'Secondary'})
    sec, _, _ = section('Secondary', {'Stat Mods'})
    shards, _, _ = section('Stat Mods', {'Starting Items'})
    start, ns, _ = section('Starting Items', {'Core Build'})
    core_, nc, wrc = section('Core Build', {'Item 4'})
    i4, _, _ = section('Item 4', {'Item 5'})
    i5, _, _ = section('Item 5', {'Item 6'})
    i6, _, _ = section('Item 6', {'LEGEND:'})
    prim = [p for p in prim if p > 5100]; sec = [p for p in sec if p > 5100]
    if len(prim) < 4 or len(sec) < 2: return None
    return {'spells': [SPELL_KEY.get(s, s) for s in spells][:2], 'prim': rune_tree(prim[0]), 'sec': rune_tree(sec[0]), 'perks': prim[:4] + sec[:2],
            'shards': [s for s in shards][:3], 'start': start, 'core': core_[:3], 'i4': i4, 'i5': i5, 'i6': i6,
            'n_runes': nr, 'wr_runes': wrr, 'n_core': nc, 'wr_core': wrc, 'wr': float(m.group(1)) if m else None,
            'games': int(games.group(1).replace(',', '')) if games else None}


def lola_build_items(b):
    """Порядок предметов: основа, затем по одному лучшему варианту 4–6 слота без повторов."""
    out = list(b['core'])
    for opts in (b['i4'], b['i5'], b['i6']):
        it = next((x for x in opts if x not in out), None)
        if it: out.append(it)
    return out


# ---------------- Контрпики, синергия и баны (lolalytics, Изумруд+) ----------------

def mode_build(html, champion, data, mode):
    """Use the champion header of a validated ARAM or Arena page."""
    cid = next((int(key) for key, name in data.ids.items() if name == champion), None)
    if cid is None or mode not in ('aram', 'arena'):
        return None
    tier = 'all' if mode == 'aram' else 'emerald_plus'
    for script in re.finditer(r'<script\b[^>]*type=["\']qwik/json["\'][^>]*>(.*?)</script>', html, re.S):
        try:
            objects = json.loads(script[1])['objs']
            def read(ref, objects=objects):
                return objects[int(ref.rstrip('!'), 36)]
            records = [obj for obj in objects if isinstance(obj, dict)]
            context = any(all(key in obj and read(obj[key]) == expected for key, expected in
                              [('page', 'arena' if mode == 'arena' else 'build'), ('mode', mode), ('tier', tier), ('region', 'all'), ('cid', cid)])
                          for obj in records)
            if not context:
                continue
            for obj in records:
                if 'header' not in obj or 'response' not in obj:
                    continue
                header = read(obj['header'])
                if read(read(obj['response'])['valid']) is not True or read(header['cid']) != cid:
                    continue
                games, wr = read(header['n']), read(header['wr'])
                if type(games) is not int or games <= 0 or type(wr) not in (int,float) or not 0 <= wr <= 100:
                    continue
                if mode == 'arena':
                    return {'n': games, 'wr': wr}
                if read(header['queue']) == 450:
                    result = parse_lola_build(html) or {'pick': None, 'win': None}
                    return dict(result, games=games, wr=wr)
        except (ValueError, AttributeError, KeyError, IndexError, TypeError):
            continue
    return None


def parse_lola_arena(html):
    """Чемпион в Арене со страницы lolalytics: винрейт и число игр. Винрейты аугментов и предметов Арены Riot показывать запрещает."""
    t = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html))
    wr, n = re.search(r'([\d.]+) ?% Win Rate', t), re.search(r'([\d,]+) Games', t)
    return {'wr': float(wr.group(1)), 'n': int(n.group(1).replace(',', ''))} if wr and n else None


def arena_stats(games, champ=None):
    """Сводка игр Арены (из arena.json): игр, среднее место, доля топ-4, побед, средний урон."""
    gs = [g for g in games if g.get('place') and (champ is None or g['c'] == champ)]
    if not gs: return None
    n = len(gs)
    return {'n': n, 'avg': sum(g['place'] for g in gs) / n, 'top4': sum(g['place'] <= 4 for g in gs) / n * 100,
            'wins': sum(g['place'] == 1 for g in gs), 'dmg': sum(g.get('dmg') or 0 for g in gs) / n}


def arena_best(games, n=3, min_games=3):
    """Твои лучшие чемпионы Арены по среднему месту (от min_games игр)."""
    by = {}
    for g in games:
        if g.get('place'): by.setdefault(g['c'], []).append(g)
    rows = [(c, arena_stats(gs)) for c, gs in by.items() if len(gs) >= min_games]
    return sorted(rows, key=lambda x: (x[1]['avg'], -x[1]['n']))[:n]


def arena_result(game, puuid):
    """Итог игры Арены из истории клиента: место, урон, счёт, чемпион и чемпион напарника."""
    pid = game_pid(game, puuid)
    ps = (game or {}).get('participants') or []
    p = next((x for x in ps if x.get('participantId') == pid), None)
    if not p: return None
    st = p.get('stats') or {}
    sub = st.get('playerSubteamId')
    mate = next((x for x in ps if x is not p and sub and (x.get('stats') or {}).get('playerSubteamId') == sub), None)
    return {'place': st.get('subteamPlacement') or st.get('placement'), 'dmg': st.get('totalDamageDealtToChampions', 0),
            'k': st.get('kills', 0), 'd': st.get('deaths', 0), 'a': st.get('assists', 0), 'c': p.get('championId'),
            'mate': mate.get('championId') if mate else None}


def parse_lola_avg(html):
    """Средние за игру со страницы сборки lolalytics: убийства, смерти, помощь, золото, CS (миньоны + лес)."""
    t = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html))
    f = lambda p: float(re.search(p, t).group(1).replace(',', ''))
    try:
        return {'k': f(r'Kills: ([\d.]+)'), 'd': f(r'Deaths: ([\d.]+)'), 'a': f(r'Assists: ([\d.]+)'), 'g': f(r'Gold: ([\d,]+)'),
                'cs': f(r'Minions Killed: ([\d.]+)') + f(r'Jungle CS: ([\d.]+)')}
    except Exception:
        return None


def lola_api(ep, champ, role, region='all', *, patch='30', tier='emerald_plus'):
    """JSON lolalytics: ep='counter' — винрейт champ против каждого на линии, ep='build-team' — с каждым союзником,
    ep='build-full' — руны и предметы (популярные и с лучшим винрейтом)."""
    return (f"https://a1.lolalytics.com/mega/?ep={ep}&v=1&patch={patch}&c={LOLA_FIX.get(champ, champ.lower())}"
            f"&lane={LOLA_LANE.get(role, 'all')}&tier={tier}&queue=ranked&region={region}")


def lola_euw_sample(raw, tier='emerald_plus'):
    """Сверяем фильтры, если источник их вернул. В header.tier также бывает оценка чемпиона."""
    if not isinstance(raw, dict):
        return False
    for key in ('header', 'stats', 'filters', 'response'):
        context = raw.get(key)
        if context is None:
            continue
        if not isinstance(context, dict):
            return False
        if 'region' in context and str(context['region']).lower() not in ('euw', 'euw1'):
            return False
        if 'tier' in context:
            value = context['tier']
            if key == 'header' and isinstance(value, str) and re.fullmatch(r'[SABCDF][+-]?', value):
                continue
            if not isinstance(value, str) or value.lower() != tier:
                return False
    return True


def _valid_lola_pair(rate, edge, games):
    # Сравнения с обеими границами отклоняют также NaN и бесконечности.
    return (type(rate) in (int, float) and 0 <= rate <= 100
            and type(edge) in (int, float) and -100 <= edge <= 100
            and type(games) is int and 0 < games < 2**53)


def lola_counters(j, data, min_n=150):
    """Ответ ep=counter -> {враг: (винрейт champ против него, Δ2, игр)}. Δ2 < 0 — champ проигрывает ему сверх ожидаемого.
    Редкие на линии чемпионы (меньше 0,4% матчапов) отбрасываем: высокий винрейт на 200 играх — шум, а не контрпик."""
    rows = [row for row in (j or {}).get('counters') or []
            if isinstance(row, dict) and _valid_lola_pair(row.get('vsWr'), row.get('d2'), row.get('n'))]
    floor = max(min_n, sum(x['n'] for x in rows) * .004)
    out = {}
    for x in rows:
        c = data.ids.get(str(x.get('cid')))
        if c and x.get('n', 0) >= floor: out[c] = (x['vsWr'], x['d2'], x['n'])
    return out


def lola_team(j, data, min_n=150):
    """Ответ ep=build-team -> {(линия LCU, союзник): (винрейт вместе, Δ2, игр)}."""
    back = {v: k for k, v in LOLA_LANE.items()}
    out = {}
    for lane, rows in ((j or {}).get('team') or {}).items():
        if lane not in back or not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, (tuple, list)) or len(row) != 6:
                continue
            cid, wr, _, d2, _, n = row
            c = data.ids.get(str(cid))
            if c and _valid_lola_pair(wr, d2, n) and n >= min_n:
                out[(back[lane], c)] = (wr, d2, n)
    return out


def counter_picks(cnt, top=3, pool=()):
    """Кто контрит врага: у кого он сильнее всего проигрывает (Δ2). Чемпионы из пула идут отдельно."""
    worst = sorted(cnt.items(), key=lambda kv: kv[1][1])
    return ([(c, -d2, 100 - wr) for c, (wr, d2, n) in worst if d2 <= -1][:top],
            [(c, -cnt[c][1], 100 - cnt[c][0]) for c in pool if c in cnt])


def ban_suggest(player, unavailable=(), top=3, role=None, cnt=None):
    """Кого банить на твоей линии: твои игры против него на этой линии + насколько он контрит твой пул (lolalytics Δ2).
    cnt — {твой чемпион: lola_counters(...)} для чемпионов пула на этой линии."""
    data = player.data
    score, why = {}, {}
    by = {}
    for g in player.games:
        if g['opp'] and (role is None or g['pos'] == role):
            o = by.setdefault(g['opp'], [0, 0]); o[0] += 1; o[1] += g['w']
    for c, (n, w) in by.items():
        if n >= 2 and w / n < .5:
            score[c] = score.get(c, 0) + (n - 2 * w) * 1.5
            why.setdefault(c, []).append(f'ты {w}–{n - w}')
    mine = cnt or {}
    for c in {e for v in mine.values() for e in v}:
        hurt = [(m, -v[c][1]) for m, v in mine.items() if c in v and v[c][1] < 0]
        if not hurt: continue
        s = sum(h for _, h in hurt) / max(1, len(mine))
        if s < .8: continue
        score[c] = score.get(c, 0) + s
        hurt.sort(key=lambda x: -x[1])
        why.setdefault(c, []).append('контрит ' + ', '.join(f'{data.cn(m)} −{h:.1f}%' for m, h in hurt[:2]))
    out = [(c, s, ' · '.join(why[c])) for c, s in score.items() if c not in unavailable]
    out.sort(key=lambda x: -x[1])
    return out[:top]


def ban_pool(player, role, top=3):
    """Чемпионы, на которых ты скорее всего сыграешь на линии: пул, иначе самые частые."""
    pool = list(player.pool.get(role, []))
    if len(pool) < top:
        cnt = {}
        for g in player.on(pos=role): cnt[g['c']] = cnt.get(g['c'], 0) + 1
        pool += [c for c, _ in sorted(cnt.items(), key=lambda kv: -kv[1]) if c not in pool]
    return pool[:max(top, len(player.pool.get(role, [])))][:5]


# ---------------- История матчей из клиента ----------------

QUEUE_RU = {420: 'Одиночная', 440: 'Гибкая', 400: 'Обычная', 430: 'Обычная', 490: 'Быстрая', 450: 'ARAM', 1700: 'Арена', 1900: 'URF'}
TIER_ORDER = ['IRON', 'BRONZE', 'SILVER', 'GOLD', 'PLATINUM', 'EMERALD', 'DIAMOND', 'MASTER', 'GRANDMASTER', 'CHALLENGER']
DIV_ORDER = {'IV': 0, 'III': 1, 'II': 2, 'I': 3}


def ladder(r):
    """Звание одним числом, чтобы считать разницу LP через повышения: 100 LP на дивизион."""
    if not r or r.get('tier') not in TIER_ORDER: return None
    t = TIER_ORDER.index(r['tier'])
    if t >= 7: return 2800 + r.get('lp', 0)
    return t * 400 + DIV_ORDER.get(r.get('div'), 0) * 100 + r.get('lp', 0)


def lp_changes(hist, snaps):
    """LP за каждую одиночную игру по снимкам звания [время мс, ladder]: снимок до игры и первый после,
    если между ними не было других одиночных игр. {gid: +/-LP}."""
    out = {}
    solo = sorted((h for h in hist if h.get('q') == 420), key=lambda h: h['t'])
    for i, h in enumerate(solo):
        end = h['t'] + h.get('dur', 0) * 1000
        nxt = solo[i + 1]['t'] if i + 1 < len(solo) else float('inf')
        before = [v for t, v in snaps if t <= h['t']]
        after = [v for t, v in snaps if end <= t < nxt]
        if before and after: out[h['gid']] = after[0] - before[-1]
    return out


def lcu_pos(p):
    tl = p.get('timeline') or {}
    lane, role = (tl.get('lane') or '').upper(), (tl.get('role') or '').upper()
    if lane in ('MID', 'MIDDLE'): return 'MIDDLE'
    if lane in ('BOT', 'BOTTOM'): return 'UTILITY' if 'SUPPORT' in role else 'BOTTOM'
    return lane if lane in ('TOP', 'JUNGLE') else ''


def review_game(g, puuid, data):
    """Разбор игры из /lol-match-history/v1/games/{id}: обе команды и короткий разбор твоей игры против оппонента по линии."""
    if not g: return None
    who = {x.get('participantId'): x.get('player') or {} for x in g.get('participantIdentities') or []}
    mins = max(1, (g.get('gameDuration') or 0) / 60)
    rows = []
    for p in g.get('participants') or []:
        st, pl = p.get('stats') or {}, who.get(p.get('participantId'), {})
        rows.append({'team': p.get('teamId'), 'c': data.ids.get(str(p.get('championId'))), 'pos': lcu_pos(p),
                     'name': pl.get('gameName') or pl.get('summonerName') or '', 'me': pl.get('puuid') == puuid,
                     'win': bool(st.get('win')), 'k': st.get('kills', 0), 'd': st.get('deaths', 0), 'a': st.get('assists', 0),
                     'cs': st.get('totalMinionsKilled', 0) + st.get('neutralMinionsKilled', 0), 'gold': st.get('goldEarned', 0),
                     'dmg': st.get('totalDamageDealtToChampions', 0), 'vis': st.get('visionScore', 0), 'lvl': st.get('champLevel', 0),
                     'items': [st.get(f'item{i}', 0) for i in range(7)]})
    me = next((r for r in rows if r['me']), None)
    out = {'rows': rows, 'min': mins, 'me': me, 'q': g.get('queueId'), 'lines': []}
    if not me: return out
    team = [r for r in rows if r['team'] == me['team']]
    opp = next((r for r in rows if r['team'] != me['team'] and r['pos'] and r['pos'] == me['pos']), None)
    out['opp'] = opp
    tk_ = sum(r['k'] for r in team) or 1
    kp = (me['k'] + me['a']) / tk_ * 100
    share = me['dmg'] / max(1, sum(r['dmg'] for r in team)) * 100
    csm, vsm = me['cs'] / mins, me['vis'] / mins
    good, bad = [], []
    sup, jg = me['pos'] == 'UTILITY', me['pos'] == 'JUNGLE'
    if not sup:
        lo, hi = (5, 6.5) if jg else (6, 7.5)
        (good if csm >= hi else bad if csm < lo else []).append(f'фарм {csm:.1f} CS/мин')
    (good if me['d'] <= 3 else bad if me['d'] >= 7 else []).append(f'{plural(me["d"], "смерть", "смерти", "смертей")}')
    (good if kp >= 60 else bad if kp < 40 else []).append(f'участие в убийствах {kp:.0f}%')
    vg, vb = (2.0, 1.2) if sup else (1.0, .5)
    (good if vsm >= vg else bad if vsm < vb else []).append(f'обзор {vsm:.1f}/мин')
    if not sup: (good if share >= 28 else bad if share < 16 else []).append(f'{share:.0f}% урона команды')
    if opp:
        dg, dc = me['gold'] - opp['gold'], me['cs'] - opp['cs']
        t = f"против {data.cn(opp['c'])}: золото {dg:+d}, CS {dc:+d}, {me['k']}/{me['d']}/{me['a']} против {opp['k']}/{opp['d']}/{opp['a']}"
        out['lines'].append((t[0].upper() + t[1:], 'good' if dg > 500 else 'bad' if dg < -500 else 'fg'))
    if good: out['lines'].append(('Хорошо: ' + ', '.join(good), 'good'))
    if bad: out['lines'].append(('Плохо: ' + ', '.join(bad), 'bad'))
    tip = None
    if me['d'] >= 7: tip = 'меньше смертей: каждую смерть разбирай — где не было варда и куда пропал лесник врага'
    elif not sup and csm < (5 if jg else 6): tip = 'фарм: доигрывай волны между драками, не уходи с линии с полной волной'
    elif kp < 40: tip = 'чаще присоединяйся к драке за объекты, держи телепорт или ротацию к дракону'
    elif vsm < vb: tip = 'больше вардов: покупай контрольный вард при каждом возвращении'
    if tip: out['lines'].append(('Главное на следующую игру: ' + tip, 'gold'))
    return out


# ---------------- Две сборки lolalytics: популярная и с лучшим винрейтом (ep=build-full) ----------------

# Ситуативные предметы: против чего и когда. Только то, что следует из описания предмета; остальным подписи нет.
SITU = {
    3075: ('против лечения', 'против лечения и автоатак: бери, когда у врагов лечатся'),
    3076: ('против лечения', 'дешёвое антилечение: бери рано против лечащихся'),
    3165: ('против лечения', 'против лечения: бери, когда у врагов лечатся'),
    3033: ('против лечения', 'против лечения и брони'),
    3123: ('против лечения', 'дешёвое антилечение: бери рано против лечащихся'),
    6609: ('против лечения', 'против лечения: бери, когда у врагов лечатся'),
    3156: ('против магов', 'против магического бурста: щит от магии'),
    4401: ('против магов', 'против магического урона'),
    3065: ('против магов', 'против магов, усиливает твоё лечение'),
    2504: ('против магов', 'против магического урона'),
    3091: ('против магов', 'против магического урона'),
    3111: ('против магов и контроля', 'сапоги против магов и контроля'),
    3047: ('против AD', 'сапоги против автоатак'),
    3143: ('против критов', 'против критующих стрелков'),
    3110: ('против автоатак', 'против автоатакующих'),
    6333: ('против бурста', 'против бурста AD: растягивает урон'),
    3053: ('против бурста', 'против бурста в затяжных драках, даёт стойкость'),
    3026: ('если фокусят', 'если тебя фокусят: второе воскрешение, поздняя игра'),
    3157: ('против бурста', 'против бурста: остановка времени'),
    3814: ('против контроля', 'щит от одного умения: против ключевого контроля'),
    3102: ('против контроля', 'щит от одного умения: против ключевого контроля'),
    3139: ('против контроля', 'снимает контроль'),
    3140: ('против контроля', 'снимает контроль'),
    3036: ('против танков', 'против врагов с большим запасом здоровья'),
    6694: ('против брони', 'против брони'),
    6695: ('против щитов', 'против щитов'),
    3135: ('против маг. защиты', 'против магической защиты'),
    3137: ('против маг. защиты', 'против магической защиты'),
}


def _lola_variant(v):
    """summary.pick / summary.win -> руны, заклинания, старт и основа."""
    try:
        return _parse_lola_variant(v)
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return None


def _parse_lola_variant(v):
    ru, it = v.get('runes') or {}, v.get('items') or {}
    st = ru.get('set') or {}
    prim, sec = st.get('pri') or [], st.get('sec') or []
    if not isinstance(prim, list) or not isinstance(sec, list) or len(prim) < 4 or len(sec) < 2: return None
    core_ = it.get('core') or {}
    core_items = list(core_.get('set') or []) or [it[k]['id'] for k in ('item1','item2','item3') if isinstance(it.get(k), dict) and it[k].get('id')]
    if any(type(item) is not int for item in core_items): return None
    ids = lambda xs: [x['id'] for x in xs if isinstance(x, dict) and type(x.get('id')) is int] if isinstance(xs, list) else []
    start_items = (it.get('start') or {}).get('set') or []
    count, rate = core_.get('n'), core_.get('wr')
    return {'spells': [SPELL_KEY.get(s, s) for s in ((v.get('sums') or {}).get('ids') or [])][:2],
            'prim': rune_tree(prim[0]), 'sec': rune_tree(sec[0]), 'perks': prim[:4] + sec[:2], 'shards': (st.get('mod') or [])[:3],
            'n_runes': ru.get('n'), 'wr_runes': ru.get('wr'),
            'start': [item for item in start_items if type(item) is int] if isinstance(start_items, list) else [],
            'core': core_items,
            'n_core': count if type(count) is int and count >= 0 else None,
            'wr_core': rate if type(rate) in (float, int) and 0 <= rate <= 100 else None,
            'i4': ids(it.get('item4')), 'i5': ids(it.get('item5')), 'i6': ids(it.get('item6')),
            'skills': ''.join('QWER'[int(ch) - 1] for ch in str((v.get('skillorder') or {}).get('id') or '') if ch in '1234'),
            'skill_prio': str((v.get('skillpriority') or {}).get('id') or '')}


def parse_lola_full(j, data=None):
    """Ответ ep=build-full -> популярная сборка (верхний уровень и 'pick'), сборка с лучшим винрейтом ('win')
    и ситуативные предметы ('situ': [(id, коротко, когда)]), которые часто покупают, но вне основы."""
    if not isinstance(j, dict) or not isinstance(s := j.get('summary'), dict): return None
    pick, win = _lola_variant(s.get('pick') or {}), _lola_variant(s.get('win') or {})
    if not pick: return None
    out = dict(pick)
    out.update(pick=pick, win=win, win_from_source=win is not None)
    header = j['header'] if isinstance(j.get('header'), dict) else {}
    out['games'] = header.get('n') or j.get('n')
    out['wr'] = header.get('wr')
    dm = header.get('damage')
    if isinstance(dm, dict):
        values = [dm.get(key) for key in ('physical', 'magic', 'true')]
        if all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values) and any(values):
            out['dmg'] = dict(zip(('ad', 'ap', 'true'), values))
            out['damage_schema'] = 1
    used = set(pick['core']) | set((win or pick)['core'])
    situ = []
    boots = j['boots'][:3] if isinstance(j.get('boots'), list) else []
    popular = j['popularItem'] if isinstance(j.get('popularItem'), list) else []
    for row in boots + popular:
        if not isinstance(row, (list, tuple)) or len(row) < 3: continue
        iid, _, pr = row[:3]
        if type(iid) is not int or type(pr) not in (int, float): continue
        if iid in used or iid in (x[0] for x in situ) or pr < .5: continue
        if iid in SITU: situ.append((iid, *SITU[iid]))
    out['situ'] = situ[:8]
    return out


def lola_item_sets(b, name):
    """Наборы предметов для магазина: популярная сборка и с лучшим винрейтом, в конце каждой — ситуативные с подписями."""
    situ = {}
    for iid, short, _ in b.get('situ') or []: situ.setdefault(short, []).append(iid)
    tail = [(f'Ситуативно: {k}', v) for k, v in situ.items()] + [('Тотемы', [2055, 3340, 3364])]
    sets = []
    for key, title in (('pick', 'популярная'), ('win', 'лучший винрейт')):
        v = b.get(key) if 'pick' in b or key == 'win' else b
        if not v:
            continue
        n = f" ({v['n_core']} игр, {v['wr_core']:.0f}%)" if v.get('n_core') and v.get('wr_core') else ''
        blocks = [('Старт', v['start']), ('Основа' + n, v['core']), ('Предмет 4', v['i4']), ('Предмет 5', v['i5']), ('Предмет 6', v['i6'])] + tail
        sets.append((f'{name}: {title}', blocks))
    return sets


def lola_lanes(lists, data):
    """Ответы ep=list по пяти линиям {роль LCU: json} -> {чемпион: {роль: игр}} для угадывания линий врагов."""
    out = {}
    for role, j in lists.items():
        for cid, x in ((j or {}).get('cid') or {}).items():
            c = data.ids.get(str(cid))
            if c: out.setdefault(c, {})[role] = x.get('games', 0)
    return out
