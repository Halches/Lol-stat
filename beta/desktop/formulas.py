"""Интерактивные формулы и защитная рекомендация для действующего Qt-клиента."""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QDoubleSpinBox,
                               QStackedWidget, QLabel, QComboBox, QSizePolicy)
from . import game_formulas as f
from .defense_advice import SECTIONS, STAT_NAMES
from .formula_widgets import Page, Panel, Label, Button, row, combo, check
from .formula_charts import FormulaChart, fmt


def icon_label(app, text, icon):
    label = Label(text, 10)
    return row(app.icons.label('stat', icon, app.fs(22)), label) if icon else label


class ParameterGrid(QWidget):
    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.items, self.columns = [], 0

    def add(self, label, control):
        item = row(label, control)
        item.layout().setStretch(0, 1)
        item.setMinimumWidth(0)
        control.setMaximumWidth(150)
        self.items.append(item)
        self.arrange()

    def arrange(self):
        columns = 2 if self.width() >= 720 else 1
        if columns == self.columns and self.grid.count() == len(self.items):
            return
        self.columns = columns
        while self.grid.count():
            self.grid.takeAt(0)
        for i, item in enumerate(self.items):
            self.grid.addWidget(item, i // columns, i % columns)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1 if columns == 2 else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()


def spin(value, low=0, high=100000, step=1, digits=1):
    control = QDoubleSpinBox()
    control.setRange(low, high)
    control.setDecimals(digits)
    control.setSingleStep(step)
    control.setValue(value)
    control.setKeyboardTracking(False)
    control.setMinimumHeight(34)
    return control


def refresh_number(field, value, automatic=False, missing=False):
    # Игровой снимок не должен прерывать ввод до Enter / потери фокуса.
    if not automatic and (field.hasFocus() or field.lineEdit().hasFocus()):
        return
    with QSignalBlocker(field):
        field.setSpecialValueText('—' if missing else '')
        field.setValue(field.minimum() if missing else value)


def source_link(title, page):
    label = QLabel(f'<a href="https://wiki.leagueoflegends.com/en-us/{page}">{title} · League of Legends Wiki</a>')
    label.setOpenExternalLinks(True)
    label.setWordWrap(True)
    return label


def flexible_combo(options, value, changed):
    control = combo(options, value, changed)
    control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    control.setMinimumContentsLength(10)
    control.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    control.setMinimumWidth(0)
    return control


class FormulaStack(QStackedWidget):
    def __init__(self):
        super().__init__()
        self.currentChanged.connect(lambda _: self.updateGeometry())

    def sizeHint(self):
        widget = self.currentWidget()
        return widget.sizeHint() if widget else super().sizeHint()

    def minimumSizeHint(self):
        widget = self.currentWidget()
        return widget.minimumSizeHint() if widget else super().minimumSizeHint()


class DefenseSummary(Panel):
    def __init__(self, app, compact=False):
        super().__init__(padding=10)
        self.app, self.compact, self.snapshot = app, compact, None
        self.box.addWidget(Label('Защитная покупка', 16, 'gold', serif=True))
        self.winner = Label('', 13, 'good', bold=True)
        self.detail, self.source = Label('', 10), Label('', 9, 'mute')
        self.box.addWidget(self.winner)
        self.box.addWidget(self.detail)
        self.chart = FormulaChart()
        if not compact:
            self.box.addWidget(self.chart)
        self.box.addWidget(self.source)
        if compact:
            self.box.addWidget(Button('Открыть формулы', app.open_formulas))
        self.refresh()

    def refresh(self):
        self.snapshot = snap = self.app.defense_advisor.snapshot()
        self.source.setText(snap['source'])
        comparison = snap['comparison']
        if comparison is None:
            self.winner.setText(snap['reason'])
            self.detail.setText('Ручной калькулятор доступен во вкладке «Формулы».')
            self.chart.set_bars([])
            return
        rows = comparison['rows']
        names = ' / '.join(STAT_NAMES[key] for key in comparison['winners'])
        best = max(item['gain'] for item in rows)
        self.winner.setText(f'{names} · +{fmt(best * 100)}% живучести' if len(comparison['winners']) == 1
                            else f'Равноценные варианты: {names} · +{fmt(best * 100)}%')
        self.chart.set_bars([(STAT_NAMES[item['key']], item['gain'] * 100) for item in rows], '% живучести')
        budget = self.app.defense_advisor.options['budget']
        if self.compact:
            self.detail.setText(f'На {fmt(budget, 0)} золота · ' + ' · '.join(
                f"{STAT_NAMES[item['key']]} +{fmt(item['gain'] * 100)}%" for item in rows))
        else:
            self.detail.setText(f'Равная стоимость: {fmt(budget, 0)} золота · ' + ' · '.join(
                f"+{fmt(item['amount'])} {STAT_NAMES[item['key']]}" for item in rows))


class DefenseControls(Panel):
    def __init__(self, app):
        super().__init__()
        self.app = app
        opts = app.defense_advisor.options
        self.auto_stats = check('Статы из текущей игры', opts['auto_stats'], self.change_modes)
        self.auto_damage = check('Автооценка состава урона', opts['auto_damage'], self.change_modes)
        self.box.addWidget(self.auto_stats)
        self.box.addWidget(self.auto_damage)
        grid = ParameterGrid()
        self.fields, self.shares = {}, {}
        for key in STAT_NAMES:
            control = spin(opts['stats'][key], 1 if key == 'hp' else -1000, 100000 if key == 'hp' else 10000)
            self.fields[key] = control
            grid.add(icon_label(app, STAT_NAMES[key], key), control)
            control.valueChanged.connect(lambda value, key=key: self.change_stat(key, value))
        self.budget = spin(opts['budget'], 0, 100000, 100, 0)
        self.budget.valueChanged.connect(self.change_budget)
        grid.add(Label('Бюджет, золота', 10), self.budget)
        self.box.addWidget(grid)
        self.gold = Button('Взять доступное золото', self.use_gold)
        self.box.addWidget(self.gold)
        self.box.addWidget(Label('Состав урона, %', 13, 'gold'))
        shares = ParameterGrid()
        for key, title, icon in [('physical', 'Физический', 'ad'), ('magic', 'Магический', 'ap'), ('true', 'Истинный', 'adaptive')]:
            control = spin(opts['mix'][key], 0, 100)
            self.shares[key] = control
            shares.add(icon_label(app, title, icon), control)
            control.valueChanged.connect(lambda value, key=key: self.change_share(key, value))
        self.box.addWidget(shares)
        self.basis = flexible_combo({'raw': 'Доли исходного урона · до защиты', 'received': 'Доли полученного урона · после защиты'},
                           opts['basis'], self.change_basis)
        self.box.addWidget(self.basis)
        self.status = Label('', 10, 'mute')
        self.box.addWidget(self.status)
        self.refresh()

    def changed(self):
        self.app.s.save()
        self.app.refresh_defense()

    def change_modes(self, *args):
        self.app.defense_advisor.options.update(auto_stats=self.auto_stats.isChecked(), auto_damage=self.auto_damage.isChecked())
        self.changed()

    def change_stat(self, key, value):
        self.app.defense_advisor.options['stats'][key] = value
        self.changed()

    def change_budget(self, value):
        self.app.defense_advisor.options['budget'] = value
        self.changed()

    def change_share(self, key, value):
        opts = self.app.defense_advisor.options
        keys = ('physical', 'magic', 'true')
        values = f.rebalance_mix(tuple(opts['mix'][k] for k in keys), keys.index(key), value)
        opts['mix'] = dict(zip(keys, values))
        self.changed()

    def change_basis(self, value):
        self.app.defense_advisor.options['basis'] = value
        self.changed()

    def use_gold(self):
        gold = self.app.defense_advisor.gold
        if gold is not None:
            self.budget.setValue(gold)

    def refresh(self):
        opts = self.app.defense_advisor.options
        snap = self.app.defense_advisor.snapshot()
        values = snap['stats'] or opts['stats']
        for key, field in self.fields.items():
            refresh_number(field, values[key], opts['auto_stats'], opts['auto_stats'] and snap['stats'] is None)
            field.setEnabled(not opts['auto_stats'])
        values = dict(zip(('physical', 'magic', 'true'), (v * 100 for v in snap['mix']))) if snap['mix'] is not None else opts['mix']
        for key, field in self.shares.items():
            refresh_number(field, values[key], opts['auto_damage'], opts['auto_damage'] and snap['mix'] is None)
            field.setEnabled(not opts['auto_damage'])
        self.basis.setEnabled(not opts['auto_damage'])
        with QSignalBlocker(self.basis):
            self.basis.setCurrentIndex(self.basis.findData(snap['basis']))
        self.gold.setEnabled(self.app.defense_advisor.gold is not None and not self.app.defense_advisor.stale)
        refresh_number(self.budget, opts['budget'])
        self.status.setText((('Статы из игры · максимальное здоровье' if snap['stats'] else 'Статы из игры пока недоступны') if opts['auto_stats'] else 'Ручные характеристики') +
                            ' · ' + ('Исходные доли — приближённая оценка' if opts['auto_damage'] else 'Доли введены вручную'))


# Ключ, подпись, начальное значение, минимум, максимум, шаг, игровая иконка.
FIELDS = {
    'damage': [('ad', 'Сила атаки · AD', 200, 0, 3000, 10, 'ad'), ('ap', 'Сила умений · AP', 100, 0, 4000, 10, 'ap'),
               ('base', 'Базовый урон умения', 100, 0, 10000, 10, 'adaptive'), ('ad_ratio', 'Коэффициент AD', .5, 0, 20, .05, 'ad'),
               ('ap_ratio', 'Коэффициент AP', .6, 0, 20, .05, 'ap'), ('attack_speed', 'Атак в секунду', 1, 0, 30, .1, 'attack_speed'),
               ('crit_chance', 'Шанс крита, %', 50, 0, 100, 5, 'crit'), ('crit_multiplier', 'Множитель крита', 2, 1, 10, .1, 'crit'),
               ('armor', 'Броня цели', 100, -1000, 10000, 10, 'armor'), ('mr', 'MR цели', 50, -1000, 10000, 10, 'mr')],
    'penetration': [('resistance', 'Сопротивление цели', 100, -1000, 10000, 10, 'armor'),
                    ('flat_reduction', 'Фиксированное снижение', 0, 0, 1000, 5, 'penetration'),
                    ('percent_reduction', 'Процентное снижение, %', 0, 0, 100, 5, 'penetration'),
                    ('percent_pen', 'Процентное пробивание, %', 40, 0, 100, 5, 'penetration'),
                    ('flat_pen', 'Фиксированное пробивание', 20, 0, 1000, 5, 'penetration'),
                    ('damage', 'Исходный урон', 1000, 0, 100000, 100, 'ad')],
    'haste': [('base', 'Базовая перезарядка, с', 10, .1, 1000, 1, 'haste'), ('haste', 'Общее ускорение · AH', 50, 0, 500, 10, 'haste'),
              ('special', 'Ускорение выбранной группы', 0, 0, 500, 10, 'haste')],
    'movement': [('base', 'Базовая скорость', 345, 0, 1000, 5, 'movement'), ('flat', 'Фиксированная прибавка', 45, 0, 1000, 5, 'movement'),
                 ('bonus', 'Складываемый бонус, %', 0, 0, 1000, 5, 'movement'), ('multiplier', 'Особый множитель, %', 0, 0, 1000, 5, 'movement'),
                 ('slow', 'Замедление, %', 0, 0, 100, 5, 'movement'), ('slow_resist', 'Сопротивление замедлению, %', 0, 0, 100, 5, 'tenacity')],
    'restoration': [('base_regen', 'Базовая регенерация за 5 с', 10, 0, 1000, 1, 'regen'), ('regen_bonus', 'Бонус базовой регенерации, %', 100, 0, 2000, 10, 'regen'),
                    ('flat_regen', 'Фиксированная регенерация / 5 с', 0, 0, 1000, 1, 'regen'), ('seconds', 'Время восстановления, с', 10, 0, 600, 5, 'haste'),
                    ('damage', 'Нанесённый урон после защиты', 300, 0, 100000, 50, 'ad'), ('lifesteal', 'Вампиризм, %', 10, 0, 200, 5, 'lifesteal'),
                    ('omnivamp', 'Омнивампиризм, %', 10, 0, 200, 5, 'lifesteal'), ('heal', 'Базовое лечение', 200, 0, 100000, 50, 'hp'),
                    ('shield', 'Базовый щит', 200, 0, 100000, 50, 'heal_power'), ('power', 'Сила лечения и щитов, %', 20, 0, 300, 5, 'heal_power'),
                    ('wounds', 'Ослабление лечения, %', 0, 0, 100, 5, 'hp')],
}

NOTES = {
    'damage': ('Обычные автоатаки наносят физический урон; тип урона умения выбирается отдельно от коэффициентов AD/AP. '
               'Среднее по многим атакам, без on-hit и особых механик чемпиона. Стандартный крит ×2, обычный предел AS 3,003; '
               'значения выше подходят для исключений.', 'Critical_strike_chance'),
    'penetration': ('Порядок: фиксированное снижение → процентное снижение → процентное пробивание → фиксированное пробивание. '
                    'Броня и MR используют одинаковую формулу. 1 смертоносности = 1 фиксированного пробивания брони. '
                    'Пробивание не уводит сопротивление ниже нуля; снижение может.', 'Armor_penetration'),
    'haste': ('Общее ускорение складывается с ускорением базовых умений либо ультимейта для выбранной группы. '
              'Суммарный предел 500. Время применения, расход маны и статические перезарядки здесь не учитываются. '
              'Ускорение предметов и заклинаний призывателя считается отдельно по той же формуле.', 'Haste'),
    'movement': ('Бонусы складываются внутри своей группы; отдельные особые усиления перемножаются. '
                 'Сопротивление замедлению уменьшает его силу. Пороги применяются к расчётной скорости: 415–490 на 80%, выше 490 на 50%; '
                 'ниже 220 действует нижнее сглаживание. Контроль и перемещения умениями не моделируются.', 'Movement_speed'),
    'restoration': ('Вампиризм применяется только к подходящему урону атак/помеченных эффектов. Омнивампиризм — к подходящему урону разных типов. '
                    'Сила лечения не усиливает регенерацию и вампиризм; ослабление лечения не уменьшает щиты. '
                    'Для AoE, питомцев и периодического урона по миньонам/монстрам эффективность омнивампиризма — треть. '
                    'Стойкость уменьшает длительность большинства видов контроля, сопротивление замедлению — силу замедления. '
                    'Мана и энергия ограничивают применения; энергия обычно восстанавливается по 10/с. '
                    'Дальность автоатаки измеряется между краями игровых хитбоксов.', 'Vamp'),
}


class FormulaCalculator(Panel):
    def __init__(self, app, kind):
        super().__init__()
        self.app, self.formula_kind, self.fields = app, kind, {}
        self.box.addWidget(Label(SECTIONS[kind], 17, 'gold', serif=True))
        saved = app.s['formulas']['calculators'].get(kind)
        self.saved = saved if isinstance(saved, dict) else {}
        app.s['formulas']['calculators'][kind] = self.saved
        grid = ParameterGrid()
        for key, title, default, low, high, step, icon in FIELDS[kind]:
            try:
                value = f.number(self.saved.get(key, default), title, low, high)
            except ValueError:
                value = default
            field = spin(value, low, high, step, 2 if 'ratio' in key or 'multiplier' in key else 1)
            self.fields[key] = field
            grid.add(icon_label(app, title, icon), field)
            field.valueChanged.connect(self.changed)
        self.box.addWidget(grid)
        if kind == 'damage':
            self.damage_type = flexible_combo({'physical': 'Умение: физический урон', 'magic': 'Умение: магический урон', 'true': 'Умение: истинный урон'},
                                     self.saved.get('damage_type', 'physical'), lambda _: self.changed())
            self.box.addWidget(self.damage_type)
        if kind == 'restoration':
            self.aoe = check('AoE по миньонам / монстрам',
                             self.saved.get('aoe_nonchamp') is True, lambda _: self.changed())
            self.box.addWidget(self.aoe)
        self.result = Label('', 14, 'good', bold=True)
        self.expression = Label('', 11)
        self.box.addWidget(self.result)
        self.box.addWidget(self.expression)
        self.chart = FormulaChart()
        self.box.addWidget(self.chart)
        if kind == 'damage':
            self.dps_chart = FormulaChart()
            self.box.addWidget(self.dps_chart)
        note, source = NOTES[kind]
        self.box.addWidget(Label(note, 10, 'mute'))
        self.box.addWidget(source_link('Формула и исключения', source))
        self.calculate()

    def values(self):
        values = {key: field.value() for key, field in self.fields.items()}
        if self.formula_kind == 'damage':
            values['damage_type'] = self.damage_type.currentData()
        if self.formula_kind == 'restoration':
            values['aoe_nonchamp'] = self.aoe.isChecked()
        return values

    def changed(self, *args):
        self.saved.update(self.values())
        self.app.s.save()
        self.calculate()

    def calculate(self):
        values, kind = self.values(), self.formula_kind
        if kind == 'damage':
            out = f.attack_output(**values)
            self.result.setText(f"Средняя атака: {fmt(out['attack'])} · DPS: {fmt(out['dps'])} · умение: {fmt(out['spell'])}")
            self.expression.setText('Средняя атака = AD × [1 + шанс крита × (множитель − 1)] × f(броня).\n'
                                    f"f(броня) = {fmt(f.resistance_multiplier(values['armor']), 4)}; при R ≥ 0: 100/(100+R), иначе 2−100/(100−R).\n"
                                    'Умение = (база + AD × коэффициент AD + AP × коэффициент AP) × множитель защиты.\n'
                                    f"Исходный урон умения: {fmt(out['raw_spell'])}; DPS = {fmt(out['attack'])} × {fmt(values['attack_speed'])}.")
            xs = [i * max(400, values['ad'] * 1.5) / 40 for i in range(41)]
            series = [(title, [(x, f.attack_output(**dict(values, ad=x))[key]) for x in xs])
                      for key, title in [('normal', 'Обычная атака'), ('attack', 'Средняя атака'), ('spell', 'Умение')]]
            self.chart.set_curves(series, 'Сила атаки · AD', 'Урон после защиты', values['ad'])
            speeds = [i * max(3.003, values['attack_speed'] * 1.5) / 40 for i in range(41)]
            self.dps_chart.set_curves([('Урон в секунду', [(x, f.attack_output(**dict(values, attack_speed=x))['dps']) for x in speeds])],
                                      'Скорость атаки, атак/с', 'Урон в секунду · DPS', values['attack_speed'])
        elif kind == 'penetration':
            args = {key: value for key, value in values.items() if key != 'damage'}
            resistance = f.penetrated_resistance(**args)
            damage = values['damage'] * f.resistance_multiplier(resistance)
            self.result.setText(f'Сопротивление для расчёта: {fmt(resistance)} · полученный урон: {fmt(damage)}')
            self.expression.setText(f"Сначала снижение, затем пробивание. Урон = {fmt(values['damage'])} × {fmt(f.resistance_multiplier(resistance), 4)} = {fmt(damage)}.")
            xs = [i * max(100, values['flat_pen'] * 1.5, max(0, values['resistance'])) / 40 for i in range(41)]
            self.chart.set_curves([('Полученный урон', [(x, values['damage'] * f.resistance_multiplier(f.penetrated_resistance(**dict(args, flat_pen=x)))) for x in xs])],
                                  'Фиксированное пробивание', 'Урон после защиты', values['flat_pen'])
        elif kind == 'haste':
            out = f.haste_output(**values)
            self.result.setText(f"Перезарядка: {fmt(out['cooldown'], 2)} с · сокращение: {fmt(out['reduction'] * 100)}% · {fmt(out['casts_per_minute'])} применений/мин")
            self.expression.setText(f"CD = {fmt(values['base'])} / (1 + {fmt(out['total'])}/100) = {fmt(out['cooldown'], 2)} с")
            xs = [i * max(200, values['haste']) / 40 for i in range(41)]
            self.chart.set_curves([('Перезарядка', [(x, f.haste_output(values['base'], x, values['special'])['cooldown']) for x in xs])],
                                  'Общее ускорение · AH', 'Перезарядка, с', values['haste'])
        elif kind == 'movement':
            out = f.movement_output(**values)
            self.result.setText(f"Итоговая скорость: {fmt(out['speed'])} · до мягких ограничений: {fmt(out['raw'])}")
            self.expression.setText('Расчётная MS = (база + фикс. бонус) × (1 + бонус/100) × (1 + особый множитель/100)\n'
                                    '× [1 − замедление × (1 − сопротивление замедлению)]. Затем пороги 220 / 415 / 490.')
            xs = [i * max(800, out['raw'] * 1.5) / 40 for i in range(41)]
            self.chart.set_curves([('Итоговая скорость', [(x, f.movement_output(x)['speed']) for x in xs])],
                                  'Расчётная скорость до ограничений', 'Скорость, ед./с', out['raw'])
        else:
            out = f.restoration_output(**values)
            names = {'regen': 'Регенерация', 'life': 'Вампиризм', 'omni': 'Омнивампиризм', 'heal': 'Лечение', 'shield': 'Щит'}
            self.result.setText(' · '.join(f'{names[key]}: {fmt(value)}' for key, value in out.items()))
            self.expression.setText('Реген = [базовый × (1 + бонус/100) + фиксированный] × время/5.\n'
                                    'Вампиризм = урон после защиты × процент. Лечение/щит = база × (1 + сила/100).\n'
                                    'Ослабление лечения применяется к восстановлению HP; щит не уменьшается.')
            self.chart.set_bars([(names[key], value) for key, value in out.items()], 'HP')


class FormulasPage(Page):
    def __init__(self, app, **state):
        super().__init__(app)
        self.title('Формулы и характеристики')
        self.note('Меняй параметры: результат, подстановка и график пересчитываются вместе. Иконки взяты из игровых ресурсов.')
        self.section = flexible_combo(SECTIONS, app.s['formulas']['section'], self.select_section)
        self.box.addWidget(self.section)
        self.stack = FormulaStack()
        self.box.addWidget(self.stack)
        defense = Panel(kind=None, padding=0)
        self.controls = DefenseControls(app)
        self.summary = DefenseSummary(app)
        self.expression = Label('', 11)
        defense.box.addWidget(self.controls)
        defense.box.addWidget(self.summary)
        defense.box.addWidget(self.expression)
        defense.box.addWidget(Label('Сравнение характеристик на равную стоимость, без пассивных эффектов предметов и рецептов. '
                                   'Цены: 150 HP / 400 золота; 15 брони / 300; 20 MR / 400. Дробные прибавки — теоретическая ценность статов. '
                                   'Лечение, щиты, пробивание врагов и урон в процентах от HP в этой рекомендации не моделируются.', 10, 'mute'))
        defense.box.addWidget(source_link('Смешанное эффективное здоровье', 'Health'))
        defense.chart = self.summary.chart
        self.sections = {'defense': defense}
        self.stack.addWidget(defense)
        for key in FIELDS:
            calculator = FormulaCalculator(app, key)
            self.sections[key] = calculator
            self.stack.addWidget(calculator)
        self.select_section(app.s['formulas']['section'], save=False)
        self.refresh_live()

    def view_state(self):
        return {}

    def select_section(self, key, save=True):
        if not hasattr(self, 'sections') or key not in self.sections:
            return
        self.stack.setCurrentWidget(self.sections[key])
        self.app.s['formulas']['section'] = key
        if save:
            self.app.s.save()

    def refresh_live(self):
        self.controls.refresh()
        self.summary.refresh()
        snap = self.summary.snapshot
        comparison = snap['comparison']
        if comparison is None:
            self.expression.setText('EHP = HP / [p × f(броня) + m × f(MR) + t]. Нужны характеристики и доли урона.')
            return
        p, m, t = comparison['mix']
        stats = snap['stats']
        a, mr = f.resistance_multiplier(stats['armor']), f.resistance_multiplier(stats['mr'])
        self.expression.setText(('Полученные доли сначала возвращаются к исходному составу.\n' if snap['basis'] == 'received' else '') +
            f"EHP = {fmt(stats['hp'])} / ({fmt(p, 3)} × {fmt(a, 3)} + {fmt(m, 3)} × {fmt(mr, 3)} + {fmt(t, 3)}) = {fmt(comparison['baseline'])}.\n"
            'Прирост = EHP после покупки / EHP до покупки − 1. f(R) = 100/(100+R) при R ≥ 0; иначе 2−100/(100−R).')
