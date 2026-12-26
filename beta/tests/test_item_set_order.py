import copy
import unittest
from unittest.mock import Mock

from core import lola_item_sets
from lcu import ITEM_SETS_CHANGED, LCU


class ShopImportTests(unittest.TestCase):
    def setUp(self):
        self.client = LCU()
        self.personal = dict(title='Мой набор', uid='personal', sortrank=0,
                             preferredItemSlots=[{'id': '1001', 'preferredItemSlot': 1}],
                             blocks=[{'type': 'Старт', 'items': [{'id': '1001', 'count': 1}]}])
        self.other = dict(title='LoL Helper заметки', uid='notes', sortrank=2)
        self.old = dict(title='LoL Helper: старая', uid='existing-helper', sortrank=0)
        self.collection = dict(accountId=7, timestamp=42, itemSets=[self.personal, self.old, self.other])
        self.calls = []

        def call(path, method='GET', body=None):
            self.assertEqual(path, '/lol-item-sets/v1/item-sets/7/sets')
            self.calls.append(method)
            if method == 'GET':
                return copy.deepcopy(self.collection)
            self.assertEqual(method, 'PUT')
            self.collection = copy.deepcopy(body)

        self.client.call = call
        self.builds = [('Ари: винрейт', [('Старт', [1056])]), ('Ари: популярная', [('Старт', [2031])])]

    def test_new_sets_appended_without_priority_and_replaced_in_place(self):
        self.assertTrue(self.client.set_items(7, 103, self.builds, None))
        *personal, first, second = self.collection['itemSets']
        self.assertEqual(first['title'], 'LoL Helper: Ари: винрейт')
        self.assertNotEqual(first['uid'], self.old['uid'])
        self.assertEqual(second['title'], 'LoL Helper: Ари: популярная')
        self.assertEqual(personal, [self.personal, self.old, self.other])
        for page in (first, second):
            self.assertNotIn('sortrank', page)
            self.assertNotIn('priority', page)
        self.assertEqual(self.calls, ['GET', 'GET', 'PUT', 'GET'])
        self.assertEqual(self.collection['timestamp'], 42)
        self.calls.clear()
        self.assertTrue(self.client.set_items(7, 103, self.builds, None))
        self.assertEqual(self.calls, ['GET'])
        self.assertTrue(self.client.set_items(7, 103, self.builds[::-1], None))
        updated = self.collection['itemSets'][-2:]
        self.assertEqual([p['uid'] for p in updated], [first['uid'], second['uid']])
        self.assertEqual(updated[0]['blocks'][0]['items'][0]['id'], '2031')
        self.assertTrue(self.client.set_items(7, 105, 'Физз', [('Старт', [1054])]))
        self.assertEqual([p['uid'] for p in self.collection['itemSets']], ['personal', 'existing-helper', 'notes', first['uid']])
        self.assertEqual(self.collection['itemSets'][-1]['associatedChampions'], [105])

    def test_personal_page_with_helper_title_survives_repeat_import(self):
        self.assertTrue(self.client.set_items(7, 103, self.builds, None))
        mine = dict(self.personal, uid='copy', title='LoL Helper: мой запасной', sortrank=5)
        self.collection['itemSets'].append(mine)
        self.assertTrue(self.client.set_items(7, 103, self.builds[::-1], None))
        self.assertEqual(self.collection['itemSets'][-1], mine)

    def test_unowned_legacy_uids_are_preserved_even_for_identical_old_templates(self):
        popular = dict(start=[1055], core=[6676, 3031], i4=[], i5=[], i6=[])
        win = dict(popular, core=[3094, 3031], n_core=81, wr_core=58.1)
        builds = lola_item_sets({'pick': popular, 'win': win}, 'Джин')[::-1]

        def legacy(uid, build, champ=202, **changes):
            name, groups = build
            return dict({'uid': uid, 'title': f'LoL Helper: {name}', 'associatedChampions': [champ],
                         'associatedMaps': [12], 'type': 'custom', 'map': 'any', 'mode': 'any',
                         'startedFrom': 'blank', 'sortrank': 0,
                         'blocks': [{'type': label, 'items': [{'id': str(item), 'count': 1} for item in items]}
                                    for label, items in groups if items]}, **changes)

        customized = legacy('customized', builds[0], preferredItemSlots=self.personal['preferredItemSlots'])
        renamed = legacy('renamed', builds[0], title='LoL Helper: запасной Джин')
        manual = legacy('manual', builds[0], blocks=self.personal['blocks'])
        other_champion = legacy('other-champion', ('Ари: популярная', builds[1][1]), champ=103)
        other_app = legacy('other-app', builds[1], title='Mobalytics: Джин')
        personal = [self.personal, customized, renamed, manual, other_champion, other_app]
        personal.extend([legacy('old-win', builds[0]), legacy('old-popular', builds[1]), legacy('older-win', builds[0])])
        self.collection['itemSets'] = copy.deepcopy(personal)
        self.assertTrue(self.client.set_items(7, 202, builds, None, 12))
        *saved_personal, first, second = self.collection['itemSets']
        self.assertEqual([first['title'], second['title']], ['LoL Helper: Джин: лучший винрейт',
                                                            'LoL Helper: Джин: популярная'])
        self.assertEqual(first['associatedMaps'], [12])
        self.assertEqual(saved_personal, personal)
        self.calls.clear()
        self.assertTrue(self.client.set_items(7, 202, builds, None, 12))
        self.assertEqual(self.calls, ['GET'])

    def test_copy_with_custom_core_and_generated_title_survives_replacement_and_repeat(self):
        pick = dict(start=[1055], core=[6676, 3031], i4=[], i5=[], i6=[])
        builds = lola_item_sets({'pick': pick, 'win': None}, 'Джин')
        before = copy.deepcopy(self.collection['itemSets'])
        self.assertTrue(self.client.set_items(7, 202, builds, None))
        helper = self.collection['itemSets'][-1]
        custom = copy.deepcopy(helper)
        custom['uid'] = 'manual-copy'
        custom['blocks'][1]['items'][0]['id'] = '3094'
        self.collection['itemSets'].append(custom)
        self.assertTrue(self.client.set_items(7, 202, builds, None))
        # При изменении состава сборки проверяем также тело реального PUT.
        pick['core'] = [6676, 3094]
        changed = lola_item_sets({'pick': pick, 'win': None}, 'Джин')
        self.assertTrue(self.client.set_items(7, 202, changed, None))
        self.assertEqual(self.calls.count('PUT'), 2)
        saved = self.collection['itemSets']
        self.assertEqual([p for p in saved if p.get('uid') != helper['uid']], before + [custom])
        self.assertEqual([p['uid'] for p in saved].count(helper['uid']), 1)

    def test_late_changes_cancel_import_even_if_revision_unchanged(self):
        for change in ('add', 'rename', 'remove', 'revision'):
            with self.subTest(change=change):
                self.calls.clear()
                def adjust():
                    pages = self.collection['itemSets']
                    if change == 'add':
                        pages.append(dict(uid='personal2', title='Ещё один набор'))
                    elif change == 'rename':
                        pages[0]['title'] = 'Мой новый заголовок'
                    elif change == 'remove':
                        pages.pop()
                    else:
                        self.collection['timestamp'] += 1
                    return True
                self.assertFalse(self.client.set_items(7, 103, self.builds, None, draft_session=adjust))
                self.assertEqual(self.calls, ['GET', 'GET'])
                self.assertEqual(self.client.last_error, ITEM_SETS_CHANGED)

    def test_unreadable_current_copy_never_authorizes_write(self):
        for response in (None, {}, OSError('offline')):
            with self.subTest(response=response):
                self.client.call = Mock(side_effect=[self.collection, response])
                self.assertFalse(self.client.set_items(7, 103, self.builds, None))
                self.assertEqual(len(self.client.call.call_args_list), 2)
                self.assertTrue(all(len(call.args) == 1 for call in self.client.call.call_args_list))

    def test_repeated_client_entries_merge_only_on_same_uid_and_content(self):
        same_content = dict(self.personal, uid='independent')
        different_content = dict(self.personal, title='Мой второй набор')
        personal = [self.personal, same_content, different_content, self.other]
        self.collection['itemSets'] = [*personal, *(dict(page, sortrank=10) for page in personal)]

        self.assertTrue(self.client.set_items(7, 103, self.builds, None))

        self.assertEqual(self.collection['itemSets'][:-2], personal)

    def test_client_can_reorder_and_renumber_any_slot_before_readback_and_repeat(self):
        self.collection['itemSets'][0]['sortrank'] = 2147483647
        original = self.client.call
        written = []
        def client(path, method='GET', body=None):
            result = original(path, method, body)
            if method == 'PUT':
                written.append(copy.deepcopy(body['itemSets']))
                pages = self.collection['itemSets']
                pages.insert(1, pages.pop())
                for index, page in enumerate(pages):
                    page.update(sortrank=50-index, priority=index == 0)
            return result
        self.client.call = client
        self.assertTrue(self.client.set_items(7, 103, self.builds, None))
        self.assertEqual(written[0][0]['sortrank'], 2147483647)
        before = copy.deepcopy(self.collection['itemSets'])
        self.assertEqual(before[1]['title'], 'LoL Helper: Ари: популярная')
        self.calls.clear()
        self.assertTrue(self.client.set_items(7, 103, self.builds, None))
        self.assertEqual(self.calls, ['GET'])
        self.assertTrue(self.client.set_items(7, 103, self.builds[::-1], None))
        self.assertEqual(self.calls, ['GET', 'GET', 'GET', 'PUT', 'GET'])
        for sent, old in zip(written[-1], before, strict=True):
            for key in ('uid', 'priority', 'sortrank'):
                self.assertEqual(sent[key], old[key])
        self.assertEqual(written[-1][1]['title'], 'LoL Helper: Ари: винрейт')

    def test_no_config_and_only_one_read_on_repeat_import(self):
        from unittest.mock import patch
        with patch('builtins.open', side_effect=AssertionError), patch('io.open', side_effect=AssertionError):
            for _ in range(2):
                self.assertTrue(self.client.set_items(7, 103, self.builds, None))
        self.assertEqual(self.calls, ['GET', 'GET', 'PUT', 'GET', 'GET'])

    def test_client_block_metadata_stays_on_unchanged_collection(self):
        self.assertTrue(self.client.set_items(7, 103, self.builds, None))
        self.collection['itemSets'][-1]['blocks'][0].update(hideIfSummonerSpell='', showIfSummonerSpell='')
        self.calls.clear()
        self.assertTrue(self.client.set_items(7, 103, self.builds, None))
        self.assertEqual(self.calls, ['GET'])

    def test_first_import_into_empty_collection(self):
        self.collection['itemSets'] = []
        self.assertTrue(self.client.set_items(7, 103, self.builds, None))
        first, second = self.collection['itemSets']
        self.assertTrue(first['uid'] and second['uid'] and first['uid'] != second['uid'])

    def test_unreadable_collection_never_overwritten(self):
        for result in [None, {}, {'itemSets': None}, {'itemSets': [None]}, OSError('offline')]:
            with self.subTest(result=result):
                self.client.call = Mock(side_effect=[result])
                self.assertFalse(self.client.set_items(7, 103, self.builds, None))
                self.assertEqual(self.client.call.call_count, 1)

    def test_client_acknowledges_write_but_returns_old_collection(self):
        self.client.call = Mock(side_effect=[self.collection, self.collection, None, self.collection])
        self.assertFalse(self.client.set_items(7, 103, self.builds, None))
        self.assertIn('сохранение', self.client.last_error)

    def test_incomplete_mismatched_and_duplicate_client_records_fail_verification(self):
        self.assertTrue(self.client.set_items(7, 103, self.builds, None))
        saved = self.collection['itemSets']
        for index, change in (
                (-1, dict(title='Старая сборка')), (-1, dict(associatedMaps=[12])),
                (-1, dict(associatedChampions=[112])), (-1, dict(uid=saved[-2]['uid'])),
                (-1, dict(blocks=[None])), (-1, dict(blocks=self.personal['blocks'])),
                (0, dict(title='Потерянный набор'))):
            with self.subTest(index=index, change=change):
                damaged = copy.deepcopy(saved)
                damaged[index].update(change)
                before = {'itemSets': saved[:-2]}
                self.client.call = Mock(side_effect=[before, before, None, {'itemSets': damaged}])
                self.assertFalse(self.client.set_items(7, 103, self.builds, None))
                self.assertTrue(self.client.last_error)
                self.assertEqual(self.client.call.call_count, 4)

    def test_lost_draft_and_empty_inputs_never_write(self):
        self.assertFalse(self.client.set_items(7, 103, self.builds, None, draft_session=lambda: None))
        self.assertFalse(self.client.set_items(7, 103, [], None))
        self.assertFalse(self.client.set_items(7, 103, 'Ари', []))
        self.assertEqual(self.calls, ['GET'] * 3)
