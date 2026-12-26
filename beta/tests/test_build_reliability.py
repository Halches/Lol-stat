"""Резерв источника и безопасный импорт в действующем приложении v3."""
import copy
import json
import unittest
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from desktop import shop_items, worker
from desktop.build_compatibility import check_build
from desktop.worker import DDRAGON, Companion, load_riot_build, public_catalog
from lcu import LCU
from test_build_compatibility import recommended_page


def unavailable(test, url=None):
    error = HTTPError(url, 503, 'unavailable', {}, None)
    test.addCleanup(error.close)
    return error


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.catalog = {'patch': '16.23.1', 'ids': {'112': 'Viktor'},
                        'names': {'Viktor': 'Виктор'}, 'items': {'3157': {'n': 'Жоня', 'maps': {'11': True}}}}
        self.client = Mock(port=1234, token='секрет')
        self.client.region.return_value = 'EUW'
        self.client.game_version.return_value = '16.23'
        self.client.call.return_value = {'phase': 'ChampSelect', 'gameData': {'gameId': 15, 'queue': {'id': 420}}}
        self.client.champ_select.return_value = {'gameId': 15, 'localPlayerCellId': 0,
            'myTeam': [{'cellId': 0, 'championId': 112, 'assignedPosition': 'middle'}],
            'actions': [[{'actorCellId': 0, 'type': 'pick', 'championId': 112, 'completed': True}]]}
        with (patch('desktop.worker.read_catalog', return_value=self.catalog),
              patch.object(Companion, 'update_catalog', return_value=self.catalog)):
            self.companion = Companion(self.client)
            self.companion.catalog_job.result(timeout=2)
        self.addCleanup(self.companion.close)
        self.companion.build_key = ('Viktor', 'MIDDLE', 112, 15)
        self.companion.build_patch = self.catalog['patch']
        self.build = {'championKey': 'Viktor', 'champion': 'Виктор', 'role': 'Центр',
            'patch': '16.23', 'assetVersion': '16.23.1', 'source': 'Проверка', 'mapId': 11,
            'runes': [8214, 8226, 8210, 8237, 8306, 8352], 'shards': [5005, 5008, 5001],
            'variant': {'prim': 8200, 'sec': 8300, 'perks': [8214, 8226, 8210, 8237, 8306, 8352],
                        'shards': [5005, 5008, 5001]},
            'sets': [('Виктор', [('Основа', [3157])])], 'items': [{'id': 3157, 'name': 'Жоня'}],
            'spellNames': ['Скачок', 'Телепорт'], 'spells': [4, 12], 'spellIds': [4, 12]}
        self.companion.build = {'pick': self.build}

    def export(self, *, spells_only=False):
        shown = self.companion.visible_builds()['pick']
        return self.companion.export(list(self.companion.build_key), 'pick', spells_only, revision=shown['revision'])

    def test_manual_and_automatic_items_share_verified_lcu_import(self):
        adapter = LCU()
        self.client.set_items.side_effect = adapter.set_items
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = self.client.install_dir = Path(folder.name)
        (root / 'LeagueClientUx.exe').touch()
        (root / 'Config').mkdir()
        shop = root / 'Config/Global/Recommended' / shop_items.FILENAME
        flow = self.client.call.return_value
        self.client.call.side_effect = lambda path: (
            {'summonerId': 7} if path == '/lol-summoner/v1/current-summoner' else flow)
        personal = dict(uid='personal', title='Мой набор', sortrank=2147483647)
        collection = {'itemSets': [personal]}
        calls = []
        def call(path, method='GET', body=None):
            if path == '/lol-summoner/v1/current-summoner':
                return {'summonerId': 7}
            self.assertEqual(path, '/lol-item-sets/v1/item-sets/7/sets')
            calls.append(method)
            if method == 'PUT':
                collection.update(copy.deepcopy(body))
            return copy.deepcopy(collection)
        adapter.call = call
        manual = self.export()
        self.assertTrue(manual['itemsSaved'])
        self.assertEqual(manual['shopPriority']['status'], 'prepared')
        self.assertIsNone(manual['shopPriority']['selected'])
        page = json.loads(shop.read_bytes())
        self.assertEqual(page['uid'], collection['itemSets'][1]['uid'])
        self.assertEqual(page['blocks'], collection['itemSets'][1]['blocks'])
        self.assertEqual(page['championKey'], 'Viktor')
        self.assertEqual(calls, ['GET', 'GET', 'PUT', 'GET'])
        self.assertEqual(collection['itemSets'][0], personal)
        self.assertNotIn('sortrank', collection['itemSets'][1])
        self.assertNotIn('priority', collection['itemSets'][1])
        self.client.set_runes.reset_mock()
        shown = self.companion.visible_builds()['pick']
        shop.unlink()  # На повторном импорте LCU не делает PUT, приоритет всё равно нужен.
        result = self.companion.export(list(self.companion.build_key), 'pick', selected_parts=['items'],
                                       revision=shown['revision'])
        self.assertTrue(result['itemsSaved'])
        self.assertEqual(result['shopPriority'], manual['shopPriority'])
        self.assertEqual(json.loads(shop.read_bytes()), page)
        self.assertIn('приоритетом', result['results'][0])
        self.assertEqual(calls, ['GET', 'GET', 'PUT', 'GET', 'GET'])
        self.client.set_runes.assert_not_called()
        self.client.set_spells.assert_not_called()

        # Временная потеря связи не означает выход из матча.
        self.client.call.side_effect = None
        self.client.call.return_value = {}
        self.companion.read_status(1)
        self.assertTrue(shop.is_file())
        self.client.call.return_value = {'phase': 'Lobby'}
        self.companion.read_status(2)
        self.assertFalse(shop.exists())
        self.assertEqual(collection['itemSets'][0], personal)

    def test_priority_rechecks_owner_and_pick_after_item_save(self):
        with TemporaryDirectory() as folder:
            root = self.client.install_dir = Path(folder)
            (root / 'LeagueClientUx.exe').touch()
            (root / 'Config').mkdir()
            page = dict(title='LoL Helper: Виктор', uid='owned', associatedChampions=[112],
                        associatedMaps=[11], blocks=[{'type': 'Старт', 'items': [{'id': '3157', 'count': 1}]}])
            flow = self.client.call.return_value
            def save(*args, **kwargs):
                kwargs['on_saved'](7, page)
                return True
            self.client.set_items.side_effect = save
            for cause in ('account', 'pick', 'directory'):
                def call(path):
                    if path != '/lol-summoner/v1/current-summoner':
                        return flow
                    if cause == 'pick':
                        self.client.champ_select.return_value['gameId'] = 16
                    if cause == 'directory':
                        self.client.install_dir = None
                    return {'summonerId': 8 if cause == 'account' else 7}
                self.client.call.side_effect = call
                self.client.champ_select.return_value['gameId'] = 15
                report = self.export()
                self.assertTrue(report['itemsSaved'])
                self.assertEqual(report['shopPriority']['status'], 'cancelled', cause)
                self.assertFalse(list(root.rglob('*.json')))
                self.assertFalse(list(root.rglob('*.tmp')))

    def test_failed_item_write_does_not_report_saved_items_or_expose_errors(self):
        self.client.set_items.return_value = False
        self.client.last_error = 'внутренний путь и секретная информация'

        result = self.export()

        self.assertFalse(result['itemsSaved'])
        self.assertIn('Набор предметов не добавлен', result['results'])
        self.assertNotIn(self.client.last_error, ' '.join(result['results']))

    def test_known_old_patch_blocks_every_client_write(self):
        self.build['patch'] = '16.22'
        result = self.export()
        self.assertIn('патч', ' '.join(result['results']).lower())
        self.client.set_runes.assert_not_called()
        self.client.set_items.assert_not_called()
        self.client.set_spells.assert_not_called()

    def test_import_rejects_any_explicit_map_conflict_even_without_draft_map(self):
        key = list(self.companion.build_key)
        revision = self.companion.visible_builds()['pick']['revision']
        draft = self.client.champ_select.return_value
        flow = self.client.call.return_value
        game = flow['gameData']
        flow['map'] = {'id': 11}
        game['queue']['mapId'] = 11
        game['mapId'] = 11
        for record, field in ((flow['map'], 'id'), (game['queue'], 'mapId'), (game, 'mapId'), (draft, 'mapId')):
            with self.subTest(record=record, field=field), patch.dict(record, {field: 12}):
                result = self.companion.export(key, 'pick', revision=revision,
                                               selected_parts=['spells', 'runes', 'items'])
                self.assertIn('драфт', result['results'][0])
                self.export()
                self.client.set_spells.assert_not_called()
                self.client.set_runes.assert_not_called()
                self.client.set_items.assert_not_called()
        self.assertTrue(self.export()['itemsSaved'])

    def test_renewed_confirmation_fails_if_gameflow_map_changed(self):
        valid = self.client.call.return_value
        self.client.call.side_effect = [valid, dict(valid, map={'id': 12})]
        self.client.set_spells.side_effect = lambda *args, **kw: bool(kw['draft_session']())
        result = self.export(spells_only=True)
        self.assertEqual(result['results'], ['Заклинания не применены'])

    def test_public_item_snapshot_preserves_maps_for_rift_items(self):
        catalog = worker.read_catalog()
        self.assertTrue(catalog['items'])
        self.assertTrue(all(item['maps']['11'] is True for item in catalog['items'].values()))
        self.assertTrue(all(key.isdecimal() and type(value) is bool
                            for item in catalog['items'].values() for key, value in item['maps'].items()))
        build = dict(self.build, patch=catalog['patch'], queueId=420,
                     sets=[('Виктор', [('Основа', [3089, 3157])])])
        result = check_build(catalog, build, champion='Viktor', role='MIDDLE',
                             game_patch=catalog['patch'], parts=('items',))
        self.assertTrue(result['ok'], result)
        self.assertFalse(result['warnings'])

    def test_installed_old_patch_blocks_import_even_with_matching_build_and_catalog(self):
        self.client.game_version.return_value = '16.22'
        for spells_only, parts in ((False, {'runes', 'items'}), (True, {'spells'})):
            with self.subTest(spells_only=spells_only):
                result = self.export(spells_only=spells_only)
                self.assertIn('16.22', ' '.join(result['results']))
                self.assertEqual(set(result['compatibility']['parts']), parts)
                self.assertTrue(all(not part['ok'] for part in result['compatibility']['parts'].values()))
        self.client.set_runes.assert_not_called()
        self.client.set_items.assert_not_called()
        self.client.set_spells.assert_not_called()

    def test_failed_fresh_read_does_not_allow_import_after_known_patch_conflict(self):
        self.client.game_version.side_effect = [
            '16.22', unavailable(self),
        ]
        self.assertIn('16.22', ' '.join(self.export()['results']))
        second = self.export(spells_only=True)
        self.assertIn('16.22', ' '.join(second['results']))
        self.assertFalse(second['compatibility']['parts']['spells']['ok'])
        self.client.set_runes.assert_not_called()
        self.client.set_items.assert_not_called()
        self.client.set_spells.assert_not_called()

    def test_unavailable_installed_patch_warns_during_import(self):
        self.client.game_version.side_effect = unavailable(self)
        result = self.export()
        self.assertIn('Руны применены', result['results'])
        self.assertTrue(any('патч игры' in text.lower() for text in result['compatibility']['warnings']))

    def test_preview_checks_selected_champion_and_role_in_both_modes(self):
        self.companion.build_key = ('Teemo', 'TOP', 17, 15)
        expected_parts = {'runes', 'spells', 'items'}
        with (patch('desktop.worker.load_build', return_value={'pick': self.build}),
              patch('desktop.worker.load_specials', return_value=([], None, {}))):
            for include_specials in (False, True):
                with self.subTest(include_specials=include_specials):
                    shown = self.companion.preview_build(112, 'MIDDLE', include_specials=include_specials)['pick']
                    self.assertIn('compatibility', shown)
                    self.assertTrue(shown['compatibility']['ok'], shown['compatibility'])
                    self.assertEqual(set(shown['compatibility']['parts']), expected_parts)
                    for field in ('variant', 'sets', 'spells'):
                        self.assertNotIn(field, shown)

    def test_catalog_refresh_checks_snowball_on_new_patch(self):
        base = f'{DDRAGON}/cdn/16.24.1/data/ru_RU/'
        feeds = {
            DDRAGON + '/api/versions.json': ['16.24.1'],
            base + 'champion.json': {'data': {
                'Viktor': {'key': '112', 'name': 'Виктор', 'tags': ['Mage'],
                           'info': {'magic': 9, 'attack': 2, 'defense': 4}},
            }},
            base + 'item.json': {'data': {'3157': {'name': 'Жоня', 'maps': {'11': True}}}},
            base + 'summoner.json': spell_feed(),
        }
        with patch('desktop.worker.get_json', side_effect=feeds.__getitem__):
            updated = Companion.update_catalog(self.catalog)
        self.assertEqual(updated['patch'], '16.24.1')
        build = dict(self.build, patch='16.24', spells=[4, 32], spellIds=[4, 32])
        result = check_build(updated, build, champion='Viktor', role='MIDDLE', parts=('spells',))
        self.assertFalse(result['ok'], result)
        self.assertTrue(any('Метка' in text for text in result['errors']))

    def test_same_patch_catalog_loads_missing_spell_modes_and_keeps_snapshot_content(self):
        current = dict(self.catalog, patch='16.24.1', champs={})
        feeds = {
            DDRAGON + '/api/versions.json': ['16.24.1'],
            DDRAGON + '/cdn/16.24.1/data/ru_RU/summoner.json': spell_feed(),
        }
        with patch('desktop.worker.get_json', side_effect=feeds.__getitem__):
            updated = Companion.update_catalog(current)
        self.assertIn('spell_modes', updated)
        self.assertEqual(updated['spell_modes']['SummonerSnowball'], ['ARAM'])
        self.assertNotIn('spell_modes', current)
        self.assertIs(updated['items'], current['items'])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'catalog.json'
            path.write_text(json.dumps(updated), encoding='utf-8')
            self.assertEqual(public_catalog(path), updated)

    def test_optional_spell_failure_keeps_new_patch_and_retries_rules_soon(self):
        base = f'{DDRAGON}/cdn/16.24.1/data/ru_RU/'
        feeds = {DDRAGON + '/api/versions.json': ['16.24.1'],
                 base + 'champion.json': {'data': {'Viktor': {
                     'key': '112', 'name': 'Виктор', 'tags': ['Mage'],
                     'info': {'magic': 9, 'attack': 2, 'defense': 4}}}},
                 base + 'item.json': {'data': {'3157': {'name': 'Жоня', 'maps': {'11': True}}}}}
        def response(url):
            if url.endswith('summoner.json'):
                raise unavailable(self, url)
            return feeds[url]
        with patch('desktop.worker.get_json', side_effect=response):
            updated = Companion.update_catalog(self.catalog)
        self.assertEqual(updated['patch'], '16.24.1')
        self.assertNotIn('spell_modes', updated)
        checked = check_build(updated, dict(self.build, patch='16.24'), champion='Viktor',
                              role='MIDDLE', game_patch='16.24', parts=('runes', 'items'))
        self.assertTrue(checked['ok'], checked)
        completed = Future()
        completed.set_result(updated)
        self.companion.catalog_job = completed
        self.companion.refresh_catalog(100)
        self.assertEqual(self.companion.catalog_after, 130)

    def test_malformed_spell_feed_does_not_set_rules(self):
        current = dict(self.catalog, patch='16.24.1')
        for spell in ({'key': '32', 'modes': 'CLASSIC'},
                      {'key': '4', 'modes': ['CLASSIC']},
                      {'key': '32', 'modes': ['CLASSIC', None]},
                      {'key': '32', 'modes': []}):
            with self.subTest(spell=spell):
                response = {'data': {'SummonerSnowball': spell}}
                with patch('desktop.worker.get_json', side_effect=[['16.24.1'], response]):
                    updated = Companion.update_catalog(current)
                self.assertIs(updated, current)
                build = dict(self.build, patch='16.24', spells=[4, 32], spellIds=[4, 32])
                result = check_build(updated, build, champion='Viktor', role='MIDDLE', parts=('spells',))
                self.assertTrue(result['ok'])
                self.assertTrue(any('Метка' in text for text in result['warnings']))

    def test_unknown_item_blocks_only_items_and_keeps_valid_runes(self):
        self.build['sets'] = [('Виктор', [('Основа', [999999])])]
        result = self.export()
        self.assertIn('Руны применены', result['results'])
        self.client.set_runes.assert_called_once()
        self.client.set_items.assert_not_called()
        self.assertFalse(result['compatibility']['parts']['items']['ok'])

    def test_riot_reserve_exports_runes_without_invented_items(self):
        self.build.update(source='Riot', riotFallback=True, canImportItems=False, items=[], sets=[])
        result = self.export()
        self.client.set_runes.assert_called_once()
        self.client.set_items.assert_not_called()
        self.assertIn('Riot', ' '.join(result['results']))

    def test_catalog_changed_after_runes_cannot_write_old_item_plan(self):
        def apply(*args, **kwargs):
            self.companion.catalog = dict(self.catalog, patch='16.24.1')
            return True
        self.client.set_runes.side_effect = apply
        self.export()
        self.client.set_items.assert_not_called()

    def test_read_only_build_model_explains_compatibility(self):
        self.build['patch'] = '16.22'
        shown = self.companion.visible_builds()['pick']
        self.assertFalse(shown['compatibility']['ok'])
        self.assertNotIn('variant', shown)
        self.assertNotIn('sets', shown)

    def test_reserve_does_not_overwrite_external_or_special_builds(self):
        reserve = dict(self.build, source='Riot', riotFallback=True)
        self.companion.riot_build = {'riot': reserve}
        self.companion.special_builds = {'matchup': copy.deepcopy(self.build)}
        self.assertEqual(set(self.companion.available_builds()), {'pick', 'matchup'})
        self.companion.build = None
        self.assertEqual(set(self.companion.available_builds()), {'riot', 'matchup'})

    def test_cancelled_old_draft_cannot_install_late_reserve(self):
        old = Future()
        old.set_running_or_notify_cancel()
        self.companion.riot_job = (('старый контекст',), old)
        self.companion.riot_build = {'riot': dict(self.build, riotFallback=True)}
        self.companion.clear_build()
        old.set_result(({'riot': self.build}, '16.22'))
        self.assertIsNone(self.companion.riot_job)
        self.assertFalse(self.companion.riot_build)

    def test_reserve_runs_independently_while_external_request_is_waiting(self):
        waiting = Future()
        ready = Future()
        ready.set_result(({'riot': dict(self.build, source='Riot', riotFallback=True)}, '16.23'))
        self.companion.build = None
        self.companion.build_job = self.companion.build_key, waiting
        with patch.object(self.companion.riot_executor, 'submit', return_value=ready) as submit:
            self.companion.update_riot_build(self.companion.build_key, 100)
            self.companion.update_riot_build(self.companion.build_key, 101)
        self.assertEqual(submit.call_count, 1)
        self.assertIn('riot', self.companion.available_builds())
        self.assertFalse(waiting.done())
        state = self.companion.recommendation_state()
        self.assertEqual(state['availableParts'], ['runes', 'spells'])
        self.assertEqual(state['gamePatch'], '16.23')

    def test_locked_pick_recovers_after_hover_timeout_without_repeating_import(self):
        app = self.companion
        app.build = None
        draft = self.client.champ_select.return_value
        action = draft['actions'][0][0]
        action['completed'] = False
        app.riot_build = {'riot': dict(self.build, items=[], riotFallback=True)}
        hover, locked = Future(), Future()
        app.build_job = app.build_key, hover
        hover.set_exception(TimeoutError())
        with (patch.object(app.card_stats, 'apply'), patch.object(app.draft_profiles, 'apply'),
              patch.object(app, 'update_special_builds'), patch.object(app, 'update_riot_build'),
              patch.object(app.locked_executor, 'submit', return_value=locked) as submit):
            self.assertTrue(app.read_draft(100, 15, None)['build']['riotFallback'])
            action['completed'] = True
            self.assertTrue(app.read_draft(101, 15, None)['buildsLoading'])
            self.assertTrue(app.read_draft(102, 15, None)['build']['riotFallback'])
            locked.set_result({'pick': self.build})
            ready = app.read_draft(103, 15, None)
            self.assertFalse(ready['buildsLoading'])
            self.assertEqual(ready['build']['items'], self.build['items'])
            self.assertEqual(app.recommendation_state()['itemOptions'], ['pick'])
            submit.assert_called_once()
        self.client.set_items.assert_not_called()
        self.client.set_runes.assert_not_called()

    def test_specialists_available_before_both_full_build_and_match_history(self):
        app = self.companion
        app.build = None
        app.build_job = app.build_key, Future()
        key = app.build_key
        roster = {'enemies': []}
        otp, matches = Future(), Future()
        otp.set_result({'otp:1': dict(self.build, title='Мейнеры · 1')})
        matches.set_running_or_notify_cancel()
        with patch.object(app.special_executor, 'submit_priority', side_effect=[otp, matches]) as submit:
            app.update_special_builds(key, roster, 100)
            app.update_special_builds(key, roster, 101)
            self.assertFalse(matches.done())
            self.assertTrue(app.recommendation_state()['buildsLoading'])
            self.assertEqual(app.recommendation_state()['itemOptions'], ['otp:1'])
            self.assertTrue(app.visible_builds()['otp:1']['compatibility']['ok'])
            self.assertEqual(submit.call_count, 2)
            app.clear_build()
            matches.set_result(([], dict(self.build, title='Моя сборка')))
            self.assertFalse(app.recommendation_state()['buildsLoading'])
            app.update_special_builds(('Viktor', 'TOP', 112, 16), roster, 102, fetch=False)
            self.assertFalse(app.available_builds())

    def test_specialist_feed_uses_checked_euw_lane_patch_and_player_group(self):
        self.catalog['items'].update({'3020': {'n': 'Сапоги'}, '3100': {'n': 'Гроза личей'}})
        header = dict(cid=112, patch='16.23', queue=420, lane='middle')
        page = self.build['runes']
        summary = {'runes': {'set': {'pri': page[:4], 'sec': page[4:], 'mod': self.build['shards']}},
                   'sums': {'ids': [4, 12]}}
        raw = {'response': {'valid': True}, 'header': header, 'summary': {'pick': summary},
               'builtBootSet3': [['3100_3020_3157', 60, 10, 40]]}
        args = self.catalog, 'Viktor', 'MIDDLE', 112
        with patch.object(worker, 'get_json', return_value=raw) as get:
            options = worker.load_specialists(*args)
            self.assertEqual([item['id'] for item in options['otp:1']['items']], [3100, 3020, 3157])
            self.assertIn('мейнеры', options['otp:1']['source'])
            self.assertEqual(get.call_args.args[0], 'https://a1.lolalytics.com/mega/?ep=build-full&v=1&patch=16.23'
                             '&c=viktor&lane=middle&tier=1trick&queue=ranked&region=euw')
            for supplied in (dict(tier='1trick', region='euw'), dict(tier='B'), dict(tier='S+', region='EUW')):
                raw['header'] = dict(header, **supplied)
                self.assertIn('otp:1', worker.load_specialists(*args))
            for wrong in (dict(patch='16.22'), dict(cid=245), dict(lane='top'), dict(queue=450),
                          dict(region='kr'), dict(tier='emerald_plus'), dict(tier='emerald_plus', region='kr')):
                with self.subTest(wrong=wrong):
                    raw['header'] = dict(header, **wrong)
                    self.assertEqual(worker.load_specialists(*args), {})
            raw.update(header=dict(header, tier='B'), filters={'tier': 'emerald_plus'})
            self.assertEqual(worker.load_specialists(*args), {})
            self.assertIsNotNone(worker.read_build_response(*args))
            del raw['filters']
            raw.update(header=header, response={'valid': False})
            self.assertEqual(worker.load_specialists(*args), {})

    def test_known_game_version_without_riot_pages_blocks_visible_external_build(self):
        self.client.game_version.return_value = '16.22'
        self.client.recommended_pages.return_value = []
        self.companion.update_riot_build(self.companion.build_key, 100)
        self.companion.riot_job[1].result(timeout=2)
        self.companion.update_riot_build(self.companion.build_key, 101)
        result = self.companion.recommendation_state()
        self.assertEqual(result['state'], 'unavailable')
        self.assertEqual(result.get('gamePatch'), '16.22')
        self.assertFalse(self.companion.visible_builds()['pick']['compatibility']['parts']['runes']['ok'])

    def test_confirmed_game_patch_survives_riot_retry_on_same_connection(self):
        self.client.game_version.side_effect = [
            '16.22', unavailable(self),
        ]
        self.client.recommended_pages.return_value = []
        for now in (100, 132):
            self.companion.update_riot_build(self.companion.build_key, now)
            self.companion.riot_job[1].result(timeout=2)
            self.companion.update_riot_build(self.companion.build_key, now + 1)
        self.assertEqual(self.companion.recommendation_state()['gamePatch'], '16.22')
        self.companion.clear_build()
        self.assertEqual(self.companion.recommendation_state()['gamePatch'], '16.22')
        self.client.port, self.client.token = 5678, 'другой секрет'
        self.assertIsNone(self.companion.recommendation_state()['gamePatch'])

    def test_reserve_can_be_ready_with_all_parts_blocked_by_patch(self):
        self.client.game_version.return_value = '16.22'
        self.client.recommended_pages.return_value = [recommended_page()]
        self.companion.build = None
        self.companion.update_riot_build(self.companion.build_key, 100)
        self.companion.riot_job[1].result(timeout=2)
        self.companion.update_riot_build(self.companion.build_key, 101)
        state = self.companion.recommendation_state()
        self.assertEqual(state['state'], 'ready')
        self.assertTrue(state['active'])
        self.assertEqual(state['availableParts'], [])
        self.assertEqual(state.get('gamePatch'), '16.22')
        self.assertNotIn('секрет', json.dumps(state, ensure_ascii=False))

    def test_changed_connection_discards_ready_reserve(self):
        ready = Future()
        ready.set_result(({'riot': self.build}, '16.22'))
        with patch.object(self.companion.riot_executor, 'submit', return_value=ready):
            self.companion.update_riot_build(self.companion.build_key, 100)
        self.client.port, self.client.token = 5678, 'другой секрет'
        waiting = Future()
        with patch.object(self.companion.riot_executor, 'submit', return_value=waiting):
            self.companion.update_riot_build(self.companion.build_key, 101)
        self.assertFalse(self.companion.riot_build)
        self.assertIsNone(self.companion.recommendation_state().get('gamePatch'))


def spell_feed():
    return {'data': {
        'SummonerFlash': {'key': '4', 'modes': ['CLASSIC', 'ARAM']},
        'SummonerSnowball': {'key': '32', 'modes': ['ARAM']},
    }}


class RiotLoadTests(unittest.TestCase):
    def setUp(self):
        self.catalog = {'patch': '16.23.1', 'ids': {'112': 'Viktor'}}
        self.client = LCU()
        self.client.port, self.client.token = '1234', 'test-secret'

    def load(self):
        return load_riot_build(self.catalog, self.client, 'Viktor', 'MIDDLE', 112)

    def test_version_http_error_does_not_discard_valid_pages(self):
        responses = [unavailable(self), [recommended_page()]]
        with patch('lcu._req', side_effect=responses):
            builds, version = self.load()
        self.assertIn('riot', builds)
        self.assertIsNone(builds['riot']['patch'])
        self.assertIsNone(version)

    def test_recommendations_http_error_does_not_discard_known_version(self):
        responses = ['16.22.1', unavailable(self)]
        with patch('lcu._req', side_effect=responses):
            self.assertEqual(self.load(), ({}, '16.22'))

    def test_changed_connection_during_either_read_discards_result(self):
        for changed_during in ('/game-version', '/map/11'):
            with self.subTest(changed_during=changed_during):
                self.client.port, self.client.token = '1234', 'test-secret'

                def response(url, method, data, token, **kwargs):
                    if url.endswith(changed_during):
                        self.client.port, self.client.token = '5678', 'another-test-secret'
                    return '16.22.1' if url.endswith('/game-version') else [recommended_page()]

                with patch('lcu._req', side_effect=response):
                    self.assertEqual(self.load(), ({}, None))


if __name__ == '__main__':
    unittest.main()
