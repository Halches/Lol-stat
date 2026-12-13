"""Защитные проверки на макетах транспорта без запуска клиента, игры и сети."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import ssl
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request

from PIL import Image

import lcu
import response_limits
from desktop import extra_builds, quick_buy, worker
import test_desktop_audit as checks


class LocalTransportTests(unittest.TestCase):
    def setUp(self):
        transport = patch.object(lcu, "HTTPSConnection")
        self.connection = transport.start()
        self.addCleanup(transport.stop)
        self.channel = self.connection.return_value
        self.channel.sock.getpeername.return_value = ("127.0.0.1", 40501)
        self.reply = self.channel.getresponse.return_value.__enter__.return_value
        self.reply.status = 200
        self.reply.headers.get_content_type.return_value = "application/json"
        self.reply.read.return_value = b'{"ok":true}'
        self.client = lcu.LCU()
        self.client.port = "40501"
        self.client.token = "test-only"

    def test_only_official_root_for_local_services(self):
        self.assertEqual(lcu.CTX.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual([sha256(cert).hexdigest() for cert in lcu.CTX.get_ca_certs(binary_form=True)],
                         ["ca8c9d325b4cdc464c6c94a585c85e91ec23d40ba5bf3ae2822b951a4a504ea3"])
        self.assertEqual(self.client.call("/lol-gameflow/v1/session"), {"ok": True})
        self.connection.assert_called_once_with("127.0.0.1", 40501, context=lcu.CTX, timeout=2)
        self.assertIn("Authorization", self.channel.request.call_args.args[3])
        self.assertFalse(self.channel.auto_open)
        self.channel.close.assert_called_once()

    def test_live_never_receives_authorization(self):
        self.channel.sock.getpeername.return_value = ("127.0.0.1", 2999)
        self.assertEqual(lcu.live_data(), {"ok": True})
        self.assertNotIn("Authorization", self.channel.request.call_args.args[3])
        self.reply.read.assert_called_once_with(lcu.LIVE_BYTES + 1)
        with self.assertRaises(ValueError):
            lcu._req(lcu.LIVE_URL, auth="test-only")
        self.channel.request.assert_called_once()

    def test_cert_or_peer_mismatch_cancels_before_writing(self):
        for error in (ssl.SSLCertVerificationError("тест"), None):
            with self.subTest(error=error):
                self.channel.connect.side_effect = error
                self.channel.sock.getpeername.return_value = ("127.0.0.1", 40502)
                self.client.port, self.client.token = "40501", "test-only"
                with self.assertRaises(OSError):
                    self.client.call("/lol-perks/v1/currentpage", "PUT", 42)
                self.channel.request.assert_not_called()
                self.assertIsNone(self.client.token)
                self.assertIsNone(self.client.port)
                self.assertNotIn("test-only", self.client.last_error)

    def test_redirect_or_unauthorized_never_repeats_write_or_reads_error(self):
        for code in (301, 302, 303, 307, 308, 401):
            self.reply.status = code
            self.channel.request.reset_mock()
            with self.assertRaises(HTTPError):
                self.client.call("/lol-perks/v1/currentpage", "PUT", 42)
            self.channel.request.assert_called_once()
            self.reply.read.assert_not_called()
            self.assertNotIn("test-only", self.client.last_error)
        self.assertIsNone(self.client.token)
        with patch.object(self.client, "find") as find, self.assertRaises(ConnectionError):
            self.client.call("/lol-perks/v1/currentpage", "PUT", 42)
        find.assert_not_called()

    def test_session_change_during_handshake_keeps_new_session_and_cancels_old_request(self):
        def reconnect():
            self.client.port, self.client.token = "40502", "synthetic"
        self.channel.connect.side_effect = reconnect
        with self.assertRaises(ConnectionError):
            self.client.call("/lol-perks/v1/currentpage", "PUT", 42)
        self.channel.request.assert_not_called()
        self.assertEqual((self.client.port, self.client.token), ("40502", "synthetic"))

    def test_only_known_import_routes_can_write(self):
        for method, path in (
            ("POST", "/lol-perks/v1/pages"),
            ("PUT", "/lol-perks/v1/pages/42"),
            ("PUT", "/lol-perks/v1/currentpage"),
            ("PATCH", "/lol-champ-select/v1/session/my-selection"),
            ("PUT", "/lol-item-sets/v1/item-sets/42/sets"),
        ):
            self.assertEqual(self.client.call(path, method, {}), {"ok": True})
        self.assertEqual(self.channel.request.call_count, 5)
        with self.assertRaises(ValueError):
            self.client.call("/lol-perks/v1/pages", "DELETE", {})
        self.assertEqual(self.channel.request.call_count, 5)

    def test_malformed_target_or_credentials_are_rejected_before_connect(self):
        for target in ("https://example.invalid:40501", "http://127.0.0.1:40501", "https://127.0.0.1:0",
                       "https://127.0.0.1:65536", "https://127.0.0.1:2999", "https://127.0.0.1:123@w.invalid"):
            with self.assertRaises(ValueError):
                lcu._req(target + "/lol-gameflow/v1/session", auth="test-only")
        for port in ("40501/x", "40501 ", "40501?", "40501#", "-1", "１", "2999"):
            self.client.port, self.client.token = port, "test-only"
            self.assertIsNone(self.client.call("/lol-gameflow/v1/session"))
        self.connection.assert_not_called()

    def test_discovery_requires_matching_pair_and_unambiguous_lockfile(self):
        line = '"LeagueClientUx.exe" "--app-port=40501" "--remoting-auth-token=test-only"'
        self.assertEqual(lcu._command_credentials(line), ("40501", "test-only"))
        self.assertIsNone(lcu._command_credentials("--app-port=40501\n--remoting-auth-token=test-only"))
        with self.assertRaises(ValueError):
            lcu._command_credentials(line + "\n" + line.replace("40501", "40502"))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "lockfile"
            good = "LeagueClient:1234:40501:test-only:https"
            path.write_text(good, encoding="ascii")
            self.assertEqual(lcu._lock_credentials(path), ("40501", "test-only"))
            for bad in (good.replace("40501", "65536"), good.replace("https", "http"),
                        good.replace("40501", "40501/x"), good.replace("test-only", ""), good + ":extra"):
                path.write_text(bad, encoding="ascii")
                self.assertIsNone(lcu._lock_credentials(path))
            path.write_bytes(b"x" * 2049)
            with self.assertRaises(ValueError):
                lcu._lock_credentials(path)


class SourceTests(unittest.TestCase):
    def test_json_limits_and_invalid_numbers(self):
        self.assertEqual(response_limits.read_limited(BytesIO(b"1234"), 4), b"1234")
        with self.assertRaises(ValueError):
            response_limits.read_limited(BytesIO(b"12345"), 4)
        self.assertTrue(response_limits.parse_json(b"[" * 64 + b"0" + b"]" * 64))
        self.assertEqual(response_limits.parse_json(b'{"test":"[[[["}'), {"test": "[[[["})
        for invalid in (b"NaN", b"1e10000", b"[" * 3000 + b"]" * 3000, b"[" * 65 + b"]" * 65,
                        b'{"x":' * 64 + b"[]" + b"}" * 64):
            with self.assertRaises(ValueError):
                response_limits.parse_json(invalid)
        for source, fetch in ((worker, worker.get_json), (extra_builds, extra_builds.read_json)):
            with patch.object(source, "CATALOG_BYTES", 4), patch.object(source, "urlopen") as get:
                get.side_effect = [BytesIO(b"[42]"), BytesIO(b"[42] ")]
                self.assertEqual(fetch("https://lolalytics.com/"), [42])
                with self.assertRaises(ValueError):
                    fetch("https://lolalytics.com/")

    def test_public_downloads_stay_on_same_https_site_without_credentials(self):
        url = "https://lolpros.gg/player/demo"
        with patch.object(response_limits, "build_opener") as builder:
            opener = builder.return_value
            for target in ("http://lolpros.gg/player/demo", "https://lol.fandom.com/", "file:///test"):
                opener.open.side_effect = HTTPError(url, 301, "", {"Location": target}, BytesIO())
                with self.assertRaises(ValueError):
                    response_limits.urlopen(Request(url), timeout=1)
            self.assertEqual(opener.open.call_count, 3)
            with self.assertRaises(ValueError):
                response_limits.urlopen(Request(url, headers={"Authorization": "test-only"}), timeout=1)
            opener.open.side_effect = [HTTPError(url, 302, "", {"Location": "/new"}, BytesIO()), BytesIO(b"ok")]
            with response_limits.urlopen(Request(url), timeout=1) as reply:
                self.assertEqual(reply.read(), b"ok")
            self.assertEqual(opener.open.call_args.args[0].full_url, "https://lolpros.gg/new")

    def test_smoke_uses_bundled_assets_without_network(self):
        checks.DesktopAuditTests.setUpClass()
        with patch.object(sys, "argv", ["demo", "--smoke"]):
            art = checks.artwork.Artwork(None)
        self.addCleanup(art.deleteLater)
        with patch.object(sys, "argv", ["demo", "--smoke"]), patch.object(worker, "get_json") as fetch, \
                patch.object(art, "get") as request:
            self.assertEqual(worker.Companion.update_catalog({"x": 1}), {"x": 1})
            self.assertTrue(art.image(worker.DDRAGON + "/cdn/test.png").isNull())
            fetch.assert_not_called()
            request.assert_not_called()

    def test_tier_redirect_requires_same_site_https_and_bounded_buffer(self):
        from champion_pages import SOURCES, TIER_LIMIT, TierList
        from PySide6.QtCore import QUrl
        page = Mock(online=True, pending={})
        page.mode.currentData.return_value = "ranked"
        reply = page.network.get.return_value
        reply.url.return_value = QUrl(SOURCES["ranked"][1])
        TierList.fetch(page)
        reply.setReadBufferSize.assert_called_once_with(TIER_LIMIT + 1)
        check = reply.redirected.connect.call_args.args[0]
        check(QUrl("/redirect"))
        reply.redirectAllowed.emit.assert_called_once()
        reply.abort.assert_not_called()
        for target in ("http://lolalytics.com/", "https://example.invalid/", "https://lolalytics.com:8443/"):
            check(QUrl(target))
        reply.redirectAllowed.emit.assert_called_once()
        self.assertEqual(reply.abort.call_count, 3)

    def test_cache_validates_each_download_before_replacement(self):
        with TemporaryDirectory() as directory, patch.object(quick_buy, "urlopen") as get, \
                patch.object(quick_buy, "IMAGE_BYTES", 4):
            path = Path(directory) / "catalog.json"
            url = worker.DDRAGON + "/cdn/test.json"
            get.side_effect = [BytesIO(b"null "), BytesIO(b"{"), BytesIO(b"[42]")]
            for _ in range(2):
                with self.assertRaises(ValueError):
                    quick_buy._cached_asset(path, url, response_limits.parse_json)
                self.assertFalse(path.exists())
            self.assertEqual(quick_buy._cached_asset(path, url, response_limits.parse_json), [42])
            self.assertEqual(quick_buy._cached_asset(path, url, response_limits.parse_json), [42])
            self.assertEqual(get.call_count, 3)
            path.write_bytes(b"null ")
            with self.assertRaises(ValueError):
                quick_buy._cached_asset(path, url, response_limits.parse_json)
            self.assertFalse(path.exists())

    def test_bad_sprite_metadata_never_triggers_a_second_download(self):
        with TemporaryDirectory() as directory, patch.object(quick_buy, "urlopen") as get:
            for name, x in (("../image.png", 0), ("item0.png", -1), ("item1.png", 2048)):
                item = {"image": {"sprite": name, "x": x, "y": 0, "w": 48, "h": 48}}
                get.return_value = BytesIO(json.dumps({"version": "16.1.1", "data": {"42": item}}).encode())
                with self.assertRaises(ValueError):
                    quick_buy.load_templates("16.1.1", ("42",), directory)
                self.assertFalse((Path(directory) / "16.1.1/items.json").exists())
            self.assertEqual(get.call_count, 3)

    def test_image_dimensions_are_checked_before_unpacking(self):
        checks.DesktopAuditTests.setUpClass()
        for width, fmt, expected in ((4097, "PNG", 0), (721, "JPEG", 720), (32, "PNG", 32)):
            data = BytesIO()
            Image.new("RGB", (width, 32)).save(data, fmt)
            self.assertEqual(checks.artwork.decode_image(data.getvalue()).width(), expected)
        self.assertTrue(checks.artwork.decode_image(b"html").isNull())
        with TemporaryDirectory() as directory, patch.object(quick_buy, "urlopen") as get:
            data = BytesIO()
            Image.new("RGB", (2049, 48)).save(data, "PNG")
            item = {"image": {"sprite": "item0.png", "x": 0, "y": 0, "w": 48, "h": 48}}
            meta = json.dumps({"version": "16.1.1", "data": {"42": item}}).encode()
            get.side_effect = [BytesIO(meta), BytesIO(data.getvalue())]
            with self.assertRaises(ValueError):
                quick_buy.load_templates("16.1.1", ("42",), directory)
            self.assertFalse((Path(directory) / "16.1.1/item0.png").exists())
