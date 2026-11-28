"""Native journal/API preservation checks; no client or user settings."""
import unittest
from unittest.mock import patch
import test_desktop_audit as desktop_checks
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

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


if __name__=='__main__':
    unittest.main()
