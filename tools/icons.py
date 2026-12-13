import json,os,io,base64,re
from PIL import Image
from site_http import public_bytes
V=open('dd/ver').read().strip()
Image.MAX_IMAGE_PIXELS = 4096 * 4096
os.makedirs('img',exist_ok=True)
games=json.load(open('games.json'))
champ=json.load(open('dd/champion.json'))['data']
lower={k.lower():k for k in champ}
def fetch(url,path):
  if not re.fullmatch(r'img/[a-zA-Z0-9_-]{1,80}\.png',path):
    raise ValueError('Неверное имя изображения')
  if not os.path.exists(path):
    try:
      raw=public_bytes(url)
      with Image.open(io.BytesIO(raw),formats=['PNG']) as source:
        if max(source.size)>4096:
          raise ValueError('Слишком большое изображение')
        source.verify()
      with open(path,'wb') as output:
        output.write(raw)
    except Exception as e:
      print('Изображение недоступно',type(e).__name__); return None
  return path
def enc(path,size):
  im=Image.open(path).convert('RGBA').resize((size,size),Image.Resampling.LANCZOS)
  b=io.BytesIO(); im.save(b,'WEBP',quality=80); return 'data:image/webp;base64,'+base64.b64encode(b.getvalue()).decode()
out={'c':{},'i':{},'s':{},'r':{},'names':{}}
if os.path.exists('icons.json'):
  out.update(json.load(open('icons.json')))
  for k in ('c','i','s','r','inames','snames','rnames'): out[k]={(int(x) if k!='c' and str(x).lstrip('-').isdigit() else x):v for x,v in out[k].items()}
champs={p['c'] for g in games for p in g['parts']}
for c in champs:
  if c in out['c']: continue
  k=lower.get(c.lower(),c)
  out['names'][c]=champ[k]['name'] if k in champ else c
  p=fetch(f'https://ddragon.leagueoflegends.com/cdn/{V}/img/champion/{k}.png',f'img/c_{k}.png')
  if p: out['c'][c]=enc(p,48)
items=json.load(open('dd/item.json'))['data']
iset={i for g in games for p in g['parts'] for i in p['items']+[b[0] for b in p.get('buys',[])] if i}
out.setdefault('inames',{})
for i in iset:
  if i in out['i']: continue
  p=fetch(f'https://ddragon.leagueoflegends.com/cdn/{V}/img/item/{i}.png',f'img/i_{i}.png')
  if p: out['i'][i]=enc(p,32)
  if str(i) in items: out['inames'][i]=items[str(i)]['name']
summ=json.load(open('dd/summoner.json'))['data']
skey={int(v['key']):v for v in summ.values()}
out.setdefault('snames',{})
for s in {s for g in games for m in g['me'] for s in m['sums']}:
  if s in skey:
    p=fetch(f'https://ddragon.leagueoflegends.com/cdn/{V}/img/spell/{skey[s]["id"]}.png',f'img/s_{s}.png')
    if p: out['s'][s]=enc(p,28); out['snames'][s]=skey[s]['name']
runes=json.load(open('dd/runes.json'))
perk={}
for st in runes:
  perk[st['id']]=st
  for sl in st['slots']:
    for r in sl['runes']: perk[r['id']]=r
out.setdefault('rnames',{})
for r in {x for g in games for m in g['me'] for x in (m['keystone'],m['sec'])}:
  if r in perk:
    p=fetch('https://ddragon.leagueoflegends.com/cdn/img/'+perk[r]['icon'],f'img/r_{r}.png')
    if p: out['r'][r]=enc(p,28); out['rnames'][r]=perk[r]['name']
p=fetch(f'https://ddragon.leagueoflegends.com/cdn/{V}/img/map/map11.png','img/map11.png')
if p:
  im=Image.open(p).convert('RGB').resize((420,420),Image.Resampling.LANCZOS); b=io.BytesIO(); im.save(b,'WEBP',quality=70)
  out['map']='data:image/webp;base64,'+base64.b64encode(b.getvalue()).decode()
for r in {x for g in games for m in g['me'] for x in m.get('perks',[])[:1]}:
  if r in perk and r not in out['r']:
    p=fetch('https://ddragon.leagueoflegends.com/cdn/img/'+perk[r]['icon'],f'img/r_{r}.png')
    if p: out['r'][r]=enc(p,28); out['rnames'][r]=perk[r]['name']
# эмблемы рангов как в клиенте (CommunityDragon), обрезаны по непрозрачной части
TIER={'IRON':'Железо','BRONZE':'Бронза','SILVER':'Серебро','GOLD':'Золото','PLATINUM':'Платина','EMERALD':'Изумруд','DIAMOND':'Алмаз','MASTER':'Мастер','GRANDMASTER':'Грандмастер','CHALLENGER':'Претендент'}
out.setdefault('emb',{})
for t,ru in TIER.items():
  if ru in out['emb']: continue
  p=fetch(f'https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-static-assets/global/default/images/ranked-emblem/emblem-{t.lower()}.png',f'img/emb_{t}.png')
  if not p: continue
  im=Image.open(p).convert('RGBA');im=im.crop(im.getbbox());w,h=im.size;S=max(w,h)
  sq=Image.new('RGBA',(S,S));sq.paste(im,((S-w)//2,(S-h)//2));sq=sq.resize((112,112),Image.Resampling.LANCZOS)
  b=io.BytesIO();sq.save(b,'WEBP',quality=85);out['emb'][ru]='data:image/webp;base64,'+base64.b64encode(b.getvalue()).decode()
json.dump(out,open('icons.json','w'),ensure_ascii=False,separators=(',',':'))
print(len(out['c']),len(out['i']),os.path.getsize('icons.json'))
