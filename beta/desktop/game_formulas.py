"""Игровые формулы без Qt, сети и изменяемого глобального состояния."""
from __future__ import annotations

import math


def number(value, name='Значение', low=None, high=None):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e12:
        raise ValueError(f'{name}: нужно конечное число')
    if low is not None and value < low or high is not None and value > high:
        raise ValueError(f'{name}: значение вне допустимого диапазона')
    return float(value)


def percent(value, name='Процент'):
    return number(value, name, 0, 100) / 100


def resistance_multiplier(value):
    r = number(value, 'Сопротивление')
    return 100 / (100 + r) if r >= 0 else 2 - 100 / (100 - r)


def damage_mix(physical, magic, true):
    values = tuple(number(v, 'Доля урона', 0) for v in (physical, magic, true))
    total = sum(values)
    if not total:
        raise ValueError('Нужна ненулевая сумма долей урона')
    return tuple(v / total for v in values)


def effective_health(hp, armor, mr, mix):
    hp = number(hp, 'Максимальное здоровье', .001)
    p, m, t = damage_mix(*mix)
    return hp / (p * resistance_multiplier(armor) + m * resistance_multiplier(mr) + t)


def compare_defenses(hp, armor, mr, mix, budget=1200, basis='raw'):
    hp = number(hp, 'Максимальное здоровье', .001)
    armor, mr = number(armor, 'Броня'), number(mr, 'Сопротивление магии')
    budget = number(budget, 'Бюджет', 0, 100000)
    mix = damage_mix(*mix)
    if basis == 'received':
        # Возвращаем доли полученного урона к исходным при старых резистах.
        mix = damage_mix(mix[0] / resistance_multiplier(armor),
                         mix[1] / resistance_multiplier(mr), mix[2])
    elif basis != 'raw':
        raise ValueError('Неизвестный вид долей урона')
    baseline = effective_health(hp, armor, mr, mix)
    rows = []
    for key, amount, stats in (
        ('hp', budget * 150 / 400, (hp + budget * 150 / 400, armor, mr)),
        ('armor', budget * 15 / 300, (hp, armor + budget * 15 / 300, mr)),
        ('mr', budget * 20 / 400, (hp, armor, mr + budget * 20 / 400)),
    ):
        ehp = effective_health(*stats, mix)
        rows.append(dict(key=key, amount=amount, ehp=ehp, gain=(ehp - baseline) / baseline))
    best = max(row['gain'] for row in rows)
    return dict(baseline=baseline, rows=rows, mix=mix,
                winners=[row['key'] for row in rows if math.isclose(row['gain'], best, abs_tol=1e-9)])


def rebalance_mix(weights, index, value):
    values = tuple(number(v, 'Доля урона', 0) for v in weights)
    old = damage_mix(*values) if sum(values) else (0, 0, 0)
    value = number(value, 'Доля урона', 0, 100)
    other = [i for i in range(3) if i != index]
    total = sum(old[i] for i in other)
    result = [0., 0., 0.]
    result[index] = value
    for i in other:
        result[i] = (100 - value) * (old[i] / total if total else .5)
    return tuple(round(v, 8) for v in result)


def penetrated_resistance(resistance, flat_reduction=0, percent_reduction=0, percent_pen=0, flat_pen=0):
    r = number(resistance, 'Сопротивление') - number(flat_reduction, 'Снижение защиты', 0)
    reduction, penetration = percent(percent_reduction), percent(percent_pen)
    flat = number(flat_pen, 'Фиксированное пробивание', 0)
    if r > 0:
        r *= 1 - reduction
        r = max(0, r * (1 - penetration) - flat)
    return r


def attack_output(ad=200, ap=100, base=100, ad_ratio=.5, ap_ratio=.6, attack_speed=1,
                  crit_chance=50, crit_multiplier=2, armor=100, mr=50, damage_type='physical'):
    ad, ap, base = (number(v, n, 0) for v, n in ((ad, 'AD'), (ap, 'AP'), (base, 'Базовый урон')))
    raw_spell = base + ad * number(ad_ratio, 'Коэффициент AD', 0) + ap * number(ap_ratio, 'Коэффициент AP', 0)
    multipliers = {'physical': resistance_multiplier(armor), 'magic': resistance_multiplier(mr), 'true': 1}
    if damage_type not in multipliers:
        raise ValueError('Неизвестный тип урона')
    normal = ad * multipliers['physical']
    attack = normal * (1 + percent(crit_chance) * (number(crit_multiplier, 'Множитель крита', 1) - 1))
    return dict(normal=normal, attack=attack, dps=attack * number(attack_speed, 'Скорость атаки', 0),
                raw_spell=raw_spell, spell=raw_spell * multipliers[damage_type])


def haste_output(base, haste, special=0):
    base = number(base, 'Базовая перезарядка', .001)
    total = min(500, number(haste, 'Ускорение', 0) + number(special, 'Специализированное ускорение', 0))
    cooldown = base / (1 + total / 100)
    return dict(cooldown=cooldown, reduction=1 - cooldown / base, casts_per_minute=60 / cooldown, total=total)


def movement_output(base=345, flat=0, bonus=0, multiplier=0, slow=0, slow_resist=0):
    raw = max(0, (number(base, 'Базовая скорость', 0) + number(flat, 'Фиксированная скорость')) *
              (1 + number(bonus, 'Процентная скорость', -100) / 100) *
              (1 + number(multiplier, 'Особый множитель', -100) / 100) *
              (1 - percent(slow) * (1 - percent(slow_resist))))
    if raw < 220:
        speed = 110 + raw * .5
    elif raw <= 415:
        speed = raw
    elif raw <= 490:
        speed = raw * .8 + 83
    else:
        speed = raw * .5 + 230
    return dict(raw=raw, speed=speed)


def restoration_output(base_regen=10, regen_bonus=0, flat_regen=0, seconds=10, damage=300,
                       lifesteal=0, omnivamp=0, heal=200, shield=200, power=0, wounds=0,
                       aoe_nonchamp=False):
    received = 1 - percent(wounds)
    strength = 1 + number(power, 'Сила лечения и щитов', 0) / 100
    regen = (number(base_regen, 'Базовый реген', 0) * (1 + number(regen_bonus, 'Бонус регена', 0) / 100)
             + number(flat_regen, 'Фиксированный реген', 0)) * number(seconds, 'Время', 0) / 5
    damage = number(damage, 'Урон после защиты', 0)
    return dict(regen=regen * received,
                life=damage * number(lifesteal, 'Вампиризм', 0) / 100 * received,
                omni=damage * number(omnivamp, 'Омнивампиризм', 0) / 100 * received * (1 / 3 if aoe_nonchamp else 1),
                heal=number(heal, 'Лечение', 0) * strength * received,
                shield=number(shield, 'Щит', 0) * strength)
