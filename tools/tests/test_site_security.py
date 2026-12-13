"""Автономная проверка публикации на искусственных данных."""
from contextlib import chdir, redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent
with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
    import fetch
    import fire
    import history_archive
    import site_data
    import site_http
    import site_transfer


def response(url, body=b'{}', status=200):
    stream = BytesIO(body)
    stream.url, stream.status = url, status
    return stream


class TransportTests(unittest.TestCase):
    def test_service_header_and_redirects(self):
        url = fetch.MATCH_API + 'EUW1_1'
        with patch.object(site_http._HTTPS, 'open', return_value=response(url)) as get:
            self.assertEqual(site_http.riot_json(url, 'SyntheticMarker'), {})
            request = get.call_args.args[0]
            self.assertNotIn('SyntheticMarker', request.full_url)
            self.assertNotIn('SyntheticMarker', request.headers.values())
            self.assertIn('SyntheticMarker', request.unredirected_hdrs.values())
            self.assertIsNone(site_http.NoRedirect().redirect_request(request, None, 302, '', {}, url))
            self.assertTrue(any(isinstance(h, site_http.NoRedirect) for h in site_http._HTTPS.handlers))
            for result in [response('https://example.invalid/'), response(url, status=301)]:
                get.return_value = result
                with self.assertRaises(ValueError):
                    site_http.riot_json(url, 'SyntheticMarker')
            self.assertEqual(get.call_count, 3)

    def test_unknown_host_api_and_file_rejected_before_io(self):
        with patch.object(site_http._HTTPS, 'open') as get:
            for base in ('http://europe.api.riotgames.com', 'https://europe.api.riotgames.com:443',
                         'https://example.invalid', 'https://user@europe.api.riotgames.com'):
                with self.assertRaises(ValueError):
                    site_http.riot_json(base + '/lol/match/v5/matches/EUW1_1', 'SyntheticMarker')
            with self.assertRaises(ValueError):
                site_http.riot_json('https://europe.api.riotgames.com/not-allowed', 'SyntheticMarker')
            for mid in ('123', 'NA1_1', 'EUW1_1.json', 'EUW1_', 'EUW1_1/2', None):
                with self.assertRaises(ValueError):
                    fetch.match_payload(mid, 'SyntheticMarker')
            get.assert_not_called()

    def test_public_downloads_have_no_credentials_and_enforce_size(self):
        url = 'https://ddragon.leagueoflegends.com/api/versions.json'
        with patch.object(site_http._HTTPS, 'open', return_value=response(url, b'01234')) as get:
            with self.assertRaises(ValueError):
                site_http.public_bytes(url, limit=4)
            self.assertEqual(get.call_args.args[0].unredirected_hdrs, {})
            get.return_value = response(url, b'0123')
            self.assertEqual(site_http.public_bytes(url, limit=4), b'0123')

    def test_manual_integration_sends_no_data_or_response_to_log(self):
        url = 'https://api.anthropic.com/v1/claude_code/routines/synthetic/fire'
        opener = MagicMock()
        opener.open.return_value = response(url, b'PrivateResponse', status=202)
        log = StringIO()
        with patch('urllib.request.build_opener', return_value=opener), \
                patch.dict(os.environ, {'FIRE_URL': url, 'FIRE_TOKEN': 'SyntheticMarker'}, clear=True), \
                redirect_stdout(log):
            runpy.run_path(str(TOOLS / 'fire.py'), run_name='__main__')
            with self.assertRaises(ValueError):
                fire.trigger('https://example.invalid/fire', 'SyntheticMarker')
            opener.open.assert_called_once()
            request = opener.open.call_args.args[0]
            self.assertEqual(request.data, b'{}')
            self.assertIn('Bearer SyntheticMarker', request.unredirected_hdrs.values())
        self.assertIn('202', log.getvalue())
        self.assertNotRegex(log.getvalue(), 'PrivateResponse|SyntheticMarker')

    def test_log_contains_only_counts(self):
        log = StringIO()
        with redirect_stderr(log), patch.object(fetch, 'get', return_value=['EUW1_42']):
            found = fetch.listed_ids({'SecretName': 'SecretID'}, 'SyntheticMarker', 0, True, set())
        self.assertEqual(found, {'EUW1_42'})
        self.assertNotRegex(log.getvalue(), 'SecretName|SecretID|SyntheticMarker|EUW1')


def game():
    return dict(id='EUW1_42', q=420, start=1767830400000, dur=20, ver='16.1', win100=True,
                me=[dict(who='test', c='Lux', win=True, team=100, opp=dict(n='SecretEnemy', c='Ashe'),
                         k=1, d=2, a=3, pos='MIDDLE', diffs={}, perks=[], items=[])],
                parts=[dict(c='Lux', me='test', n='SecretMe', t='111', team=100),
                       dict(c='Garen', n='SecretAlly', t='SecretTag', team=100, puuid='SecretID'),
                       dict(c='Ashe', n='SecretEnemy', t='SecretTag', team=200)],
                unused='SecretOther')


def dump(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(data), encoding='utf-8')


class PublicationTests(unittest.TestCase):
    def test_teammate_grouping_limited_to_season(self):
        raw = game()
        anon = site_data.public_game(raw)
        self.assertEqual(site_data.public_game(anon), anon)
        self.assertEqual(anon['parts'][2]['n'], 'Игрок 3')
        self.assertNotRegex(json.dumps(anon), 'Secret|puuid')
        self.assertEqual(raw['parts'][1]['n'], 'SecretAlly')
        alias = anon['parts'][1]['n']
        self.assertEqual(site_data.public_game(dict(raw, id='EUW1_24'))['parts'][1]['n'], alias)
        changed = site_data.public_game(dict(raw, start=raw['start'] + 366 * 86400000))
        self.assertNotEqual(changed['parts'][1]['n'], alias)
        self.assertEqual(history_archive.build([raw])['EUW1_42']['rows'][1]['name'], alias)
        mate = dict(id='EUW1_43', pn='SecretAlly#SecretTag', pc='Lux', place=2, t=raw['start']//1000)
        public = site_data.public_arena(mate)
        self.assertEqual(site_data.public_arena(public), public)
        self.assertNotEqual(public['pn'], alias)
        self.assertNotIn('Secret', public['pn'])

    def test_transfer_rejects_unexpected_paths_and_keeps_cache_local(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stage = root / 'stage'
            dump(root / 'tools/seen.json', ['EUW1_42'])
            dump(root / 'tools/pending_matches.json', [])
            dump(root / 'tools/data/profiles.json', {'SecretID': 'test'})
            site_transfer.transfer(root, stage, 'queue', 'input')
            self.assertFalse((stage / 'tools/data').exists())
            site_transfer.transfer(root, stage, 'queue', 'input', restore=True)
            dump(stage / 'tools/unexpected.json', {})
            with self.assertRaises(ValueError):
                site_transfer.transfer(root, stage, 'queue', 'input', restore=True)
            self.assertFalse((root / 'tools/unexpected.json').exists())
            dump(root / 'tools/seen.json', ['SecretID'])
            with self.assertRaises(ValueError):
                site_transfer.transfer(root, stage, 'queue', 'input')
            dump(root / 'tools/seen.json', ['RGAPI-SyntheticMarker'])
            with self.assertRaises(ValueError):
                site_transfer.read(root, 'tools/seen.json')

    def test_full_artifact_roundtrip_and_history_check(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            work = root / 'tools'
            stage = root / 'stage'
            destination = root / 'destination'
            anon = site_data.public_game(game())
            games = [anon]
            for name in site_transfer.RESULTS:
                dump(root / name, [])
            dump(root / 'tools/games.json', games)
            dump(root / 'tools/icons.json', {})
            dump(root / 'tools/lola.json', {})
            dump(root / 'beta/data.json', {'match_details': history_archive.build(games), 'arena': {}})
            (root / 'index.html').write_text('const META={"dd":"16.1","updated":"test"};')
            for filename in ('template.html', 'build.py', 'fetch.py', 'players.py', 'site_http.py', 'site_data.py'):
                shutil.copyfile(TOOLS / filename, work / filename)
            with chdir(work), patch.object(sys, 'argv', ['build.py', '--offline']), \
                    patch.dict(os.environ, {}, clear=True), patch.object(site_http._HTTPS, 'open') as request:
                runpy.run_path(str(work / 'build.py'), run_name='__main__')
                request.assert_not_called()
            site_transfer.transfer(root, stage, 'full', 'output')
            site_transfer.verify_page(root, site_transfer.SITE | {'data/d-0.json'})
            self.assertFalse(any(b'Secret' in path.read_bytes() for path in stage.rglob('*') if path.is_file()))
            dump(destination / 'tools/games.json', [dict(anon, id='EUW1_66')])
            dump(destination / 'tools/arena.json', [])
            with self.assertRaises(ValueError):
                site_transfer.transfer(destination, stage, 'full', 'output', restore=True)
            dump(stage / 'tools/games.json', [game()])
            with self.assertRaises(ValueError):
                site_transfer.files(stage, 'full', 'output')
            (root / 'index.html').write_text((root / 'index.html').read_text(encoding='utf-8') + 'изменение',
                                             encoding='utf-8')
            with self.assertRaises(ValueError):
                site_transfer.verify_page(root, site_transfer.SITE)

    def test_workflow_permissions_and_pinned_dependencies(self):
        workflow = (ROOT / '.github/workflows/update.yml').read_text(encoding='utf-8')
        self.assertIn('permissions: {}', workflow)
        jobs = re.split(r'^  (check|collect|build|publish|pages|claude):\s*$', workflow, flags=re.M)
        sections = dict(zip(jobs[1::2], jobs[2::2]))
        self.assertEqual(set(sections), {'check', 'collect', 'build', 'publish', 'pages', 'claude'})
        for role, section in sections.items():
            self.assertEqual('contents: write' in section, role == 'publish')
            self.assertEqual('pages: write' in section, role == 'pages')
            self.assertEqual('secrets.RIOT_API_KEY' in section, role == 'collect')
            self.assertEqual('secrets.CLAUDE' in section, role == 'claude')
            if 'actions/checkout' in section:
                self.assertIn('persist-credentials: false', section)
                self.assertIn('ref: $' + '{{ github.sha }}', section)
        self.assertIn('workflow_dispatch', sections['claude'])
        self.assertIn('inputs.test_fire == true', sections['claude'])
        for action in re.findall(r'uses: (\S+)', workflow):
            self.assertRegex(action, r'^actions/[\w-]+@[0-9a-f]{40}$')
        self.assertIn('--require-hashes', sections['build'])
        self.assertRegex((TOOLS / 'requirements-site.txt').read_text(encoding='utf-8'),
                         r'Pillow==[0-9.]+ --hash=sha256:[a-f0-9]{64}')
        loop = (TOOLS / 'update_loop.sh').read_text(encoding='utf-8')
        self.assertNotRegex(workflow + loop, 'git pull|git rebase|--force|head -c|fire.json')
