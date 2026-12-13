import argparse
import datetime
import json
import os
from pathlib import Path
import urllib.request

from fetch import QUEUES
from players import NAMES, puuids


def read_json(path):
    with open(path, encoding='utf-8') as source:
        return json.load(source)


def write_json(value, path, **options):
    with open(path, 'w', encoding='utf-8') as output:
        json.dump(value, output, **options)


def refresh():
    key = os.environ.get('RIOT_API_KEY', '').strip().strip('"')
    try:
        accounts = puuids(key)
    except Exception as error:
        print('Не удалось получить аккаунты', type(error).__name__)
        accounts = {}

    def get(endpoint):
        request = urllib.request.Request('https://euw1.api.riotgames.com/lol/' + endpoint,
                                         headers={'X-Riot-Token': key, 'User-Agent': 'curl/8'})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    tiers = {'IRON': 'Железо', 'BRONZE': 'Бронза', 'SILVER': 'Серебро', 'GOLD': 'Золото',
             'PLATINUM': 'Платина', 'EMERALD': 'Изумруд', 'DIAMOND': 'Алмаз', 'MASTER': 'Мастер',
             'GRANDMASTER': 'Грандмастер', 'CHALLENGER': 'Претендент'}
    ranks, snapshots = [], []
    try:
        if not accounts:
            raise RuntimeError('Нет аккаунтов')
        for who, player in accounts.items():
            entries = get(f'league/v4/entries/by-puuid/{player}')
            queues = []
            for entry in sorted(entries, key=lambda e: e['queueType'] != 'RANKED_SOLO_5x5'):
                if entry['queueType'] not in ('RANKED_SOLO_5x5', 'RANKED_FLEX_SR'):
                    continue
                solo = entry['queueType'] == 'RANKED_SOLO_5x5'
                tier, division, points = entry['tier'], entry['rank'], entry['leaguePoints']
                wins, losses = entry['wins'], entry['losses']
                snapshots.append(dict(who=NAMES[who].split('#')[0], q='solo' if solo else 'flex',
                                      tier=tier, div=division, lp=points, w=wins, l=losses))
                queues.append(dict(t='Соло' if solo else 'Флекс',
                                   r=f"{tiers.get(tier, tier)} {division} · {points} LP",
                                   wl=f"{wins}–{losses} ({round(wins / (wins + losses) * 100)}%)"))
            ranks.append(dict(name=NAMES[who], q=queues))
        write_json(ranks, 'ranks.json', ensure_ascii=False)
    except Exception as error:
        print('Беру сохранённые ранги', type(error).__name__)
        ranks = read_json('ranks.json') if os.path.exists('ranks.json') else []
        snapshots = []

    mastery = {}
    try:
        if not accounts:
            raise RuntimeError('Нет аккаунтов')
        champions = read_json('dd/champion.json')['data']
        idmap = {int(v['key']): v['id'] for v in champions.values()}
        for who, player in accounts.items():
            entries = get(f'champion-mastery/v4/champion-masteries/by-puuid/{player}')
            mastery[who] = [[idmap.get(x['championId'], str(x['championId'])), x['championLevel'],
                             x['championPoints'], x['lastPlayTime']] for x in entries]
        write_json(mastery, 'mastery.json', separators=(',', ':'))
    except Exception as error:
        print('Беру сохранённое мастерство', type(error).__name__)
        mastery = read_json('mastery.json') if os.path.exists('mastery.json') else {}

    msk = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3)))
    lp = read_json('lp_history.json') if os.path.exists('lp_history.json') else []
    for row in snapshots:
        last = next((h for h in reversed(lp) if h['who'] == row['who'] and h['q'] == row['q']), None)
        if not last or any(last[k] != row[k] for k in ('tier', 'div', 'lp', 'w', 'l')):
            lp.append({'t': int(msk.timestamp() * 1000), **row})
    write_json(lp, 'lp_history.json', ensure_ascii=False, separators=(',', ':'))
    dd = Path('dd/ver').read_text(encoding='utf-8').strip()
    return ranks, mastery, lp, dd, msk.strftime('%d.%m %H:%M') + ' МСК'


def saved():
    # При изменении шаблона сохраняем время фактического обновления статистики.
    html = Path('../index.html').read_text(encoding='utf-8')
    previous, _ = json.JSONDecoder().raw_decode(html.split('const META=', 1)[1])
    ranks = read_json('ranks.json') if os.path.exists('ranks.json') else []
    mastery = read_json('mastery.json') if os.path.exists('mastery.json') else {}
    lp = read_json('lp_history.json') if os.path.exists('lp_history.json') else []
    return ranks, mastery, lp, previous['dd'], previous['updated']


parser = argparse.ArgumentParser()
parser.add_argument('--offline', action='store_true', help='Использовать сохранённую статистику без обращений к сети')
args = parser.parse_args()
ranks, mastery, lp, dd, updated = saved() if args.offline else refresh()

# Публикуем только записи с итогом матча. Исходные архивы не изменяем.
games = [g for g in read_json('games.json')
         if isinstance(g, dict) and type(g.get('q')) is int and g['q'] in QUEUES
         and type(g.get('win100')) is bool and type(g.get('dur')) in (int, float) and g['dur'] >= 10
         and g.get('parts') and g.get('me') and all(type(m.get('win')) is bool for m in g['me'])]
arena = read_json('arena.json') if os.path.exists('arena.json') else []
arena = [g for g in arena if isinstance(g, dict) and type(g.get('place')) is int and g['place'] > 0]
patch = games[0]['ver'] if games else '—'
meta=dict(ranks=ranks,updated=updated,patch=patch,dd=dd,lp=lp,mastery=mastery,lola=read_json('lola.json') if os.path.exists('lola.json') else {},
  arena=arena)
OUT=os.environ.get('OUT','..')
data = Path(OUT) / 'data'
data.mkdir(exist_ok=True, parents=True)
(data / 'live.json').unlink(missing_ok=True)
LITE=('c','n','t','team','pos','me','share','tr')
DET=('parts','gd','xd','kev','obev','obj','ppos','kall','win100')
CH=50
summary=[];chunks={}
for i,g in enumerate(games):
  ck=(len(games)-1-i)//CH
  summary.append({**{k:v for k,v in g.items() if k not in DET},'ck':ck,'parts':[{k:p.get(k) for k in LITE} for p in g['parts']]})
  chunks.setdefault(ck,[]).append({'id':g['id'],**{k:g[k] for k in DET if k in g}})
write_json(summary,f'{OUT}/data/summary.json',ensure_ascii=False,separators=(',',':'))
for ck,arr in chunks.items(): write_json(arr,f'{OUT}/data/d-{ck}.json',ensure_ascii=False,separators=(',',':'))
for file in data.glob('d-*.json'):
    if file.stem[2:].isdigit() and int(file.stem[2:]) not in chunks:
        file.unlink()
meta['n']=len(games);meta['chunks']=len(chunks)
with open('template.html', encoding='utf-8') as template, open('icons.json', encoding='utf-8') as icons:
 h=template.read().replace('/*ICONS*/',icons.read()).replace('/*META*/',json.dumps(meta,ensure_ascii=False))
page='<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"></head><body>'+h+'</body></html>'
with open(f'{OUT}/index.html', 'w', encoding='utf-8') as output:
 output.write(page)
print('index',os.path.getsize(f'{OUT}/index.html'),'summary',os.path.getsize(f'{OUT}/data/summary.json'),'chunks',len(chunks))
