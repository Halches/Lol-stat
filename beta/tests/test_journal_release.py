"""Native journal/API preservation checks; no client or user settings."""
import unittest
from unittest.mock import patch
import test_desktop_audit as desktop_checks
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox

try:
    from desktop.journal_pages import champion_rows
except ModuleNotFoundError as error:
    if error.name != 'desktop.journal_pages':
        raise
    champion_rows = lambda _rows: None


def matches():
    return [dict(id=f'EUW1_{i+1}', champion='Ари' if i % 2 else 'Виктор',
                 portrait='Ahri' if i % 2 else 'Viktor', win=i % 3 != 0,
                 kda=[i % 5, 2, 4], cs=160, duration=1200, damage=15000,
                 queue=420 if i % 2 else 440, playedAt=1795700000000-i*3600000,
                 assetVersion='16.23.1') for i in range(24)]


class JournalReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            desktop_checks.DesktopAuditTests.setUpClass()
        cls.app=QApplication.instance()

    def window(self):
        images=patch.object(desktop_checks.qt.Artwork,'image',return_value=desktop_checks.QPixmap())
        images.start();self.addCleanup(images.stop)
        window=desktop_checks.DesktopAuditTests.window(self)
        window.snapshot={'phase':'Lobby','home':True,'homeProfile':{
            'profile':{'riot':'Demo#EUW'},'ranks':{},'weekly':{},'trend':{},'month':{},
            'matches':matches(),'historyAvailable':True,'historyHasMore':False}}
        window.show();window.paint_snapshot();self.app.processEvents()
        return window

    def good(self,window,method,**parameters):
        response=window.automation.dispatch(dict(method=method,**parameters))
        self.assertTrue(response['ok'],response)
        self.app.processEvents()
        return response['result']

    def test_champion_statistics_keep_unknown_outcomes_unknown(self):
        data=[dict(id='a',portrait='Ahri',champion='Ари',win=True),
              dict(id='b',portrait='Ahri',champion='Ари',win=None),
              dict(id='c',portrait='Ahri',champion='Ари',win=False)]
        rows=champion_rows(data)
        self.assertIsNotNone(rows)
        self.assertEqual((rows[0]['games'],rows[0]['wins'],rows[0]['losses']), (3,1,1))
        self.assertEqual(rows[0]['winrate'],50)
        self.assertIsNone(rows[0]['kda'])
        self.assertIsNone(data[1]['win'])

    def test_new_pages_do_not_replace_existing_production_functions(self):
        window=self.window()
        self.assertTrue({'overview','history','builds','assistant','settings','updates','champions','overlays'} <= set(window.home_views))
        for page in ('champions','overlays','builds','assistant','settings','updates','overview'):
            self.good(window,'click',control='menu_'+page)
            self.assertEqual(window.home_page,page)
        controls=window.automation.registry.collect()
        for key in ('import_build','import_spells','assistant_enabled','overlay_theme','update_action',
                    'history_filter_champion','history_filter_result','history_filter_queue','overview_period'):
            self.assertIn(key,controls)

    def test_champion_navigation_and_filters_are_available_through_api(self):
        window=self.window()
        self.good(window,'click',control='menu_champions')
        self.good(window,'click',control='champion_ahri_matches')
        self.assertEqual(window.home_page,'history')
        self.assertEqual(window.match_history.filter_champion.text(),'Ahri')
        self.good(window,'set',control='history_filter_result',value='win')
        self.good(window,'set',control='history_filter_queue',value=420)
        state=self.good(window,'read',model='history',limit=100)['data']
        self.assertEqual(len(state['matches']),24)  # legacy read stays unfiltered
        self.assertEqual(state['filters']['queue'],420)
        self.assertTrue(all(row['portrait']=='Ahri' and row['win'] is True for row in state['filteredMatches']))
        rejected=window.automation.dispatch(dict(method='set',control='history_filter_queue',value='420'))
        self.assertFalse(rejected['ok'])

    def test_summary_period_has_readable_results_and_rejects_invalid_values(self):
        window=self.window()
        self.good(window,'set',control='overview_period',value='recent')
        summary=self.good(window,'read',model='summary')['data']
        self.assertEqual(summary['games'],20)
        self.good(window,'set',control='overview_period',value='all')
        summary=self.good(window,'read',model='summary')['data']
        self.assertEqual(summary['games'],24)
        rejected=window.automation.dispatch(dict(method='set',control='overview_period',value='month'))
        self.assertFalse(rejected['ok'])

    def test_legacy_custom_game_cannot_leak_through_filters_statistics_or_api(self):
        from test_match_privacy import NOW, old_profile
        window = self.window()
        window.snapshot['homeProfile'] = old_profile()
        window.paint_snapshot()
        self.app.processEvents()
        self.good(window, 'click', control='menu_history')
        history = self.good(window, 'read', model='history')['data']
        self.assertEqual(history['loaded'], 1)
        self.assertEqual([m['id'] for m in history['matches']], ['EUW1_5'])
        self.assertEqual(history['filteredMatches'], history['matches'])
        self.assertEqual(history['filteredSummary']['games'], 1)
        self.assertNotIn('history_match_EUW1_99_review', window.automation.registry.collect())
        self.assertFalse(window.automation.dispatch(dict(method='set', control='history_filter_queue', value=0))['ok'])
        self.assertFalse(window.automation.dispatch(dict(method='click', control='history_match_EUW1_99_review',
                                                        allowHidden=True))['ok'])
        profile = self.good(window, 'read', model='profile')['data']
        self.assertEqual(profile['month']['days'], {NOW.day: 1})
        self.assertEqual(profile['journalSummary']['wins'], 1)
        self.assertEqual(self.good(window, 'read', model='summary')['data']['games'], 1)
        self.good(window, 'click', control='menu_champions')
        champions = self.good(window, 'read', model='champions')['data']
        self.assertEqual(champions['loaded'], 1)
        self.assertEqual([row['champion'] for row in champions['selection']['rows']], ['Ahri'])
        self.good(window, 'select', control='champions_section', value='synergy')
        synergy = self.good(window, 'read', model='champions')['data']['selection']['rows']
        self.assertEqual([(r['champion'], r['ally']) for r in synergy], [('Ahri', 'Viktor')])

    def test_history_api_never_adds_filtered_rows_from_a_previous_profile(self):
        window=self.window()
        window.snapshot['homeProfile']={'profile':{'riot':'Other#EUW'},'matches':[],
                                        'historyAvailable':False,'historyHasMore':False}
        history=self.good(window,'read',model='history')['data']
        self.assertEqual(history['matches'],[])
        self.assertEqual(history['filteredMatches'],[])
        self.assertEqual(history['filters']['loaded'],0)

    def test_overlay_controls_keep_values_when_moved_between_old_and_new_pages(self):
        window=self.window()
        original=window.overlays.preferences
        self.good(window,'click',control='menu_overlays')
        self.good(window,'set',control='overlay_scale',value=125)
        self.assertIs(original.parentWidget(),window.overlays_page)
        self.good(window,'click',control='menu_settings')
        self.assertIs(original.parentWidget(),window.settings_panel)
        self.assertEqual(window.overlays.desktop_scale.value(),125)

    def test_gallery_switch_and_settings_follow_profile_without_touching_other_cards(self):
        w = self.window()
        self.good(w, 'click', control='menu_overlays')
        gallery = w.overlays.gallery
        self.assertFalse(gallery.atlas.isNull())
        self.assertEqual(set(gallery.tiles), set(w.overlays.desktop))
        self.assertEqual(gallery.columns, 3)
        self.good(w, 'set', control='overlay_metrics', value=False)
        self.assertFalse(w.overlays.in_game['metrics'].isChecked())
        self.assertEqual(w.overlays.desktop['metrics'].text(), 'Выключено')
        self.good(w, 'click', control='overlay_configure_metrics')
        self.good(w, 'set', control='overlay_card_opacity', value=75)
        settings = self.good(w, 'read', model='overlays')['data']['settings']
        self.assertEqual(settings['selectedCard'], 'metrics')
        self.assertEqual(settings['cards']['metrics']['opacity'], 75)
        self.assertEqual(gallery.previews['metrics'].opacity, .75)
        self.assertTrue(settings['cards']['objectives']['enabled'])
        role = w.overlays.preferences_model.profile.itemData(1)
        self.good(w, 'select', control='overlay_profile', value=role)
        self.good(w, 'set', control='overlay_metrics', value=True)
        self.good(w, 'select', control='overlay_profile', value='common')
        self.assertFalse(w.overlays.desktop['metrics'].isChecked())
        self.good(w, 'click', control='overlay_back_to_cards')
        w.resize(670, 720)
        for _ in range(5):
            self.app.processEvents()
        self.assertLess(gallery.columns, 3)
        self.assertEqual(w.scroll.horizontalScrollBar().maximum(), 0)
        rejected = w.automation.dispatch(dict(method='select', control='overlay_card', value='invalid'))
        self.assertFalse(rejected['ok'])
        self.assertEqual(w.overlays.preferences_model.target.currentData(), 'metrics')

    def test_menu_sections_read_mastery_synergy_and_only_selected_mode(self):
        w = self.window()
        profile = dict(w.snapshot['homeProfile'], mastery=[dict(champion='Ahri', name='Ари', level=7, points=98765)],
                       matches=[dict(row, allies=['Lux']) for row in matches()])
        w.snapshot['homeProfile'] = profile
        w.paint_snapshot()
        self.good(w, 'select', control='menu_champions_section', value='mastery')
        self.assertEqual(w.home_page, 'champions')
        selected = lambda: self.good(w, 'read', model='champions')['data']['selection']
        self.assertEqual(selected()['rows'][0]['points'], 98765)
        self.good(w, 'select', control='champions_section', value='synergy')
        self.assertEqual({(row['ally'], row['games']) for row in selected()['rows']}, {('Lux', 12)})
        self.good(w, 'select', control='champions_section', value='ranked')
        self.assertEqual([row['champion'] for row in selected()['rows']], ['Ahri'])
        self.assertEqual(w.mode_menus['champions'].currentData(), 'ranked')
        self.good(w, 'click', control='champion_ahri_matches')
        self.assertEqual(w.match_history.filter_queue.currentData(), 420)
        self.good(w, 'select', control='menu_champions_section', value='mastery')
        w.snapshot['homeProfile'] = {'matches': [], 'profile': {'riot':'Другой#EUW'}}
        w.paint_snapshot()
        self.assertEqual(selected()['rows'], [])

    def test_tiers_local_search_paging_and_rejected_mode(self):
        w = self.window()
        self.good(w, 'select', control='menu_tiers_section', value='arena3')
        self.assertEqual(w.home_page, 'tiers')
        state = lambda: self.good(w, 'read', model='tierList')['data']
        self.assertTrue(state()['personal'])
        self.assertEqual(state()['rows'], [])
        self.good(w, 'select', control='tier_list_mode', value='ranked')
        self.assertEqual(state()['rows'][0]['games'], 12)
        w.tier_list.cache['aram'] = ('Патч 16.24', [
            dict(tier='A', champion=f'Hero{i}', name=f'Игрок {i}', winrate=50, pickrate=1)
            for i in range(13)])
        self.good(w, 'select', control='tier_list_mode', value='aram')
        self.assertFalse(state()['personal'])
        self.good(w, 'click', control='tier_list_next')
        self.assertEqual(len(state()['visibleRows']), 3)
        self.good(w, 'set', control='tier_list_search', value='Игрок 12')
        self.assertEqual(state()['page'], 1)
        self.assertEqual(state()['rows'][0]['champion'], 'Hero12')
        rejected = w.automation.dispatch(dict(method='select', control='tier_list_mode', value='other'))
        self.assertFalse(rejected['ok'])
        self.assertEqual(state()['mode'], 'aram')

    def test_profile_panel_does_not_prevent_first_resize_to_compact_window(self):
        window=self.window()
        window.snapshot['homeProfile']['ranks']={'solo':{
            'state':'ranked','tier':'EMERALD','div':'IV','lp':93,'w':126,'l':101}}
        window.paint_snapshot()
        window.resize(1570,940)
        for _ in range(6):
            self.app.processEvents()
        window.resize(1160,770)
        for _ in range(6):
            self.app.processEvents()
        self.assertEqual((window.width(),window.height()),(1160,770))
        self.good(window,'scroll',control='profile_scroll',value=0)
        rejected=window.automation.dispatch(dict(method='scroll',control='profile_scroll',value=-1))
        self.assertFalse(rejected['ok'])

    def test_focusing_journal_action_reveals_it_after_scrolling(self):
        window=self.window()
        window.resize(1160,770)
        for _ in range(6):
            self.app.processEvents()
        window.scroll.verticalScrollBar().setValue(window.scroll.verticalScrollBar().maximum())
        window.nav_buttons['builds'].setFocus()
        self.app.processEvents()
        window.journal_banner.action.setFocus()
        self.app.processEvents()
        position=window.journal_banner.action.mapTo(window.scroll.viewport(),QPoint())
        self.assertGreaterEqual(position.y(),0)
        self.assertLess(position.y(),window.scroll.viewport().height())

    def settle(self):
        for _ in range(8):
            self.app.processEvents()

    def test_long_name_and_three_matches_fit_with_rank_chart_and_calendar(self):
        window = self.window()
        profile = window.snapshot['homeProfile']
        profile['profile']['riot'] = 'Ш' * 16 + '#12345'
        end = profile['matches'][0]['playedAt']
        day = 86400000
        profile.update(
            ranks={'solo': dict(state='ranked', tier='EMERALD', div='IV', lp=64, w=230, l=218),
                   'flex': dict(state='ranked', tier='GRANDMASTER', lp=1245, w=431, l=397)},
            weekly={'solo': dict(wins=7, games=20, complete=False)},
            trend={'solo': [(end - 8 * day, 2004), (end - day, 2033), (end, 2064)]},
            range=(end - 300 * day, end),
            month=dict(month=11, year=2026, today=26, days={25: 2, 26: 6}, available=True, complete=True))
        window.paint_snapshot()
        rail = window.profile_rail
        for width, height in ((1570, 940), (1160, 770), (900, 680), (1570, 940)):
            with self.subTest(width=width):
                window.resize(width, height)
                self.settle()
                self.assertEqual(window.menu_sidebar.horizontalScrollBar().maximum(), 0)
                self.assertEqual(window.scroll.horizontalScrollBar().maximum(), 0)
                self.assertTrue(rail.stats_body.isVisible())
                self.assertGreaterEqual(rail.name.height(), rail.name.heightForWidth(rail.name.width()))
                for control in (rail.queue, rail.losses, *rail.stats.values()):
                    right = control.mapTo(window.menu_sidebar.viewport(), QPoint(control.width(), 0)).x()
                    self.assertLess(right, window.menu_sidebar.viewport().width())
                rows = window.dashboard.matches.rows
                self.assertEqual(len(rows), 3)
                self.assertTrue(all(row.cs.isVisible() and row.damage.isVisible() for row in rows))
                if width == 1570:
                    last = rows[-1]
                    self.assertLessEqual(last.mapTo(window, QPoint(0, last.height())).y(), height)
        chart = window.dashboard.trend
        chart.grab()
        self.assertGreater(chart.marks[-1][0].x() - chart.marks[0][0].x(), chart.width() / 2)
        calendar = window.dashboard.activity
        calendar.grab()
        self.assertEqual(len(calendar.cells), 30)
        self.assertTrue(all(calendar.rect().contains(cell.toAlignedRect()) for cell in calendar.cells.values()))
        window.activateWindow()
        calendar.setFocus(Qt.FocusReason.TabFocusReason)
        self.settle()
        self.assertTrue(calendar.hasFocus())
        QTest.keyClick(calendar, Qt.Key.Key_Left)
        self.assertEqual(calendar.selected_day, 25)
        QTest.keyClick(calendar, Qt.Key.Key_Up)
        self.assertEqual(calendar.selected_day, 18)
        from time import time
        window.snapshot["homeProfile"]["savedAt"] = int(time())
        window.snapshot.update(phase='offline', connection=dict(state='offline', history='cached', profileCached=True))
        window.paint_snapshot()
        window.scroll.verticalScrollBar().setValue(0)
        self.settle()
        self.assertTrue(window.dashboard.retry.isVisible())
        self.assertLessEqual(last.mapTo(window, QPoint(0, last.height())).y(), window.height())

    def test_profile_and_filtered_bars_use_known_outcomes_of_the_current_account(self):
        window = self.window()
        profile = window.snapshot['homeProfile']
        profile['matches'][1]['win'] = None
        profile['ranks']['flex'] = dict(state='ranked', tier='GOLD', div='II', lp=33)
        window.paint_snapshot()
        self.good(window, 'select', control='profile_rank_queue', value='flex')
        rail = window.profile_rail
        self.assertEqual(rail.rank.text(), 'Золото II')
        self.assertEqual(window.dashboard.queue.currentData(), 'flex')
        summary = self.good(window, 'read', model='profile')['data']['journalSummary']
        self.assertEqual((summary['games'], summary['resultGames']), (24, 23))
        self.assertEqual((rail.results.wins, rail.results.losses), (15, 8))
        self.assertEqual(rail.trends['kda'].values, summary['trends']['kda'])
        self.assertTrue(rail.unknown.isVisible())
        response = window.automation.dispatch(dict(method='select', control='profile_rank_queue', value='aram'))
        self.assertFalse(response['ok'])
        self.assertEqual(rail.queue.currentData(), 'flex')
        self.good(window, 'click', control='menu_history')
        self.good(window, 'set', control='history_filter_champion', value='Ahri')
        data = self.good(window, 'read', model='history', limit=1)['data']
        self.assertEqual(len(data['filteredMatches']), 1)
        self.assertEqual(data['filteredSummary']['resultGames'], 11)
        bar = window.match_history.results
        self.assertEqual((bar.wins, bar.losses), (7, 4))
        self.assertEqual(data['filteredSummary']['wins'], bar.wins)
        self.good(window, 'set', control='history_filter_champion', value='Vex')
        self.assertTrue(bar.isHidden())
        window.snapshot['homeProfile'] = {}
        window.paint_snapshot()
        self.assertTrue(rail.stats_body.isHidden())
        self.assertIsNone(self.good(window, 'read', model='profile')['data']['journalSummary'])

    def test_manually_expanded_menu_does_not_clip_settings_or_coach_at_minimum_width(self):
        window = self.window()
        window.resize(670, 770)
        self.good(window, 'click', control='navigation_toggle')
        for page in ('overlays', 'settings', 'coach', 'history', 'champions', 'overview'):
            self.good(window, 'click', control='menu_' + page)
            self.settle()
            self.assertEqual(window.scroll.horizontalScrollBar().maximum(), 0, page)
            for box in window.scroll.findChildren(QCheckBox):
                if box.isVisible():
                    self.assertGreaterEqual(box.width(), box.minimumSizeHint().width(), box.text())
            if page == 'coach':
                goal = window.coach.goal
                for i in range(goal.count()):
                    self.assertGreater(goal.width(), goal.fontMetrics().horizontalAdvance(goal.itemText(i)) + 34)


if __name__=='__main__':
    unittest.main()
