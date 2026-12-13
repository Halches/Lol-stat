"""Справочники, необходимые для обработки уже полученных матчей."""
import json
from pathlib import Path
import re

from site_http import public_bytes


def refresh():
    root = 'https://ddragon.leagueoflegends.com'
    version = json.loads(public_bytes(root + '/api/versions.json', 512 * 1024))[0]
    if not re.fullmatch(r'[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}', version):
        raise ValueError('Некорректный номер версии справочника')
    target = Path('dd')
    target.mkdir(exist_ok=True)
    for key in ('champion', 'item', 'summoner', 'runes'):
        name = 'runesReforged' if key == 'runes' else key
        raw = public_bytes(f'{root}/cdn/{version}/data/ru_RU/{name}.json')
        data = json.loads(raw)
        if not (isinstance(data, list) if key == 'runes' else isinstance(data.get('data'), dict)):
            raise ValueError('Некорректный формат справочника')
        (target / f'{key}.json').write_bytes(raw)
    (target / 'ver').write_text(version, encoding='utf-8')


if __name__ == '__main__':
    refresh()
