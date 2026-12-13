"""Ручное сравнение защитных характеристик для вкладки «Формулы»."""
from __future__ import annotations

import copy

from .game_formulas import compare_defenses, damage_mix, number

SECTIONS = {'defense': 'Защита и покупки', 'damage': 'Урон и крит', 'penetration': 'Пробивание',
            'haste': 'Ускорение умений', 'movement': 'Передвижение', 'restoration': 'Восстановление и ресурсы'}
STAT_NAMES = {'hp': 'Здоровье', 'armor': 'Броня', 'mr': 'Сопротивление магии'}


def default_formula_settings():
    return dict(section='defense', basis='raw', budget=1200.,
                stats=dict(hp=3000., armor=100., mr=30.),
                mix=dict(physical=60., magic=40., true=0.), calculators={})


def clean_settings(saved):
    default = default_formula_settings()
    if not isinstance(saved, dict):
        return default
    result = copy.deepcopy(default)
    for key, allowed in (('section', SECTIONS), ('basis', ('raw', 'received'))):
        if isinstance(saved.get(key), str) and saved[key] in allowed:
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


def manual_comparison(options):
    stats = dict(options['stats'])
    basis = options['basis']
    result = dict(mode='manual', stats=stats, basis=basis, budget=options['budget'], comparison=None)
    try:
        mix = damage_mix(*(options['mix'][key] for key in ('physical', 'magic', 'true')))
        data = compare_defenses(stats['hp'], stats['armor'], stats['mr'], mix, options['budget'], basis)
        comparison = {key: data[key] for key in ('baseline', 'mix', 'rows')}
        return dict(result, status='ready', mix=mix, comparison=comparison)
    except (ValueError, KeyError, TypeError) as error:
        return dict(result, status='invalid', reason=str(error))
