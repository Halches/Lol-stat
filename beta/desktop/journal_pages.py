"""Journal presentation on top of the real profile/history model."""
from collections import defaultdict
from math import isfinite
import re

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QBoxLayout, QComboBox, QFrame, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from artwork import asset_path
from dashboard_charts import RANK_NAMES, ResultBar, rank_emblem
from home import MiniTrend, ProfileName, set_portrait, summarize_matches
from navigation import navigation_icon
from palette import BG, LINE
from widgets import button, icon_label, label
from worker import DDRAGON


def number(value):
    return type(value) in (int,float) and isfinite(value) and value >= 0


def display(value, digits=1):
    return (f'{value:.{digits}f}'.replace('.',',') if number(value) else '—')


def champion_rows(matches):
    groups=defaultdict(list)
    for row in matches:
        key=row.get('portrait')
        if isinstance(key,str) and re.fullmatch(r'[A-Za-z0-9]+',key):
            groups[key].append(row)
    result=[]
    for key,rows in groups.items():
        summary=summarize_matches(rows,'all',available=True)
        result.append(dict(champion=key,name=rows[0].get('champion') or key,
                           games=summary['games'],wins=summary['wins'],losses=summary['losses'],
                           resultGames=summary['resultGames'],winrate=summary['winrate'],kda=summary['kda'],
                           cs=summary['csPerMinute'],assetVersion=rows[0].get('assetVersion')))
    return sorted(result,key=lambda row:(-row['games'],str(row['name']).casefold()))


class JournalBanner(QWidget):
    def __init__(self, action):
        super().__init__()
        self.setProperty('role','journalBanner')
        self.art=QPixmap(str(asset_path('journal/rift-banner-blue.png')))
        self.contents = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.contents.setContentsMargins(0, 10, 16, 12)
        self.contents.setSpacing(12)
        headings = QVBoxLayout()
        headings.setSpacing(2)
        self.title=label('Твой прогресс. Каждый день.','journalHeroTitle',wrap=True)
        self.subtitle=label('Твой профиль и последние игры','journalHeroCaption',wrap=True)
        self.action=button('К истории матчей',action,'journalPrimary')
        self.action.setAccessibleName('Основное действие журнала')
        headings.addWidget(self.title)
        headings.addWidget(self.subtitle)
        self.contents.addLayout(headings, 1)
        self.contents.addWidget(self.action, alignment=Qt.AlignmentFlag.AlignLeft)

    def reflow(self, width):
        self.contents.setDirection(QBoxLayout.Direction.TopToBottom if width < 720
                                   else QBoxLayout.Direction.LeftToRight)

    def configure(self,page,loaded,can_review=True):
        values={
            'overview':('Твой прогресс. Каждый день.','Твой профиль и последние игры','К истории матчей'),
            'history':('Твоя игра. В деталях.',f'Загружено матчей: {loaded}','Открыть разбор'),
            'champions':('Чемпионы','Статистика матчей, мастерство и синергия','К истории матчей'),
            'tiers':('Тир-лист','Рейтинг чемпионов по режимам','Мои чемпионы'),
            'overlays':('Оверлеи','Выберите, что показывать в матче. На карточках — примеры.','Предпросмотр оверлея'),
        }
        self.setVisible(page in values)
        if page not in values:
            return
        title,subtitle,action=values[page]
        self.title.setText(title);self.subtitle.setText(subtitle);self.action.setText(action)
        self.action.setAccessibleName(action)
        self.action.setEnabled(page!='history' or can_review)

    def paintEvent(self,event):
        painter=QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(),QColor(BG))
        if not self.art.isNull():
            scale=max(self.width()/self.art.width(),self.height()/self.art.height())
            source=QRectF((self.art.width()-self.width()/scale)/2,
                          (self.art.height()-self.height()/scale)*.38,self.width()/scale,self.height()/scale)
            painter.drawPixmap(QRectF(self.rect()),self.art,source)
            shade=QLinearGradient(0,0,self.width(),0)
            shade.setColorAt(0,QColor(BG));shade.setColorAt(.38,QColor(12,13,17,185))
            shade.setColorAt(1,QColor(12,13,17,10))
            painter.fillRect(self.rect(),shade)
        painter.setPen(QColor(LINE));painter.drawLine(0,self.height()-1,self.width(),self.height()-1)


class ProfileRail(QFrame):
    def __init__(self, artwork):
        super().__init__()
        self.setProperty('role', 'journalRail')
        self.artwork, self.data = artwork, {}
        self.image_url, self.initials = '', '—'
        self.compact = None
        contents = QVBoxLayout(self)
        contents.setContentsMargins(0, 0, 0, 0)
        contents.setSpacing(8)

        self.avatar = icon_label(64, 'dashboardAvatar')
        self.name = ProfileName('journalProfileName')
        self.tag = label('Подключитесь к LoL', 'dashboardMuted', wrap=True)
        for widget in (self.avatar, self.name, self.tag):
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            contents.addWidget(widget)
        contents.setAlignment(self.avatar, Qt.AlignmentFlag.AlignHCenter)

        self.queue = QComboBox()
        self.queue.setProperty('role', 'dashboardQueue')
        self.queue.setAccessibleName('Очередь ранга в профиле')
        self.queue.addItem('Solo/Duo', 'solo')
        self.queue.addItem('Flex', 'flex')
        contents.addWidget(self.queue)
        self.rank_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.rank_layout.setSpacing(2)
        self.emblem = icon_label(88, '')
        self.rank_layout.addWidget(self.emblem, alignment=Qt.AlignmentFlag.AlignCenter)
        rank_details = QVBoxLayout()
        rank_details.setSpacing(2)
        self.rank = label('Ранг недоступен', 'journalRankName', wrap=True)
        self.lp = label('—', 'dashboardMuted')
        for widget in (self.rank, self.lp):
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            rank_details.addWidget(widget)
        self.rank_layout.addLayout(rank_details, 1)
        contents.addLayout(self.rank_layout)

        self.stats_body = QFrame()
        self.stats_body.setProperty('role', 'railStats')
        statistics = QVBoxLayout(self.stats_body)
        statistics.setContentsMargins(12, 10, 12, 12)
        statistics.setSpacing(6)
        self.sample = label('', 'dashboardMuted', wrap=True)
        statistics.addWidget(self.sample)
        results = QHBoxLayout()
        self.rate = label('—', 'dashboardPercent')
        self.results = ResultBar(8)
        results.addWidget(self.rate)
        results.addWidget(self.results, 1)
        statistics.addLayout(results)
        counts = QHBoxLayout()
        self.wins = label('', 'journalWins', wrap=True)
        self.losses = label('', 'journalLosses', wrap=True)
        self.losses.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        counts.addWidget(self.wins)
        counts.addStretch()
        counts.addWidget(self.losses)
        statistics.addLayout(counts)
        self.unknown = label('', 'journalStatLabel', wrap=True)
        statistics.addWidget(self.unknown)
        divider = QWidget()
        divider.setProperty('role', 'dashboardDivider')
        divider.setFixedHeight(1)
        statistics.addWidget(divider)
        self.stats, self.trends = {}, {}
        metrics = QGridLayout()
        metrics.setVerticalSpacing(4)
        metrics.setHorizontalSpacing(8)
        for index, (key, title) in enumerate((('kda', 'KDA'), ('csPerMinute', 'CS / мин'))):
            value = self.stats[key] = label('—', 'journalStatValue')
            trend = self.trends[key] = MiniTrend(key)
            trend.setAccessibleName(title + ' по матчам')
            trend.setFixedHeight(26)
            metrics.addWidget(label(title, 'journalStatLabel'), index, 0)
            metrics.addWidget(trend, index, 1)
            metrics.addWidget(value, index, 2, Qt.AlignmentFlag.AlignRight)
        metrics.setColumnStretch(1, 1)
        statistics.addLayout(metrics)
        contents.addWidget(self.stats_body)
        self.empty = label('', 'dashboardMuted', wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        contents.addWidget(self.empty)
        self.queue.currentIndexChanged.connect(self.paint_rank)
        artwork.changed.connect(self.paint_art)

    def set_compact(self, compact):
        if compact == self.compact:
            return
        self.compact = compact
        self.layout().setSpacing(5 if compact else 8)
        avatar, emblem = (44, 52) if compact else (64, 88)
        self.avatar.setFixedSize(avatar, avatar)
        self.emblem.setFixedSize(emblem, emblem)
        self.rank_layout.setDirection(QBoxLayout.Direction.LeftToRight if compact
                                      else QBoxLayout.Direction.TopToBottom)
        self.paint_art()
        self.paint_rank()

    def populate(self, data, summary=None):
        self.data = data
        profile = data.get('profile') or {}
        name, _, tag = (profile.get('riot') or '').partition('#')
        self.name.setText(name or 'Профиль')
        details = [f'#{tag}' if tag else '', 'EUW' if profile else '',
                   f"Ур. {profile['level']}" if type(profile.get('level')) is int else '']
        self.tag.setText(' · '.join(filter(None, details)) or 'Подключитесь к LoL')
        self.initials = name[:2].upper() or '—'
        icon, patch = profile.get('icon'), data.get('assetVersion')
        self.image_url = f'{DDRAGON}/cdn/{patch}/img/profileicon/{icon}.png' if type(icon) is int and patch else ''
        self.paint_art()
        self.paint_rank()
        games = summary['games'] if summary else 0
        self.stats_body.setVisible(bool(games))
        self.empty.setVisible(not games)
        if not games:
            self.empty.setText('В истории пока нет матчей.' if summary else 'Статистика появится после загрузки матчей.')
            return
        self.sample.setText(f"Все режимы  ·  {games} {game_word(games)}")
        self.sample.setToolTip('Все загруженные матчи профиля')
        rate = summary['winrate']
        self.rate.setText((f'{rate:.1f}'.rstrip('0').rstrip('.').replace('.', ',') + '%') if rate is not None else '—')
        self.rate.setAccessibleName('Доля побед ' + self.rate.text())
        self.results.set_results(summary['wins'], summary['losses'])
        self.wins.setText(f"Победы  {summary['wins']}")
        self.losses.setText(f"Поражения  {summary['losses']}")
        missing = games - summary['resultGames']
        self.unknown.setText(f'Без результата: {missing}')
        self.unknown.setVisible(bool(missing))
        for key, value in self.stats.items():
            value.setText(display(summary[key], 2 if key == 'kda' else 1))
            values = summary['trends'][key]
            self.trends[key].set_data(values)
            self.trends[key].setToolTip(f"Последние матчи ({len(values)}), слева направо")

    def paint_art(self):
        set_portrait(self.avatar, self.artwork.image(self.image_url), self.initials)

    def paint_rank(self):
        data = (self.data.get('ranks') or {}).get(self.queue.currentData()) or {}
        name = RANK_NAMES.get(data.get('tier'))
        self.rank.setText(' '.join(filter(None, (name, data.get('div')))) if name else
                          {'unranked': 'Без ранга', 'provisional': 'Калибровка'}.get(data.get('state'), 'Ранг недоступен'))
        self.emblem.setVisible(bool(name))
        set_portrait(self.emblem, rank_emblem(data.get('tier')), '')
        self.lp.setVisible(type(data.get('lp')) is int)
        if type(data.get('lp')) is int:
            self.lp.setText(f"{data['lp']} LP")


def game_word(count):
    if 11 <= count % 100 <= 14:
        return 'матчей'
    return {1: 'матч', 2: 'матча', 3: 'матча', 4: 'матча'}.get(count % 10, 'матчей')


class ChampionsPage(QWidget):
    def __init__(self,artwork,open_champion):
        super().__init__()
        self.artwork=artwork;self.open_champion=open_champion;self.rows=[];self.entries=[]
        contents=QVBoxLayout(self);contents.setContentsMargins(0,0,0,0);contents.setSpacing(8)
        self.note=label('По загруженной истории профиля','dashboardMuted',wrap=True);contents.addWidget(self.note)
        self.list=QVBoxLayout();self.list.setSpacing(8);contents.addLayout(self.list)
        self.empty=label('Чемпионы появятся после загрузки истории.','dashboardMuted',wrap=True)
        contents.addWidget(self.empty);contents.addStretch()
        artwork.changed.connect(self.paint_art)

    def populate(self,matches,available=False):
        rows=champion_rows(matches)
        self.empty.setText('В загруженной истории пока нет чемпионов.' if available else
                           'Чемпионы появятся после загрузки истории.')
        self.empty.setVisible(not rows)
        self.note.setText(f'Загружено матчей: {len(matches)}   ·   Чемпионов: {len(rows)}')
        if rows==self.rows:
            return
        self.rows=rows
        while self.list.count():
            widget=self.list.takeAt(0).widget()
            if widget:
                for control in widget.findChildren(QWidget):control.setProperty('automationRetired',True)
                widget.hide();widget.deleteLater()
        self.entries=[]
        for row in rows:
            frame = QFrame()
            frame.setProperty('role', 'dashboardPanel')
            layout = QGridLayout(frame)
            layout.setContentsMargins(16, 12, 16, 12)
            layout.setHorizontalSpacing(16)
            layout.setVerticalSpacing(8)
            portrait = icon_label(52, 'dashboardAvatar')
            portrait.setContentsMargins(2, 2, 2, 2)
            layout.addWidget(portrait, 0, 0)
            names = QVBoxLayout()
            names.setSpacing(3)
            names.addWidget(label(str(row['name']), 'dashboardMatchName', wrap=True))
            names.addWidget(label(f"{row['games']} {game_word(row['games'])}", 'dashboardMuted'))
            layout.addLayout(names, 0, 1)
            layout.setColumnStretch(1, 4)

            comparison = QWidget()
            columns = QHBoxLayout(comparison)
            columns.setContentsMargins(0, 0, 0, 0)
            columns.setSpacing(16)
            for title, value in (('KDA', display(row['kda'], 2)), ('CS / мин', display(row['cs']))):
                metric = QVBoxLayout()
                metric.setSpacing(2)
                metric.addWidget(label(title, 'dashboardMuted'))
                metric.addWidget(label(value, 'journalStatValue'))
                columns.addLayout(metric, 1)
            score = QVBoxLayout()
            score.setSpacing(6)
            summary = QHBoxLayout()
            rate = display(row['winrate']) + '% побед' if row['resultGames'] else 'Нет результатов'
            summary.addWidget(label(rate, 'journalStatValue', wrap=True))
            summary.addStretch()
            if row['resultGames']:
                summary.addWidget(label(f"{row['wins']} В  ·  {row['losses']} П", 'dashboardMuted'))
            score.addLayout(summary)
            bar = ResultBar(8)
            bar.set_results(row['wins'], row['losses'])
            score.addWidget(bar)
            columns.addLayout(score, 3)
            action = button('Матчи', lambda _checked=False, key=row['champion']: self.open_champion(key),
                            'dashboardReview')
            action.setIcon(navigation_icon('expand'))
            action.setAccessibleName(f"Матчи чемпиона {row['name']}")
            action.setProperty('automationId', f"champion_{row['champion'].lower()}_matches")
            layout.addWidget(action, 0, 3)
            self.list.addWidget(frame)
            self.entries.append((portrait, row, comparison, layout))
        self.arrange_rows(self.width() < 760)
        self.paint_art()

    def arrange_rows(self, compact):
        self.compact = compact
        for _, _, comparison, layout in self.entries:
            layout.removeWidget(comparison)
            layout.setColumnStretch(2, 0 if compact else 7)
            if compact:
                layout.addWidget(comparison, 1, 0, 1, 4)
            else:
                layout.addWidget(comparison, 0, 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if (self.width() < 760) != getattr(self, 'compact', None):
            self.arrange_rows(self.width() < 760)

    def paint_art(self):
        for portrait, row, _, _ in self.entries:
            patch=row.get('assetVersion')
            url=f"{DDRAGON}/cdn/{patch}/img/champion/{row['champion']}.png" if patch else ''
            set_portrait(portrait,self.artwork.image(url),str(row['name'])[:2])
