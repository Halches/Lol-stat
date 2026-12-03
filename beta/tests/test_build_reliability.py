"""Резерв источника и безопасный импорт в действующем приложении v3."""
import copy
import unittest
from concurrent.futures import Future
from unittest.mock import Mock, patch

from desktop.worker import Companion


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.catalog = {'patch': '16.23.1', 'ids': {'112': 'Viktor'},
                        'names': {'Viktor': 'Виктор'}, 'items': {'3157': {'n': 'Жоня', 'maps': {'11': True}}}}
        self.client = Mock(port=1234, token='секрет')
        self.client.region.return_value = 'EUW'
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

    def test_known_old_patch_blocks_every_client_write(self):
        self.build['patch'] = '16.22'
        result = self.export()
        self.assertIn('патч', ' '.join(result['results']).lower())
        self.client.set_runes.assert_not_called()
        self.client.set_items.assert_not_called()
        self.client.set_spells.assert_not_called()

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
        old.set_result({'riot': self.build})
        self.assertIsNone(self.companion.riot_job)
        self.assertFalse(self.companion.riot_build)

    def test_reserve_runs_independently_while_external_request_is_waiting(self):
        waiting = Future()
        ready = Future()
        ready.set_result({'riot': dict(self.build, source='Riot', riotFallback=True)})
        self.companion.build = None
        self.companion.build_job = self.companion.build_key, waiting
        with patch.object(self.companion.riot_executor, 'submit', return_value=ready) as submit:
            self.companion.update_riot_build(self.companion.build_key, 100)
            self.companion.update_riot_build(self.companion.build_key, 101)
        self.assertEqual(submit.call_count, 1)
        self.assertIn('riot', self.companion.available_builds())
        self.assertFalse(waiting.done())

    def test_changed_connection_discards_ready_reserve(self):
        ready = Future()
        ready.set_result({'riot': self.build})
        with patch.object(self.companion.riot_executor, 'submit', return_value=ready):
            self.companion.update_riot_build(self.companion.build_key, 100)
        self.client.port, self.client.token = 5678, 'другой секрет'
        waiting = Future()
        with patch.object(self.companion.riot_executor, 'submit', return_value=waiting):
            self.companion.update_riot_build(self.companion.build_key, 101)
        self.assertFalse(self.companion.riot_build)


if __name__ == '__main__':
    unittest.main()
