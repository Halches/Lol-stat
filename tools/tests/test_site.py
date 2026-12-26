"""Статическая публикация сайта проверяется без сети и игровых профилей."""
from contextlib import chdir
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent
with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
    import fetch
    import players


def completed(mid):
    return dict(id=mid, q=420, ver='16.1', dur=25, win100=False, gd=[0, -10],
                me=[dict(who='test', win=False)], parts=[dict(c='Sett', team=100)])


class SiteTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Нужен Node.js для проверки обработчиков страницы')
    def test_role_coach_uses_season_and_keeps_normal_chat_separate(self):
        # Исполняем скрипт шаблона с локальными заглушками DOM, загрузки и тренера.
        page = (TOOLS / 'template.html').read_text(encoding='utf-8')
        code = page.split('<script>', 1)[1].split('</script>', 1)[0]
        code = code.replace('/*META*/', '{}').replace('/*ICONS*/', '{names:{Darius:"Дариус",Lux:"Люкс",Ashe:"Эш"},c:{}}')
        setup = """
const assert=require('node:assert/strict'), elements={}, window={}, addEventListener=()=>{};
const fetch=()=>new Promise(()=>{});
const document={
  documentElement:{dataset:{}}, addEventListener, querySelectorAll:()=>[],
  getElementById(id){
    if(id==='dask'&&!elements.dout.innerHTML.includes('id="dask"'))return null;
    return elements[id]??={value:'',dataset:{},addEventListener,classList:{toggle(){}},querySelectorAll:()=>[]};
  }
};
"""
        scenario = """
(async()=>{
  const calls=[];
  SAMPLE_STATE='on';
  SAMPLE=async input=>{calls.push(input);return {text:'ответ-'+calls.length}};
  const game=(c,pos,enemy,win,who='test')=>({
    id:'SecretMatch',q:win?420:440,qn:win?'Соло':'Флекс',start:1,parts:[{team:200,c:'Darius',n:'SecretOpponent'}],
    me:[{who,c,pos,win,opp:{c:enemy},team:100,diffs:{},k:2,d:1,a:3}]
  });
  NAME.test='SecretName';POOL.test='Тест';
  Object.assign(st,{who:'test',queue:'420',res:'win',n:10});
  GAMES=[...Array.from({length:10},()=>game('Chat','MIDDLE','Lux',true)),
    game('SeasonA','TOP','Darius',false),game('SeasonB','TOP','Darius',true),
    game('OtherLaneEnemy','TOP','Lux',false),game('OtherPlayer','TOP','Darius',true,'other')];
  CUR=rows();
  await ask('первый вопрос');
  assert.match(calls[0],/10 последних игр/);
  $('askq').value='черновик';
  const select=value=>{drole='TOP';$('denemy').value=value;roleHistory();return $('dask')};
  await select('Дариус').onclick();
  const prompt=calls[1];
  assert.equal(typeof prompt,'string');
  assert.match(prompt,/Топ.*Дариус.*за сезон — 2/);
  assert.match(prompt,/Итог: 1–1/);
  assert.match(prompt,/SeasonA/);assert.match(prompt,/SeasonB/);
  assert.doesNotMatch(prompt,/OtherLaneEnemy|OtherPlayer|Chat|последних игр|первый вопрос/);
  assert.equal($('askq').value,'черновик');
  assert.equal(select('неизвестный'),null);
  assert.equal(select('Эш'),null);
  await select('').onclick();
  assert.match(calls[2],/за сезон — 3/);
  assert.match(calls[2],/OtherLaneEnemy/);
  assert.doesNotMatch(calls[2],/OtherPlayer|Chat/);
  drole='JUNGLE';roleHistory();assert.equal($('dask'),null);
  st.who='duo';roleHistory();assert.equal($('dask'),null);st.who='test';
  await ask('второй вопрос');
  assert.equal(calls.length,4);
  assert.equal(calls[3].length,3);
  assert.match(calls[3][0].content,/10 последних игр/);
  assert.match(calls[3][0].content,/первый вопрос/);
  assert.equal(calls[3][1].content,'ответ-1');
  assert.equal(calls[3][2].content,'второй вопрос');
  assert.doesNotMatch(JSON.stringify(calls[3]),/Season|OtherLaneEnemy|за сезон —/);
  assert.doesNotMatch(JSON.stringify(calls),/SecretMatch|SecretName|SecretOpponent/);
  const ordinary='Кавычки " <метка> & пробелы';
  assert.equal(JSON.parse(tipJson(ordinary)),ordinary);
  assert.doesNotMatch(tipJson(ordinary),/[<>&]/);
  assert.doesNotMatch(md(ordinary),/<метка>/);
  assert.match(md(ordinary),/&lt;метка&gt;/);
  SAMPLE=null;await ask('нет подключения');assert.equal(calls.length,4);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        result = subprocess.run(['node', '-'], input=setup + code + scenario,
                                capture_output=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr[:1200])

    def test_refresh_reads_only_saved_players_and_preserves_results_on_error(self):
        ranks = [dict(queueType='RANKED_SOLO_5x5', tier='GOLD', rank='II',
                      leaguePoints=30, wins=8, losses=2)]
        mastery = [dict(championId=1, championLevel=4, championPoints=500, lastPlayTime=1100)]
        with tempfile.TemporaryDirectory(dir=TOOLS) as folder, chdir(folder), \
                patch.dict(os.environ, {'OUT': 'site'}, clear=True), \
                patch.object(players, 'puuids', return_value={'test': 'synthetic'}), \
                patch.object(players, 'NAMES', {'test': 'Test#1234'}), \
                patch.object(sys, 'path', [str(TOOLS), *sys.path]), \
                patch.object(sys, 'argv', ['build.py']), patch('site_http.riot_json') as request:
            Path('dd').mkdir()
            Path('dd/ver').write_text('16.1')
            Path('dd/champion.json').write_text('{"data":{"Lux":{"id":"Lux","key":"1"}}}')
            Path('template.html').write_text('const META=/*META*/;')
            Path('icons.json').write_text('{}')
            Path('games.json').write_text(json.dumps([completed('post')]))
            request.side_effect = [ranks, mastery]
            runpy.run_path(str(TOOLS / 'build.py'), run_name='__main__')
            endpoints = [call.args[0].rsplit('/lol/', 1)[1] for call in request.call_args_list]
            self.assertEqual(endpoints, ['league/v4/entries/by-puuid/synthetic',
                                         'champion-mastery/v4/champion-masteries/by-puuid/synthetic'])
            page = Path('site/index.html')
            expected, _ = json.JSONDecoder().raw_decode(page.read_text(encoding='utf-8').split('const META=')[1])
            self.assertEqual(expected['mastery']['test'], [['Lux', 4, 500, 1100]])
            self.assertEqual(expected['lp'][0]['lp'], 30)
            self.assertEqual(expected['ranks'][0]['q'][0]['wl'], '8–2 (80%)')
            request.side_effect = OSError('synthetic')
            runpy.run_path(str(TOOLS / 'build.py'), run_name='__main__')
            previous, _ = json.JSONDecoder().raw_decode(page.read_text(encoding='utf-8').split('const META=')[1])
            for key in ('ranks', 'mastery', 'lp'):
                self.assertEqual(previous[key], expected[key])

    def test_matches_require_final_result_and_retry_partial_cache(self):
        match_id = 'EUW1_42'
        base = dict(queueId=420, gameDuration=1440, participants=[{'win': True}])
        pending = dict(metadata={'matchId': match_id}, info=base)
        result = dict(pending, info=dict(base, teams=[{'win': True}, {'win': False}]))
        with tempfile.TemporaryDirectory(dir=TOOLS) as folder, patch.object(fetch, 'DATA', Path(folder)), \
                patch.object(fetch, 'get', side_effect=[pending, result]) as request:
            self.assertIsNone(fetch.match_payload(match_id, ''))
            path = Path(folder) / 'EUW1_42.json'
            self.assertFalse(path.exists())
            path.write_text(json.dumps(pending))
            self.assertEqual(fetch.match_payload(match_id, ''), result)
            self.assertEqual(fetch.match_payload(match_id, ''), result)
            self.assertEqual(request.call_count, 2)
            self.assertEqual(request.call_args.args[0], fetch.MATCH_API + match_id)
        self.assertFalse(fetch.has_result(dict(base, teams=[{'win': False}, {'win': False}])))

    def test_arena_requires_placement(self):
        player = dict(puuid='synthetic', championName='Lux', kills=2, deaths=1, assists=3,
                      totalDamageDealtToChampions=7000)
        game = dict(queueId=1700, gameStartTimestamp=1000, gameDuration=900)
        responses = [['EUW1_1', 'EUW1_2'],
                     {'metadata': {'matchId': 'EUW1_1'}, 'info': dict(game, participants=[player])},
                     {'metadata': {'matchId': 'EUW1_2'}, 'info': dict(game, participants=[
                         dict(player, subteamPlacement=3, playerSubteamId=1),
                         dict(player, puuid='other', playerSubteamId=1, riotIdGameName='Marker', riotIdTagline='123')
                     ])}]
        with tempfile.TemporaryDirectory(dir=TOOLS) as folder, chdir(folder), \
                patch.dict(os.environ, {}, clear=True), patch.object(players, 'puuids', return_value={'test': 'synthetic'}), \
                patch.object(sys, 'path', [str(TOOLS), *sys.path]), \
                patch('time.sleep'), patch('site_http.riot_json', side_effect=responses) as request:
            runpy.run_path(str(TOOLS / 'arena.py'), run_name='__main__')
            games = json.loads(Path('arena.json').read_bytes())
            self.assertEqual([(g['id'], g['place']) for g in games], [('EUW1_2', 3)])
            self.assertNotIn('Marker', games[0]['pn'])
            self.assertTrue(all(c.args[0].startswith(fetch.MATCH_API) for c in request.call_args_list))

    def test_only_postgame_sources(self):
        for path in ('data/live.json', 'tools/live.py', '.github/workflows/live.yml'):
            self.assertFalse((ROOT / path).exists(), path)
        for path in (ROOT / 'index.html', TOOLS / 'template.html'):
            html = path.read_text(encoding='utf-8')
            for forbidden in ('data/live.json', 'livesec', 'renderLive', 'scoutHTML',
                              'Сейчас в игре', 'Кого взять на свою роль'):
                self.assertFalse(forbidden in html, msg=f'{path.name} содержит {forbidden}')
            for required in ('data/summary.json', 'data/d-${i}.json', 'data/weekly.json',
                             'Разбор последней игры', 'Игры по ролям', 'Сравнение игр'):
                self.assertTrue(required in html, msg=f'{path.name} отсутствует {required}')
        for path in [*(ROOT / '.github/workflows').glob('*.yml'), *TOOLS.glob('*.py'),
                     TOOLS / 'update_loop.sh']:
            source = path.read_text(encoding='utf-8')
            for forbidden in ('/spectator/', '/active-games/', 'python3 live.py', 'python live.py'):
                self.assertFalse(forbidden in source, msg=f'{path.name} содержит {forbidden}')

    def test_offline_rebuild(self):
        with tempfile.TemporaryDirectory(dir=TOOLS) as folder:
            output = Path(folder)
            work = output / 'tools'
            work.mkdir()
            (work / 'template.html').write_bytes((TOOLS / 'template.html').read_bytes())
            games = [completed(f'EUW1_{i}') for i in range(51)]
            games[0]['parts'][0].update(n='НомерМаркера', t='NoPublicTag', puuid='PrivateProfile')
            games[0]['me'][0]['opp'] = dict(c='Lux', n='ЧужоеИмя')
            games.extend([dict(completed('custom'), q=0), dict(completed('unknown'), win100=None),
                          dict(id='active', players=[{'n': 'private'}])])
            arena = [dict(id='finished', place=2), dict(id='unknown', place=None)]
            ordinary = 'Слово <метка> "цитата" & текст /*META*/\u2028!'
            for filename, value in [('games', games), ('arena', arena), ('icons', {'names': {'Lux': ordinary}})]:
                (work / f'{filename}.json').write_text(json.dumps(value), encoding='utf-8')
            (output / 'index.html').write_text('const META={"dd":"16.1","updated":"test"};', encoding='utf-8')
            data = output / 'data'
            data.mkdir()
            (data / 'live.json').write_text('{"games":[{"n":"private"}]}')
            (data / 'weekly.json').write_text('{"existing":true}')
            source = work / 'games.json'
            original = source.read_bytes()
            with chdir(work), patch.dict(os.environ, {'OUT': str(output)}, clear=True), \
                    patch.object(sys, 'argv', ['build.py', '--offline']), \
                    patch.object(sys, 'path', [str(TOOLS), *sys.path]), \
                    patch('site_http._HTTPS.open') as request:
                runpy.run_path(str(TOOLS / 'build.py'), run_name='__main__')
                request.assert_not_called()
            self.assertEqual(original, source.read_bytes())
            self.assertFalse((data / 'live.json').exists())
            self.assertEqual({'existing': True}, json.loads((data / 'weekly.json').read_bytes()))
            summary = json.loads((data / 'summary.json').read_bytes())
            self.assertEqual([g['id'] for g in games[:51]], [g['id'] for g in summary])
            chunks = [json.loads((data / f'd-{i}.json').read_bytes()) for i in range(2)]
            self.assertEqual([50, 1], list(map(len, chunks)))
            for row in summary:
                detail = next(g for g in chunks[row['ck']] if row['id'] == g['id'])
                self.assertIs(detail['win100'], False)
                self.assertEqual(detail['gd'], [0, -10])
            html = (output / 'index.html').read_text(encoding='utf-8')
            meta, _ = json.JSONDecoder().raw_decode(html.split('const META=')[1])
            icons, _ = json.JSONDecoder().raw_decode(html.split('const IC=')[1])
            self.assertEqual(icons['names']['Lux'], ordinary)
            self.assertNotIn('<метка>', html)
            import base64
            import hashlib
            code = html.split('<script>')[1].split('</script>')[0]
            digest = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
            self.assertIn(f"script-src 'sha256-{digest}'", html)
            self.assertIn('name="referrer" content="no-referrer"', html)
            self.assertEqual(len(html.split('</script>')), 2)
            self.assertNotRegex(json.dumps([summary, chunks], ensure_ascii=False),
                                'НомерМаркера|NoPublicTag|PrivateProfile|ЧужоеИмя')
            self.assertEqual(meta['arena'], arena[:1])
            self.assertEqual((meta['n'], meta['chunks'], meta['updated']), (51, 2, 'test'))


if __name__ == '__main__':
    unittest.main()
