"""Состояние советника: живые характеристики отдельно от ручных предположений."""
from __future__ import annotations

import copy

from .game_formulas import compare_defenses, damage_mix, number

SECTIONS = {'defense': 'Защита и покупки', 'damage': 'Урон и крит', 'penetration': 'Пробивание',
            'haste': 'Ускорение умений', 'movement': 'Передвижение', 'restoration': 'Восстановление и ресурсы'}
STAT_NAMES = {'hp': 'Здоровье', 'armor': 'Броня', 'mr': 'Сопротивление магии'}


def default_formula_settings():
    return dict(section='defense', auto_stats=True, auto_damage=True, basis='raw', budget=1200.,
                stats=dict(hp=3000., armor=100., mr=30.),
                mix=dict(physical=60., magic=40., true=0.), calculators={})


def clean_settings(saved):
    default = default_formula_settings()
    if not isinstance(saved, dict):
        return default
    result = copy.deepcopy(default)
    for key in ('auto_stats', 'auto_damage'):
        if type(saved.get(key)) is bool:
            result[key] = saved[key]
    for key, allowed in (('section', SECTIONS), ('basis', ('raw', 'received'))):
        if saved.get(key) in allowed:
            result[key] = saved[key]
    for group, key, low, high in [('stats', 'hp', 1, 100000), ('stats', 'armor', -1000, 10000),
                                  ('stats', 'mr', -1000, 10000),
                                  *[('mix', key, 0, 100) for key in ('physical', 'magic', 'true')]]:
        try:
            result[group][key] = number((saved.get(group) or {}).get(key), key, low, high)
        except (ValueError, AttributeError):
            pass
    try:
        result['budget'] = number(saved.get('budget'), 'Бюджет', 0, 100000)
    except ValueError:
        pass
    if isinstance(saved.get('calculators'), dict):
        result['calculators'] = copy.deepcopy(saved['calculators'])
    return result


class DefenseAdvisor:
    def __init__(self, app):
        self.app = app
        app.s['formulas'] = clean_settings(app.s.get('formulas'))
        self.clear()

    @property
    def options(self):
        return self.app.s['formulas']

    def clear(self):
        self.live_stats = self.estimated_mix = self.gold = None
        self.coverage = (0, 0)
        self.stale = False
        self.profile_stale = False
        self.profile_legacy = False
        self.has_game = False
        self.stats_reason = 'Нет текущей игры · включи ручной ввод для расчёта'

    def mark_stale(self):
        self.stale = True

    def observe(self, game):
        self.has_game, self.stale = True, False
        self.live_stats = self.estimated_mix = None
        self.profile_stale = False
        self.profile_legacy = False
        raw = game.raw if isinstance(game.raw, dict) else {}
        ap = raw.get('activePlayer')
        ap = ap if isinstance(ap, dict) else {}
        try:
            self.gold = number(ap.get('currentGold'), 'Золото', 0)
        except ValueError:
            self.gold = None
        try:
            if not game.me:
                raise ValueError('Ожидаю подтверждение активного игрока')
            stats = ap.get('championStats') or {}
            if not isinstance(stats, dict):
                raise ValueError('Характеристики игрока пока недоступны')
            self.live_stats = dict(hp=number(stats.get('maxHealth'), 'Максимальное HP', 1),
                                   armor=number(stats.get('armor'), 'Броня'),
                                   mr=number(stats.get('magicResist'), 'Сопротивление магии'))
            self.stats_reason = ''
        except ValueError as error:
            self.stats_reason = str(error)
        profiles = []
        enemies = game.enemies if game.me else []
        for player in enemies:
            # Для иных режимов загрузчик не гарантирует профиль типов урона.
            if not game.sr:
                continue
            champion = player.get('c')
            role = player.get('pos') or self.app.data.role_of_champ(champion) or 'ALL'
            if not champion or not role:
                continue
            try:
                build = self.app.lola_build(champion, role) or {}
                profile = build.get('dmg')
                if not isinstance(profile, dict):
                    continue
                mix = damage_mix(profile.get('ad'), profile.get('ap'), profile.get('true', 0))
                verified = build.get('damage_schema') == 1
                # Прежний парсер превращал пропущенные компоненты в нули.
                # Без подтверждения источника такие нули неоднозначны.
                if not verified and (mix[0] == 0 or mix[1] == 0):
                    continue
                profiles.append(mix)
                self.profile_legacy |= not verified
                self.profile_stale |= bool(build.get('stale'))
            except (ValueError, TypeError, AttributeError, OSError):
                continue
        self.coverage = len(profiles), len(enemies)
        if profiles:
            self.estimated_mix = damage_mix(*(sum(p[i] for p in profiles) for i in range(3)))

    def snapshot(self):
        opts = self.options
        stats = self.live_stats if opts['auto_stats'] else dict(opts['stats'])
        mix = self.estimated_mix if opts['auto_damage'] else None
        source = 'Доли введены вручную'
        basis = 'raw' if opts['auto_damage'] else opts['basis']
        if opts['auto_damage']:
            known, total = self.coverage
            source = (f'Оценка Lolalytics · {known} из {total} врагов · равный вклад чемпионов; '
                      'статистика других матчей, не замер этой игры')
            if self.profile_stale:
                source += ' · сохранённый кеш устарел'
            if self.profile_legacy:
                source += ' · старый кеш: полнота типов урона не подтверждена'
        result = dict(status='waiting', reason='', stats=stats, mix=mix, basis=basis,
                      source=source, coverage=self.coverage, comparison=None)
        if self.stale and (opts['auto_stats'] or opts['auto_damage']):
            return dict(result, status='stale', reason='Связь с игрой потеряна · автоматический совет приостановлен')
        if not stats:
            return dict(result, reason=self.stats_reason)
        if opts['auto_damage'] and mix is None:
            return dict(result, reason='Профили урона врагов пока недоступны · доли можно задать вручную')
        try:
            if not opts['auto_damage']:
                mix = damage_mix(*(opts['mix'][key] for key in ('physical', 'magic', 'true')))
            comparison = compare_defenses(stats['hp'], stats['armor'], stats['mr'], mix,
                                          opts['budget'], basis)
            return dict(result, status='ready', mix=mix, comparison=comparison)
        except (ValueError, KeyError, TypeError) as error:
            return dict(result, status='invalid', reason=str(error))
