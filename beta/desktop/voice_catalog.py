"""Finite Russian phrases: the game plays recordings, never synthesizes speech."""
from dataclasses import dataclass
from pathlib import Path
import sys


ROLES = {"TOP": "Верх", "JUNGLE": "Лес", "MIDDLE": "Центр", "BOTTOM": "Низ", "UTILITY": "Поддержка"}
LANES = ("TOP", "MIDDLE", "BOTTOM", "UTILITY")


@dataclass(frozen=True)
class Topic:
    key: str
    title: str
    description: str
    phrases: tuple
    roles: tuple = ()  # Empty means one common setting for every role.
    default: bool = True


TOPICS = (
    Topic("cs_norm", "Фарм ниже цели", "На 5-й, 10-й и 15-й минутах, если фарм ниже 85 % вашей цели.", ("cs",),
          ("TOP", "JUNGLE", "MIDDLE", "BOTTOM"), False),
    Topic("skills", "Свободное очко умения", "При повышении уровня, если осталось свободное очко.", ("skills",)),
    Topic("early_deaths", "Две ранние смерти", "Две смерти до четырнадцатой минуты.", ("early_deaths",)),
    Topic("hoard", "Накопленное золото", "От 2 000 золота после пятой минуты. Повтор через две минуты или позже.", ("hoard",)),
    Topic("enemy_item", "Предмет оппонента", "Оппонент с известной ролью закончил предмет.", ("enemy_item",), LANES),
    Topic("powerspike", "Собранный предмет", "Вы завершили предмет. Название предмета не озвучивается.", ("item",)),
    Topic("objectives", "Таймеры объектов", "За минуту и за 30 секунд до появления дракона, личинок, Герольда или Барона.",
          tuple(f"{obj}_{lead}" for obj in ("dragon", "elder", "grubs", "herald", "baron") for lead in (60, 30))),
    Topic("inhib", "Восстановление ингибитора", "За минуту до восстановления по событию уничтожения.", ("inhib",)),
    Topic("cannon", "Осадная волна", "Время появления на базе до 14-й минуты. Приход на линию не рассчитывается.",
          ("cannon",), ("TOP", "MIDDLE", "BOTTOM"), False),
)

PHRASES = {
    "sample": "Голосовой помощник готов. Дракон через тридцать секунд.",
    "cs": "Отстаёшь по фарму от выбранной цели.",
    "skills": "Очко умения.",
    "early_deaths": "Две ранние смерти.",
    "hoard": "Две тысячи золота или больше.",
    "enemy_item": "Оппонент собрал предмет.",
    "item": "Собран предмет.",
    "inhib": "Ингибитор восстановится через минуту.",
    "cannon": "Осадная волна скоро появится на базе.",
}
for _obj, _name in (("dragon", "Дракон"), ("elder", "Древний дракон"), ("grubs", "Личинки"),
                    ("herald", "Герольд"), ("baron", "Барон")):
    PHRASES[f"{_obj}_60"] = f"{_name} через минуту."
    PHRASES[f"{_obj}_30"] = f"{_name} через тридцать секунд."

# Настройки старых установок не расширяют разрешённый каталог.
MATCH_PHRASES = frozenset(phrase for topic in TOPICS for phrase in topic.phrases)
MATCH_TEXTS = frozenset(PHRASES[key] for key in MATCH_PHRASES)

VOICES = {
    "svetlana": {"name": "Светлана · женский", "engine": "edge", "speaker": "ru-RU-SvetlanaNeural", "extension": "mp3"},
    "ava": {"name": "Ава · женский", "engine": "edge", "speaker": "en-US-AvaMultilingualNeural", "extension": "mp3"},
    "emma": {"name": "Эмма · женский", "engine": "edge", "speaker": "en-US-EmmaMultilingualNeural", "extension": "mp3"},
    "andrew": {"name": "Эндрю · мужской", "engine": "edge", "speaker": "en-US-AndrewMultilingualNeural", "extension": "mp3"},
    "brian": {"name": "Брайан · мужской", "engine": "edge", "speaker": "en-US-BrianMultilingualNeural", "extension": "mp3"},
}


def asset_root():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "voice-pack"
    return Path(__file__).resolve().parent / "assets" / "voice-pack"


def setting_key(topic, role=""):
    return f"assistant/topics/{role or 'common'}/{topic}"
