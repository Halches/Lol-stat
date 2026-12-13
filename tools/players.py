# PUUID шифруется под каждый ключ Riot, поэтому берём его по Riot ID при каждом запуске.
import re,urllib.parse
from site_http import riot_json
IDS={'halch':('Halch','9200'),'drv':('DrVoldemar','EUW')}
NAMES={'halch':'Halch#9200','drv':'DrVoldemar#EUW'}
def puuids(K):
  out={}
  for who,(n,t) in IDS.items():
    u=f'https://europe.api.riotgames.com/riot/account/v1/accounts/by-riot-id/{urllib.parse.quote(n)}/{t}'
    player=riot_json(u,K)['puuid']
    if not isinstance(player,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', player):
      raise ValueError('Некорректный идентификатор профиля')
    out[who]=player
  return out
