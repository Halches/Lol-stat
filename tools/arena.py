# Игры Арены (очередь 1700) за сезон: место, чемпион, напарник, счёт и урон. Копится в arena.json.
# Винрейты аугментов и предметов Арены Riot показывать запрещает, поэтому их не собираем.
import os,json,time,urllib.error,sys
from players import puuids
from site_data import public_arena
from site_http import match_id, retry_after, riot_json
K=os.environ.get('RIOT_API_KEY','').strip().strip('"')
SEASON=int(os.environ.get('SEASON_START','1767830400'))
B='https://europe.api.riotgames.com/lol/match/v5/matches/'
def get(url):
  for i in range(6):
    try:
      payload=riot_json(url,K)
      time.sleep(1.25); return payload
    except urllib.error.HTTPError as e:
      if e.code==429: time.sleep(retry_after(e)); continue
      if e.code==404: return None
      raise
  raise RuntimeError('Превышен лимит запросов')
out=[]
if os.path.exists('arena.json'):
  with open('arena.json', encoding='utf-8') as source:
    out=json.load(source)
have={(g['id'],g['who']) for g in out}
before=len(have)
pu=puuids(K)
ids=set()
for w,p in pu.items():
  st=0
  while True:
    l=get(B+f'by-puuid/{p}/ids?queue=1700&startTime={SEASON}&start={st}&count=100')
    if not isinstance(l,list): raise ValueError('Riot не вернул список матчей Арены')
    ids.update((match_id(mid),w) for mid in l); st+=100
    if len(l)<100: break
# Один запрос на общую игру. Место каждого профиля может появиться в разное время.
new=sorted({mid for mid,_ in ids-have})
print('arena new',len(new),file=sys.stderr)

mine={p:w for w,p in pu.items()}
for m in new:
  x=get(B+m)
  if not x or x.get('metadata',{}).get('matchId')!=m or x['info'].get('queueId')!=1700: continue
  i=x['info'];ps=i['participants']
  for p in ps:
    w=mine.get(p['puuid'])
    if not w or (m,w) in have: continue
    place=p.get('placement') or p.get('subteamPlacement')
    if type(place) is not int or place<=0: continue
    mate=next((q for q in ps if q['puuid']!=p['puuid'] and q.get('playerSubteamId')==p.get('playerSubteamId')),{})
    out.append({'id':m,'who':w,'t':i['gameStartTimestamp']//1000,'dur':round(i['gameDuration']/60,1),'c':p['championName'],
      'place':place,'k':p['kills'],'d':p['deaths'],'a':p['assists'],
      'dmg':p['totalDamageDealtToChampions'],'pc':mate.get('championName'),
      'pn':f"{mate.get('riotIdGameName','')}#{mate.get('riotIdTagline','')}" if mate else ''})
    have.add((m,w))
out.sort(key=lambda g:-g['t'])
with open('arena.json','w',encoding='utf-8') as output:
  json.dump([public_arena(game) for game in out],output,ensure_ascii=False,separators=(',',':'))
print('arena total',len(out),file=sys.stderr)

if os.environ.get('GITHUB_OUTPUT'):
  with open(os.environ['GITHUB_OUTPUT'],'a') as stream:
    print(f'arena={len(have)-before}', file=stream)
