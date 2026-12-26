"""Драфт при обрыве большого ответа с полной сборкой Lolalytics."""

import gzip
import json
import ssl
import unittest
from io import BytesIO
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from desktop import worker
from desktop.draft_stats import DraftStats


CATALOG = {"patch": "16.24.1", "ids": {"429": "Kalista", "89": "Leona", "103": "Ahri", "711": "Vex"},
           "names": {"Kalista": "Калиста", "Leona": "Леона", "Ahri": "Ари", "Vex": "Векс"}}
TEAM = {"response": {"valid": True}, "team_h": ["id", "wr", "d1", "d2", "pr", "n"],
        "team": {"bottom": [[429, 52.5, 1, 1.25, 5, 800]]}}
COUNTER = {"response": {"valid": True}, "stats": {"cid": 103, "lane": "middle", "defaultLane": "middle",
                                                  "vsLane": "middle"},
           "counters": [{"cid": 711, "n": 800, "vsWr": 48, "d2": -2.5}]}
URL = "https://a1.lolalytics.com/mega/?ep=build-team&v=1&patch=16.24&c=leona&lane=support"


def reply(payload, encoding="gzip"):
    stream = BytesIO(payload)
    stream.headers = {"Content-Encoding": encoding}
    return stream


class SourceTests(unittest.TestCase):
    def test_compressed_reply_when_plain_download_times_out(self):
        def download(request, timeout):
            if request.get_header("Accept-encoding") != "gzip":
                raise TimeoutError("Передача остановилась после первых 24 КБ")
            return reply(gzip.compress(json.dumps(TEAM).encode()))

        with patch.object(worker, "urlopen", download):
            try:
                actual = worker.get_json(URL)
            except TimeoutError:
                actual = None
        self.assertEqual(actual, TEAM)

    def test_transient_connection_closed_then_uncompressed_reply(self):
        with patch.object(worker, "urlopen", side_effect=[
            URLError(ssl.SSLEOFError()), reply(b'{"ok":true}', "identity")
        ]):
            try:
                actual = worker.get_json(URL)
            except URLError:
                actual = None
        self.assertEqual(actual, {"ok": True})

    def test_partial_body_is_discarded_and_downloaded_again(self):
        short = reply(b'{"ok":false}', "identity")
        short.length = 20
        for partial in (short, reply(gzip.compress(b'{"ok":false}')[:-4])):
            with self.subTest(partial=partial), patch.object(worker, "urlopen", side_effect=[
                    partial, reply(gzip.compress(b'{"ok":true}'))]) as get:
                self.assertEqual(worker.get_json(URL), {"ok": True})
                self.assertEqual(get.call_count, 2)

    def test_second_outage_stops_and_other_hosts_keep_single_attempt(self):
        for url, attempts in ((URL, 2), ("https://ddragon.leagueoflegends.com/api/versions.json", 1)):
            with self.subTest(url=url), patch.object(worker, "urlopen", side_effect=TimeoutError()) as get:
                with self.assertRaises(TimeoutError):
                    worker.get_json(url)
                self.assertEqual(get.call_count, attempts)

    def test_no_retry_on_http_or_certificate_error(self):
        rate_limited = HTTPError(URL, 429, "", {}, None)
        self.addCleanup(rate_limited.close)
        for error in [rate_limited, URLError(ssl.SSLCertVerificationError())]:
            with self.subTest(error=error), patch.object(worker, "urlopen", side_effect=[error]), \
                    self.assertRaises(URLError):
                worker.get_json(URL)

    def test_bounded_decompression_and_reject_incomplete_or_extra_data(self):
        valid = gzip.compress(b'{"ok":true}')
        with patch.object(worker, "CATALOG_BYTES", 64):
            for body in (gzip.compress(b'{"ok":true}' + b" " * 65), valid[:-3], valid + b"x", b"invalid"):
                with self.subTest(body=body), patch.object(worker, "urlopen", return_value=reply(body)), \
                        self.assertRaises(ValueError):
                    worker.get_json(URL)


class CardTests(unittest.TestCase):
    def setUp(self):
        self.ally = dict(championKey="Leona", role="UTILITY", local=False)
        self.enemy = dict(championKey="Ahri", role=None, local=False)
        self.roster = {"allies": [self.ally], "enemies": [self.enemy]}

    def start(self, build, download):
        self.stats = DraftStats(build, download)
        self.addCleanup(self.stats.close)

    def refresh_until(self, done, now=100):
        deadline = monotonic() + 2
        while True:
            self.stats.apply(self.roster, CATALOG, set(), now)
            if done():
                return
            if monotonic() > deadline:
                self.fail(str(self.roster))
            sleep(.005)

    def test_cards_ready_while_full_download_stalls_and_after_timeout(self):
        release = Event()
        self.addCleanup(release.set)

        def build(*args):
            release.wait(4)
            raise TimeoutError()

        def compact(url):
            query = parse_qs(urlsplit(url).query)
            self.assertEqual(query["patch"], ["16.24"])
            self.assertEqual(query["region"], ["euw"])
            if query["ep"] == ["counter"]:
                self.assertEqual(query["lane"], ["all"])
                return COUNTER
            self.assertEqual(query["lane"], ["support"])
            return TEAM

        self.start(build, compact)
        cards = self.ally, self.enemy
        self.refresh_until(lambda: all(c["insights"]["status"] == "ready" for c in cards))
        self.assertEqual(self.ally["insights"]["suggestions"][0]["championKey"], "Kalista")
        self.assertEqual(self.enemy["insights"]["role"], "MIDDLE")
        self.assertEqual(self.enemy["insights"]["suggestions"][0]["winRate"], 52)
        release.set()
        self.refresh_until(lambda: not self.stats.jobs)
        for card in cards:
            self.assertEqual(card["insights"]["status"], "ready")
            self.assertEqual(card["insights"]["damage"], [])

    def test_invalid_counter_does_not_replace_damage_or_authorize_a_different_lane(self):
        self.roster["allies"] = []
        self.enemy["manualRole"] = "TOP"
        header = {"lane": "top", "n": 540, "damage": {"physical": 100, "magic": 200, "true": 30}}
        self.start(lambda *a: {"header": header}, lambda url: COUNTER)
        self.refresh_until(lambda: not self.stats.jobs)
        data = self.enemy["insights"]
        self.assertEqual(data["status"], "unavailable")
        self.assertEqual(data["damage"], [100, 200, 30])
        self.assertEqual(data["suggestions"], [])

    def test_wrong_default_role_or_patch_does_not_generate_recommendations(self):
        self.roster["allies"] = []
        for wrong in ({"defaultLane": "top"}, {"patch": "16.23"}, {"cid": 711}, {"vsLane": "top"}):
            with self.subTest(wrong=wrong):
                source = dict(COUNTER, stats={**COUNTER["stats"], **wrong})
                self.start(lambda *a: None, lambda url: source)
                self.refresh_until(lambda: not self.stats.jobs)
                self.assertEqual(self.enemy["insights"]["status"], "unavailable")

    def test_unknown_allied_role_uses_default_lane_before_requesting_team(self):
        self.roster["enemies"] = []
        self.ally["role"] = None

        def compact(url):
            query = parse_qs(urlsplit(url).query)
            if query["ep"] == ["counter"]:
                return {"response": {"valid": True},
                        "stats": dict(cid=89, lane="support", defaultLane="support", vsLane="support")}
            self.assertEqual(query["lane"], ["support"])
            return TEAM

        self.start(lambda *a: None, compact)
        self.refresh_until(lambda: not self.stats.jobs)
        self.assertEqual(self.ally["insights"]["role"], "UTILITY")
        self.assertEqual(self.ally["insights"]["suggestions"][0]["games"], 800)

    def test_bad_rows_do_not_reach_cards_or_hide_good_pairs(self):
        partners = [None, [711, 50], *TEAM["team"]["bottom"]]
        counters = [None, *COUNTER["counters"]]
        for value in (None, True, "52.5", -125, 101, float("nan"), float("inf")):
            partners.append([711, value, 1, 1.25, 5, 800])
            # Некорректный винрейт с большой выборкой не должен сдвигать порог.
            counters.append(dict(cid=429, n=1_000_000, vsWr=value, d2=-3))
        for value in (None, True, "3", 110, float("inf")):
            partners.append([711, 53, 1, value, 5, 800])
            counters.append(dict(cid=429, n=800, vsWr=50, d2=value))
        for value in (0, -1, True, "800", 800.5, 10**350):
            partners.append([711, 53, 1, 1.25, 5, value])
            counters.append(dict(cid=429, n=value, vsWr=50, d2=-3))

        def download(url):
            return dict(COUNTER, counters=counters) if "ep=counter" in url else dict(TEAM, team={"bottom": partners})

        self.start(lambda *a: None, download)
        self.refresh_until(lambda: not self.stats.jobs)
        for card, expected in ((self.ally, ("Kalista", 52.5)), (self.enemy, ("Vex", 52))):
            self.assertEqual(card["insights"]["status"], "ready")
            self.assertEqual([(c["championKey"], c["winRate"]) for c in card["insights"]["suggestions"]],
                             [expected])

    def test_hidden_lane_requires_consistent_metadata_when_present(self):
        self.roster["allies"] = []
        for header, status in (({}, "ready"), ({"lane": "middle"}, "ready"),
                               ({"lane": "top"}, "unavailable"), ({"defaultLane": "top"}, "unavailable"),
                               ({"vsLane": "top"}, "unavailable"), ({"region": "kr"}, "unavailable"),
                               ({"tier": "1trick"}, "unavailable")):
            with self.subTest(header=header):
                self.start(lambda *a: None, lambda url: dict(COUNTER, header=header))
                self.refresh_until(lambda: not self.stats.jobs)
                self.assertEqual(self.enemy["insights"]["status"], status)
                self.assertEqual(bool(self.enemy["insights"]["suggestions"]), status == "ready")

    def test_failed_details_retry_without_reloading_options_and_bans_are_reapplied(self):
        self.roster["enemies"] = []
        downloads = []

        def build(*args):
            downloads.append("damage")
            if downloads.count("damage") == 1:
                raise TimeoutError()
            return {"header": dict(lane="support", n=1234, damage=dict(physical=30, magic=60, true=10))}

        def compact(url):
            downloads.append("suggestions")
            return TEAM

        self.start(build, compact)
        self.refresh_until(lambda: not self.stats.jobs)
        self.assertEqual(self.ally["insights"]["status"], "ready")
        self.refresh_until(lambda: not self.stats.jobs, now=131)
        self.assertEqual(downloads.count("suggestions"), 1)
        self.assertEqual(self.ally["insights"]["damage"], [30, 60, 10])
        self.stats.apply(self.roster, CATALOG, {"Kalista"}, 132)
        self.assertEqual(self.ally["insights"]["suggestions"], [])
        self.assertEqual(self.ally["insights"]["status"], "ready")

    def test_team_must_confirm_valid_response_and_matching_context(self):
        self.roster["enemies"] = []
        for source in (dict(TEAM, response={"valid": False}), dict(TEAM, stats={"lane": "top"}),
                       dict(TEAM, header={"queue": 450}), dict(TEAM, team=None),
                       dict(TEAM, team_h=["id", "n", "d1", "d2", "pr", "wr"])):
            with self.subTest(source=source):
                self.start(lambda *a: None, lambda url: source)
                self.refresh_until(lambda: not self.stats.jobs)
                self.assertEqual(self.ally["insights"]["status"], "unavailable")
