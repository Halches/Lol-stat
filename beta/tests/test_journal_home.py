"""Native journal summaries and history filters, without LCU or image requests."""
import copy
import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication
from home import Dashboard, MatchList


class EmptyArtwork(QObject):
    changed = Signal()

    def image(self, _url):
        return QPixmap()


def match(number):
    return dict(id=f"EUW1_{number}", champion="Виктор", portrait="Viktor", queue=420,
                win=True, kda=[4, 2, 6], cs=180, duration=1800, playedAt=number * 1000,
                damage=12000)


class JournalHomeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.artwork = EmptyArtwork()
        self.reviewed = []

    def dashboard(self, rows, **extra):
        widget = Dashboard(self.artwork, self.reviewed.append, lambda: None, lambda: None)
        self.addCleanup(widget.close)
        widget.populate(dict(matches=rows, historyAvailable=True, **extra))
        return widget

    def history(self, rows, has_more=False, **options):
        widget = MatchList(self.artwork, self.reviewed.append, **options)
        self.addCleanup(widget.close)
        widget.populate(rows, True, has_more)
        return widget

    def test_summary_aggregates_valid_samples_without_turning_unknown_data_into_zero(self):
        # Removing sample validation would make the unknown loss/CS/KDA count as real data.
        rows = [match(3), dict(match(2), win=False, kda=[2, 0, 3], cs=120, duration=1200),
                dict(match(1), win=None, kda=[None, 2, 1], cs=None, duration=None)]
        widget = self.dashboard(rows, historyHasMore=True)
        self.assertTrue(hasattr(widget, "summary_model"), "dashboard must export its real-data summary")
        model = widget.summary_model()
        self.assertEqual((model["games"], model["wins"], model["losses"], model["resultGames"]), (3, 1, 1, 2))
        self.assertEqual(model["winrate"], 50.0)
        self.assertEqual((model["kda"], model["kdaGames"]), (7.5, 2))
        self.assertEqual((model["cs"], model["csPerMinute"], model["csGames"]), (150.0, 6.0, 2))
        self.assertTrue(model["hasMore"])
        self.assertEqual(model["trends"]["win"], [None, False, True])
        self.assertEqual(model["trends"]["kda"], [None, 5.0, 5.0])

    def test_recent_period_caps_at_twenty_and_all_reads_do_not_change_selected_period(self):
        # Slicing after aggregation or mutating the selected period breaks this boundary.
        rows = [dict(match(n), win=n < 20) for n in range(23)]
        before = copy.deepcopy(rows)
        widget = self.dashboard(rows)
        self.assertTrue(hasattr(widget, "summary_model"), "dashboard must export its real-data summary")
        self.assertEqual(widget.summary_model()["games"], 20)
        all_rows = widget.summary_model(period="all")
        self.assertEqual((all_rows["games"], all_rows["wins"], all_rows["losses"]), (23, 20, 3))
        self.assertEqual(len(all_rows["trends"]["kda"]), 20)
        self.assertEqual(widget.summary_period.currentData(), "recent")
        widget.summary_period.setCurrentIndex(widget.summary_period.findData("all"))
        self.assertEqual(widget.summary_model()["games"], 23)
        self.assertEqual(rows, before)

    def test_empty_or_invalid_metrics_remain_null_with_zero_sample_counts(self):
        # Unknown metrics must never become convincing zero-valued statistics.
        widget = self.dashboard([dict(match(1), win=1, kda=[True, -1, 3], cs=-1, duration=0)])
        self.assertTrue(hasattr(widget, "summary_model"), "dashboard must export its real-data summary")
        model = widget.summary_model()
        self.assertEqual((model["resultGames"], model["kdaGames"], model["csGames"]), (0, 0, 0))
        for field in ("winrate", "kda", "cs", "csPerMinute"):
            self.assertIsNone(model[field], field)
        widget.populate({})
        self.assertEqual(widget.summary_model()["games"], 0)
        self.assertIsNone(widget.summary_model()["kda"])

    def test_cs_rate_uses_only_timed_samples_and_weights_by_actual_duration(self):
        # Averaging per-match rates or imputing missing durations produces a different answer.
        rows = [dict(match(3), cs=100, duration=600), dict(match(2), cs=100, duration=1800),
                dict(match(1), cs=400, duration=None)]
        widget = self.dashboard(rows)
        model = widget.summary_model()
        self.assertEqual((model["cs"], model["csGames"]), (200.0, 3))
        self.assertEqual((model["csPerMinute"], model["csPerMinuteGames"]), (5.0, 2))
        self.assertEqual(model["trends"]["csPerMinute"], [None, 100 / 30, 10.0])

    def test_filter_queue_options_follow_loaded_data_and_retire_hidden_match_actions(self):
        # A stale removed card must not leave an active semantic review action behind.
        widget = self.history([match(1), dict(match(2), queue=440)])
        old = widget.rows[0]
        self.assertEqual([widget.filter_queue.itemData(i) for i in range(widget.filter_queue.count())], ["all", 420, 440])
        widget.filter_queue.setCurrentIndex(widget.filter_queue.findData(440))
        self.assertEqual([row.match_id for row in widget.rows], ["EUW1_2"])
        self.assertTrue(old.property("automationRetired"))
        widget.populate([dict(match(3), queue=450)], True, False)
        self.assertEqual(widget.filter_queue.currentData(), "all")
        self.assertEqual([widget.filter_queue.itemData(i) for i in range(widget.filter_queue.count())], ["all", 450])
        self.assertEqual([row.match_id for row in widget.rows], ["EUW1_3"])

    def test_combined_filters_keep_source_and_reviews_and_accept_champion_keys(self):
        # Filtering source in place would lose rows and make later clear/pagination destructive.
        rows = [match(1), dict(match(2), win=False), dict(match(3), queue=440),
                dict(match(4), champion="Ари", portrait="Ahri")]
        before = copy.deepcopy(rows)
        widget = self.history(rows)
        self.assertTrue(hasattr(widget, "filter_state"), "history must expose filter state")
        widget.set_champion_filter("viktor")
        widget.filter_result.setCurrentIndex(widget.filter_result.findData("win"))
        widget.filter_queue.setCurrentIndex(widget.filter_queue.findData(420))
        self.assertEqual([row.match_id for row in widget.rows], ["EUW1_1"])
        state = widget.filter_state()
        self.assertEqual((state["champion"], state["result"], state["queue"]), ("viktor", "win", 420))
        self.assertEqual((state["loaded"], state["matched"], state["shown"]), (4, 1, 1))
        widget.rows[0].review.click()
        self.assertEqual(self.reviewed, ["EUW1_1"])
        widget.set_champion_filter("")
        widget.filter_result.setCurrentIndex(0)
        widget.filter_queue.setCurrentIndex(0)
        self.assertEqual([row.match_id for row in widget.rows], ["EUW1_1", "EUW1_2", "EUW1_3", "EUW1_4"])
        self.assertEqual(widget.matches, before)
        self.assertEqual(rows, before)

    def test_sparse_filter_requests_beyond_loaded_source_and_keeps_new_results(self):
        # A filtered empty page must increase the worker request beyond all loaded rows in one click.
        rows = [match(n) for n in range(36)]
        widget = self.history(rows, has_more=True)
        self.assertTrue(hasattr(widget, "filter_state"), "history must expose filter state")
        widget.set_champion_filter("Ahri")
        self.assertEqual(widget.rows, [])
        self.assertFalse(widget.more.isHidden())
        widget.more.click()
        self.assertGreater(widget.limit, 36)
        widget.populate(rows + [dict(match(37), champion="Ари", portrait="Ahri")], True, True)
        self.assertEqual([row.match_id for row in widget.rows], ["EUW1_37"])
        self.assertTrue(widget.filter_state()["hasMore"])
        self.assertEqual(widget.filter_state()["loaded"], 37)

    def test_incremental_filtered_pages_keep_twelve_rows_and_overview_keeps_three(self):
        # Showing every matching row at once or sharing history pagination with overview loses these limits.
        rows = [match(n) for n in range(27)]
        history = self.history(rows)
        self.assertTrue(hasattr(history, "filter_state"), "history must expose filter state")
        history.set_champion_filter("Вик")
        self.assertEqual(len(history.rows), 12)
        history.more.click()
        self.assertEqual(len(history.rows), 24)
        history.more.click()
        self.assertEqual(len(history.rows), 27)
        self.assertTrue(history.more.isHidden())
        overview = self.history(rows, overview=True, open_history=lambda: None, open_latest=lambda: None)
        overview.show_more()
        self.assertEqual(len(overview.rows), 3)
        self.assertTrue(overview.more.isHidden())

    def test_external_profile_preserves_both_rank_cards_and_profile_fields(self):
        # Moving the profile into the rail must leave rank season/weekly information present.
        widget = self.dashboard([], profile={"riot": "Player#EUW"}, ranks={"solo": {"tier": "GOLD"}, "flex": {"tier": "SILVER"}})
        self.assertTrue(hasattr(widget, "set_profile_external"), "dashboard must support the shared profile rail")
        widget.set_profile_external(True)
        widget.reflow(1000)
        self.assertTrue(widget.profile.isHidden())
        self.assertTrue(all(not rank.isHidden() for rank in widget.ranks.values()))
        self.assertEqual(widget.profile.name.text(), "Player")
        widget.set_profile_external(False)
        self.assertFalse(widget.profile.isHidden())


if __name__ == "__main__":
    unittest.main()
