"""Journal presentation on top of the real profile/history model."""
from collections import defaultdict
from math import isfinite
import re

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from artwork import asset_path
from dashboard_charts import RANK_NAMES, rank_emblem
from home import set_portrait, summarize_matches
from palette import BG, FG, LINE, MUTED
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
        self.setMinimumHeight(184)
        contents=QVBoxLayout(self)
        contents.setContentsMargins(0,20,16,20)
        contents.setSpacing(8)
        self.title=label('Твой прогресс. Каждый день.','journalHeroTitle',wrap=True)
        self.subtitle=label('Твой профиль и последние игры','journalHeroCaption',wrap=True)
        self.action=button('К истории матчей',action,'journalPrimary')
        self.action.setAccessibleName('Основное действие журнала')
        contents.addWidget(self.title)
        contents.addWidget(self.subtitle)
        contents.addSpacing(8)
        contents.addWidget(self.action,alignment=Qt.AlignmentFlag.AlignLeft)

    def configure(self,page,loaded,can_review=True):
        values={
            'overview':('Твой прогресс. Каждый день.','Твой профиль и последние игры','К истории матчей'),
            'history':('Твоя игра. В деталях.',f'{loaded} матчей в загруженной истории','Открыть разбор'),
            'champions':('Твои чемпионы. Твой стиль.','Чемпионы из твоей истории','К истории матчей'),
            'overlays':('Всё важное. Во время игры.','Настройка рабочих игровых подсказок','Предпросмотр оверлея'),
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
            source=QRectF((self.art.width()-self.width()/scale)/2,0,self.width()/scale,self.height()/scale)
            painter.drawPixmap(QRectF(self.rect()),self.art,source)
            shade=QLinearGradient(0,0,self.width(),0)
            shade.setColorAt(0,QColor(BG));shade.setColorAt(.38,QColor(12,13,17,185))
            shade.setColorAt(1,QColor(12,13,17,10))
            painter.fillRect(self.rect(),shade)
        painter.setPen(QColor(LINE));painter.drawLine(0,self.height()-1,self.width(),self.height()-1)


class ProfileRail(QFrame):
    def __init__(self,artwork):
        super().__init__()
        self.setProperty('role','journalRail')
        self.artwork=artwork;self.data={};self.image_url='';self.initials='—'
        contents=QVBoxLayout(self);contents.setContentsMargins(0,6,0,8);contents.setSpacing(8)
        self.avatar=icon_label(76,'dashboardAvatar')
        contents.addWidget(self.avatar,alignment=Qt.AlignmentFlag.AlignHCenter)
        self.name=label('Профиль','journalProfileName',wrap=True)
        self.name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.tag=label('Подключитесь к LoL','dashboardMuted',wrap=True)
        self.tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        contents.addWidget(self.name);contents.addWidget(self.tag)
        self.queue=QComboBox();self.queue.setAccessibleName('Очередь ранга в профиле')
        self.queue.addItem('Solo/Duo','solo');self.queue.addItem('Flex','flex')
        contents.addWidget(self.queue)
        self.emblem=icon_label(104,'')
        contents.addWidget(self.emblem,alignment=Qt.AlignmentFlag.AlignHCenter)
        self.rank=label('Ранг недоступен','journalRankName',wrap=True)
        self.rank.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lp=label('—','dashboardMuted');self.lp.setAlignment(Qt.AlignmentFlag.AlignCenter)
        contents.addWidget(self.rank);contents.addWidget(self.lp)
        self.stats={}
        self.stats_body=QWidget()
        statistics=QVBoxLayout(self.stats_body);statistics.setContentsMargins(0,8,0,0);statistics.setSpacing(8)
        for key,title in (('games','Матчи'),('wins','Победы'),('losses','Поражения'),('kda','KDA'),('csPerMinute','CS / мин')):
            line=QHBoxLayout();line.addWidget(label(title,'journalStatLabel'),1)
            value=label('—','journalStatValue');line.addWidget(value);self.stats[key]=value
            statistics.addLayout(line)
        contents.addWidget(self.stats_body)
        self.queue.currentIndexChanged.connect(self.paint_rank)
        artwork.changed.connect(self.paint_art)

    def set_compact(self,compact):
        self.stats_body.setVisible(not compact)
        self.avatar.setFixedSize(56 if compact else 76,56 if compact else 76)
        self.emblem.setFixedSize(64 if compact else 104,64 if compact else 104)
        self.paint_art();self.paint_rank()

    def populate(self,data,summary=None):
        self.data=data
        profile=data.get('profile') or {}
        name,_,tag=(profile.get('riot') or '').partition('#')
        self.name.setText(name or 'Профиль')
        self.tag.setText(' · '.join(part for part in (f'#{tag}' if tag else '', 'EUW' if profile else '',
                          f"Ур. {profile['level']}" if type(profile.get('level')) is int else '') if part))
        self.initials=name[:2].upper() or '—'
        icon=profile.get('icon');patch=data.get('assetVersion')
        self.image_url=f'{DDRAGON}/cdn/{patch}/img/profileicon/{icon}.png' if type(icon) is int and patch else ''
        for key,value in self.stats.items():
            number_value=(summary or {}).get(key)
            value.setText(str(number_value) if key in ('games','wins','losses') and number_value is not None
                          else display(number_value,2 if key=='kda' else 1))
        self.paint_art();self.paint_rank()

    def paint_art(self):
        set_portrait(self.avatar,self.artwork.image(self.image_url),self.initials)

    def paint_rank(self):
        data=(self.data.get('ranks') or {}).get(self.queue.currentData()) or {}
        name=RANK_NAMES.get(data.get('tier'))
        self.rank.setText(' '.join(filter(None,(name,data.get('div')))) if name else
                          {'unranked':'Без ранга','provisional':'Калибровка'}.get(data.get('state'),'Ранг недоступен'))
        self.emblem.setVisible(bool(name));set_portrait(self.emblem,rank_emblem(data.get('tier')),'')
        self.lp.setText(f"{data['lp']} LP" if type(data.get('lp')) is int else '—')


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
        self.note.setText(f'По загруженной истории · {len(matches)} матчей · {len(rows)} чемпионов')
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
            frame=QFrame();frame.setProperty('role','dashboardPanel')
            layout=QHBoxLayout(frame);layout.setContentsMargins(16,12,16,12);layout.setSpacing(14)
            portrait=icon_label(52,'');layout.addWidget(portrait)
            names=QVBoxLayout();names.setSpacing(3)
            names.addWidget(label(str(row['name']),'captionStrong'))
            names.addWidget(label(f"KDA {display(row['kda'],2)} · {display(row['cs'])} CS/мин",'dashboardMuted'))
            layout.addLayout(names,1)
            rate=f"{display(row['winrate'])}% побед" if row['winrate'] is not None else 'Нет результатов'
            layout.addWidget(label(f"Матчи: {row['games']}\n{rate}",'captionStrong'))
            action=button('Матчи →',lambda _checked=False,key=row['champion']:self.open_champion(key),'dashboardReview')
            action.setAccessibleName(f"Матчи чемпиона {row['name']}")
            action.setProperty('automationId',f"champion_{row['champion'].lower()}_matches")
            layout.addWidget(action);self.list.addWidget(frame);self.entries.append((portrait,row))
        self.paint_art()

    def paint_art(self):
        for portrait,row in self.entries:
            patch=row.get('assetVersion')
            url=f"{DDRAGON}/cdn/{patch}/img/champion/{row['champion']}.png" if patch else ''
            set_portrait(portrait,self.artwork.image(url),str(row['name'])[:2])
