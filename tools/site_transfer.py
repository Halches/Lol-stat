"""Передача между заданиями только известных файлов. Не копируем рабочий кеш."""
import argparse
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

from fetch import QUEUES
from site_data import public_arena, public_game
from site_http import match_id

QUEUE = {'tools/seen.json', 'tools/pending_matches.json'}
RESULTS = QUEUE | {f'tools/{name}.json' for name in ('games', 'arena', 'mastery', 'lp_history', 'ranks')}
CATALOGS = {f'tools/dd/{name}' for name in ('ver', 'champion.json', 'item.json', 'runes.json', 'summoner.json')}
SITE = RESULTS | {'index.html', 'data/summary.json', 'tools/icons.json', 'tools/lola.json', 'beta/data.json'}


def read(root, name):
    path = root / name
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError('Недоступный или слишком большой файл')
    raw = path.read_bytes()
    if b'RGAPI-' in raw or b'"puuid"' in raw or b'"riotIdGameName"' in raw or b'"riotIdTagline"' in raw:
        raise ValueError('В выгрузку попали служебные данные')
    return json.loads(raw) if name.endswith('.json') else raw


def files(root, mode, stage):
    queues = {name: read(root, name) for name in QUEUE}
    for ids in queues.values():
        if not isinstance(ids, list) or len(set(map(match_id, ids))) != len(ids):
            raise ValueError('Неверная очередь матчей')
    if mode == 'queue':
        return QUEUE
    games = read(root, 'tools/games.json')
    arena = read(root, 'tools/arena.json')
    ids = {match_id(g['id']) for g in games}
    if (len(ids) != len(games) or any(g != public_game(g) or g['q'] not in QUEUES
            or type(g['win100']) is not bool or not g['me'] or not g['parts'] or g['dur'] < 10
            or not all(type(m.get('win')) is bool for m in g['me']) for g in games)):
        raise ValueError('Архив игр не прошёл проверку')
    if any(g != public_arena(g) or not match_id(g['id']) or type(g['place']) is not int or g['place'] <= 0
           for g in arena):
        raise ValueError('Архив Арены не прошёл проверку')
    if stage == 'input':
        return RESULTS | CATALOGS
    if {g['id'] for g in read(root, 'data/summary.json')} != ids:
        raise ValueError('Не совпадают списки матчей')
    data = read(root, 'beta/data.json')
    if set(data['match_details']) != ids:
        raise ValueError('Не совпадает архив приложения')
    for game in games:
        rows = data['match_details'][game['id']]['rows']
        if [p['name'] for p in rows] != [p['n'] for p in game['parts']]:
            raise ValueError('Ошибочные псевдонимы в архиве')
    if any(g != public_arena(g) for rows in data['arena'].values() for g in rows):
        raise ValueError('Ошибочные псевдонимы Арены')
    return SITE | {f'data/d-{i}.json' for i in range((len(games) + 49) // 50)}


def ensure_history(root, source):
    for name, key in (('tools/games.json', lambda row: row['id']),
                      ('tools/arena.json', lambda row: (row['id'], row['who']))):
        before = {key(row) for row in read(root, name)}
        after = {key(row) for row in read(source, name)}
        if not before.issubset(after):
            raise ValueError('В новой сборке отсутствуют сохранённые игры')


def verify_page(root, names):
    # Повторная сборка доверенным шаблоном из исходного коммита без сети.
    with tempfile.TemporaryDirectory() as temp:
        subprocess.run([sys.executable, 'build.py', '--offline'], cwd=root / 'tools',
                       check=True, env={**os.environ, 'OUT': temp})
        for name in names:
            if name.startswith('data/') or name == 'index.html':
                if (Path(temp) / name).read_bytes() != (root / name).read_bytes():
                    raise ValueError('Результат не совпадает с автономной сборкой')


def transfer(root, folder, mode, stage, restore=False):
    source, dest = (folder, root) if restore else (root, folder)
    if restore:
        for path in folder.rglob('*'):
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                raise ValueError('Недопустимый тип файла')
    names = files(source, mode, stage)
    if restore:
        actual = {p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()}
        if actual != names:
            raise ValueError('Неожиданный состав выгрузки')
        if mode == 'full':
            ensure_history(root, source)
    for name in sorted(names):
        src, dst = source / name, dest / name
        if src.resolve() != source.resolve() / name or dst.resolve() != dest.resolve() / name:
            raise ValueError('Вместо файла указана ссылка')
        read(source, name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    if restore and stage == 'output':
        if mode == 'full':
            verify_page(root, names)
        subprocess.run(['git', 'add', '--', *sorted(names)], cwd=root, check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('mode', choices=('full', 'queue'))
    parser.add_argument('stage', choices=('input', 'output'))
    parser.add_argument('--restore', action='store_true')
    args = parser.parse_args()
    try:
        transfer(Path.cwd(), args.folder, args.mode, args.stage, args.restore)
    except Exception as error:
        sys.exit('Проверка выгрузки не пройдена. ' + type(error).__name__)
