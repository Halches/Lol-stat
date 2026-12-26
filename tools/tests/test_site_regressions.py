"""Проверки сайта и повторного получения неполных матчей без сети."""
from contextlib import chdir
from copy import deepcopy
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
with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
    import fetch
    import players
    import site_http


def write(name, value):
    Path(name).parent.mkdir(exist_ok=True, parents=True)
    Path(name).write_text(json.dumps(value), encoding='utf-8')


def read(name):
    return json.loads(Path(name).read_text(encoding='utf-8'))


def participant(pid, account):
    fields = ('kills deaths assists totalMinionsKilled neutralMinionsKilled totalDamageDealtToChampions '
              'goldEarned totalDamageTaken damageSelfMitigated visionScore damageDealtToBuildings '
              'damageDealtToEpicMonsters timeCCingOthers totalHealsOnTeammates totalDamageShieldedOnTeammates '
              'visionWardsBoughtInGame wardsPlaced wardsKilled damageDealtToTurrets totalTimeSpentDead '
              'champLevel summoner1Id summoner2Id').split()
    return dict(**dict.fromkeys(fields, 1), **{f'item{i}': 0 for i in range(7)},
                puuid=account, participantId=pid, teamId=100 * pid, win=pid == 1, teamPosition='TOP',
                championName='Lux' if pid == 1 else 'Ashe', riotIdGameName='Test', riotIdTagline='123',
                gameEndedInSurrender=False, gameEndedInEarlySurrender=False, firstBloodKill=False,
                firstBloodAssist=False, playerSubteamId=1, perks=dict(styles=[
                    dict(style=8000, selections=[dict(perk=8005)]), dict(style=8100, selections=[])]))


def game(mid):
    return dict(metadata=dict(matchId=mid), info=dict(
        queueId=420, gameDuration=1200, gameStartTimestamp=1767830400000, gameVersion='16.2.1',
        participants=[participant(1, 'one'), participant(2, 'two')],
        teams=[dict(teamId=t, win=t == 100, objectives={}) for t in (100, 200)]))


def timeline(mid):
    row = dict(totalGold=100, xp=15, minionsKilled=2, jungleMinionsKilled=0, level=1)
    return dict(metadata=dict(matchId=mid), info=dict(frames=[
        dict(timestamp=minute * 60000, participantFrames={'1': dict(row), '2': dict(row)}, events=[])
        for minute in range(21)]))


class SiteRegressions(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, 'path', [str(TOOLS), *sys.path]))

    @unittest.skipUnless(shutil.which('node'), 'Нужен Node.js для проверки страницы')
    def test_interface(self):
        result = subprocess.run(['node', str(TOOLS / 'tests/site_regressions.js')],
                                capture_output=True, encoding='utf-8', timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr[:2500])

    def test_incomplete_frames_are_not_cached(self):
        mid = 'EUW1_1'
        people = game(mid)['info']['participants']
        with tempfile.TemporaryDirectory() as folder, chdir(folder), patch.object(fetch, 'save') as save:
            for field in ('totalGold', 'xp', 'minionsKilled', 'jungleMinionsKilled', 'level'):
                broken = timeline(mid)
                del broken['info']['frames'][10]['participantFrames']['2'][field]
                with self.subTest(field=field), patch.object(fetch, 'get', return_value=broken):
                    self.assertIsNone(fetch.match_payload(mid, '', timeline=True, participants=people))
            bad = timeline(mid)
            frame = bad['info']['frames'][1]
            frame['events'] = [{'type': 'CHAMPION_KILL', 'timestamp': 1}]
            self.assertFalse(fetch.valid_timeline(bad['info'], people))
            frame['events'] = []
            del frame['participantFrames']['2']
            self.assertFalse(fetch.valid_timeline(bad['info'], people))
            self.assertFalse(fetch.valid_timeline({'frames': [{}]}))
            with patch.object(fetch, 'get', side_effect=json.JSONDecodeError('обрыв', '', 0)):
                self.assertIsNone(fetch.match_payload(mid, '', timeline=True, participants=people))
            compact = dict(gd=[0, 100], xd=[0, 10], full=False)
            self.assertTrue(fetch.has_saved_timeline(compact))
            self.assertFalse(fetch.has_saved_timeline(dict(compact, full=True)))
            save.assert_not_called()

    def test_missing_timeline_does_not_block_valid_matches_and_retries(self):
        good, bad, legacy = 'EUW1_1', 'EUW1_2', 'EUW1_3'
        with tempfile.TemporaryDirectory() as folder, chdir(folder), \
                patch.dict(os.environ, {'GITHUB_OUTPUT': 'out', 'INCREMENTAL': '1'}, clear=True), \
                patch.object(fetch, 'puuids', return_value={'halch': 'one'}), \
                patch.object(fetch, 'listed_ids', return_value={good, bad}), \
                patch.object(fetch, 'get') as get:
            write('dd/champion.json', {'data': {}})
            write('dd/item.json', {'data': {}})
            write('seen.json', [legacy])
            write('pending_matches.json', [])
            write('games.json', [{'id': legacy, 'start': 1, 'gd': [], 'me': [{'who': 'halch'}],
                                  'parts': [{'team': 100}]}])
            for mid in (good, bad, legacy):
                write(f'data/{mid}.json', game(mid))
                data = timeline(mid)
                if mid != good:
                    data['info']['frames'][10] = {}
                write(f'data/{mid}_tl.json', data)
            get.return_value = None
            fetch.run()
            self.assertEqual(get.call_count, 2)
            self.assertIn('new=1', Path('out').read_text())
            runpy.run_path(str(TOOLS / 'analyze.py'), run_name='__main__')
            fetch.run(acknowledge=True)
            saved = {g['id']: g for g in read('games.json')}
            self.assertEqual(set(saved), {good, legacy})
            self.assertEqual(saved[legacy]['gd'], [])
            self.assertEqual(read('pending_matches.json'), [bad, legacy])
            self.assertEqual(read('seen.json'), [good])
            get.side_effect = [timeline(bad), timeline(legacy)]
            fetch.run()
            self.assertEqual(get.call_count, 4)
            self.assertIn('new=2', Path('out').read_text())
            runpy.run_path(str(TOOLS / 'analyze.py'), run_name='__main__')
            fetch.run(acknowledge=True)
            games = read('games.json')
            self.assertEqual(sorted(g['id'] for g in games), [good, bad, legacy])
            self.assertTrue(all(len(g['gd']) == 21 and len(g['xd']) == 21 for g in games))
            self.assertEqual(read('pending_matches.json'), [])
            self.assertEqual(read('seen.json'), [good, bad, legacy])

    def test_arena_recovers_one_missing_profile_without_duplicates(self):
        mid = 'EUW1_4'
        match = game(mid)
        match['info']['queueId'] = 1700
        match['info']['participants'][0]['placement'] = 2
        partial = deepcopy(match)
        match['info']['participants'][1]['placement'] = 2
        replies = [[mid], [mid], partial, [mid], [mid], match, [mid], [mid]]
        with tempfile.TemporaryDirectory() as folder, chdir(folder), \
                patch.dict(os.environ, {'GITHUB_OUTPUT': 'out'}, clear=True), \
                patch.object(players, 'puuids', return_value={'halch': 'one', 'drv': 'two'}), \
                patch('time.sleep'), patch.object(site_http, 'riot_json', side_effect=replies) as request:
            for count, profiles in enumerate([['halch'], ['drv', 'halch'], ['drv', 'halch']], 1):
                with self.subTest(count=count):
                    runpy.run_path(str(TOOLS / 'arena.py'), run_name='__main__')
                    self.assertEqual(sorted(g['who'] for g in read('arena.json')), profiles)
            self.assertEqual(request.call_count, 8)
            self.assertEqual(Path('out').read_text().splitlines(), ['arena=1', 'arena=1', 'arena=0'])
