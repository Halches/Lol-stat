"""Разрешённые поля завершённых матчей для сайта, архива и справочника."""
from datetime import datetime, timezone
import hashlib
import re

from players import NAMES


GAME = 'id start dur q qn ver full win100 gd xd ppos kall kev obev obj'.split()
PART = 'c team pos k d a cs dmg g items me vs sg sx sc buys tr ar share imp'.split()
MINE = ('who pid c team pos win k d a cs csm g gpm dmg dpm dshare kp taken vs vsm cw wards wk '
        'solo plates turret dead lvl lm10 maxcs opp diffs deaths early_d lane_d ganked items sums '
        'keystone prim sec ff early_ff firstblood dpos gk skills first perks imp tr ar share').split()
OPP = 'c k d a cs dmg'.split()
ARENA = 'id who t dur c place k d a dmg pc'.split()


def fields(row, allowed):
    return {k: v for k, v in row.items() if k in allowed}


def alias(label, name, stamp):
    # Сопоставляем напарников лишь в одном сезоне и режиме. Публичный псевдоним
    # не доказывает анонимность. Ключи API для такого сопоставления не нужны.
    if re.fullmatch(label + ' [0-9A-F]{12}', name):
        return name
    year = datetime.fromtimestamp(stamp, timezone.utc).year
    identity = f'Lol-stat/{year}/{label}/{name}'.encode()
    return label + ' ' + hashlib.sha256(identity).hexdigest()[:12].upper()


def public_game(game):
    result = fields(game, GAME)
    result['me'] = []
    for me in game.get('me', []):
        row = fields(me, MINE)
        if row.get('opp'):
            row['opp'] = fields(row['opp'], OPP)
        result['me'].append(row)
    mine = {m.get('team') for m in result['me']}
    result['parts'] = []
    for i, player in enumerate(game.get('parts', []), 1):
        row = fields(player, PART)
        who = player.get('me')
        if who in NAMES:
            name = NAMES[who].split('#')[0]
        elif player.get('team') in mine and player.get('n'):
            raw = player['n'] + ('#' + player['t'] if player.get('t') else '')
            name = alias('Союзник', raw, game.get('start', 0) / 1000)
        else:
            # Для соперников связь с другими играми сайту не нужна.
            name = f'Игрок {i}'
        row.update(n=name, t='')
        result['parts'].append(row)
    return result


def public_arena(game):
    row = fields(game, ARENA)
    if 'pn' in game:
        row['pn'] = alias('Напарник', game['pn'], game.get('t', 0)) if game['pn'] else ''
    return row
