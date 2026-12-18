"""Подменённые окно и GDI. Тесты не читают пиксели рабочего стола."""
from concurrent.futures import Future
import ctypes
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from desktop import game_capture, overlay_tab, quick_buy


class CaptureTests(unittest.TestCase):
    rect = -1920, 80, 1920, 1080
    window = 91, 22, rect

    def test_tab_requires_held_key_and_the_same_focused_window(self):
        with patch.object(game_capture, "_read_client") as read, \
                patch("desktop.native.scoreboard_key") as held, \
                patch.object(game_capture, "_focused_window") as focus:
            focus.return_value = self.window
            held.return_value = False
            self.assertIsNone(overlay_tab.capture_frame(self.rect))
            held.return_value = True
            for changed in (None, (91, 22, (0, 0, 1920, 1080)), (92, 22, self.rect), (91, 23, self.rect)):
                focus.side_effect = [self.window, changed]
                self.assertIsNone(overlay_tab.capture_frame(self.rect))
            read.assert_not_called()
            focus.side_effect = None
            read.return_value = Image.new("RGB", self.rect[2:], "white")
            frame = (140, 60, 1200, 820, 240)
            with patch.object(overlay_tab, "find_frames", return_value=[frame]):
                self.assertEqual(overlay_tab.capture_frame(self.rect), frame)
            self.assertEqual(read.call_args.args[:2], (91, (0, 0, 1920, 1080)))

    def test_black_directx_frame_uses_only_same_window_and_region(self):
        region = (620, 940, 300, 140)
        with patch.object(game_capture, "_focused_window", return_value=self.window) as focus, \
                patch.object(game_capture, "_read_client") as read:
            hud = Image.new("RGB", region[2:], "white")
            read.side_effect = [Image.new("RGB", region[2:]), hud]
            self.assertIs(game_capture.capture_client(self.rect, region=region), hud)
            self.assertEqual(read.call_count, 2)
            self.assertEqual(read.call_args.args[:2], (91, region))
            self.assertTrue(read.call_args.kwargs["render"])
            for changed in (None, (91, 23, self.rect)):
                focus.side_effect = [self.window, self.window, changed]
                read.reset_mock()
                read.side_effect = [Image.new("RGB", region[2:])]
                self.assertIsNone(game_capture.capture_client(self.rect, region=region))
                self.assertEqual(read.call_count, 1)

    def test_print_window_returns_bottom_rows_only_and_discards_late_result(self):
        for active in (True, False):
            with patch.object(ctypes, "windll", create=True) as dll:
                user, gdi = dll.user32, dll.gdi32
                user.IsHungAppWindow.return_value = False
                pixels = ctypes.create_string_buffer(b"".join(bytes((i,0,0,0)) for i in range(12)))
                def allocate(source, header, palette, bits, file, offset):
                    self.assertEqual((header._obj.width, header._obj.height), (4, -3))
                    bits._obj.value = ctypes.addressof(pixels)
                    return 13
                gdi.CreateDIBSection.side_effect = allocate
                gdi.CreateCompatibleDC.return_value = 12
                image = game_capture._read_client(91, (2, 1, 2, 2), Mock(side_effect=[True, active]), render=True)
                user.PrintWindow.assert_called_once_with(91, 12, 3)
                user.GetDC.assert_called_once_with(91)
                gdi.DeleteObject.assert_called_once_with(13)
                if active:
                    self.assertEqual([image.getpixel((x,y))[2] for y in range(2) for x in range(2)], [6,7,10,11])
                else:
                    self.assertIsNone(image)

    def test_cancelled_work_never_touches_the_window(self):
        reader, finder = quick_buy.QuickBuyReader(), overlay_tab.TabFrameFinder()
        self.addCleanup(reader.close)
        self.addCleanup(finder.close)
        reader.executor = Mock()
        reader.executor.submit.return_value = Future()
        reader.version, reader.templates = "16.1.1", {}
        catalog = {"patch": reader.version}
        reader.poll(self.rect, (0, 1), catalog)
        purchase, *args = reader.executor.submit.call_args.args
        reader.poll(None, (0, 1), catalog)
        finder.executor = Mock()
        finder.executor.submit.return_value = Future()
        with patch.object(overlay_tab, "monotonic", return_value=1) as now:
            finder.update(self.rect)
            now.return_value = 2
            finder.update(self.rect)
            tab, *params = finder.executor.submit.call_args.args
            finder.update(None)
        with patch.object(game_capture, "_focused_window") as focus:
            self.assertIsNone(purchase(*args))
            self.assertIsNone(tab(*params))
            focus.assert_not_called()

    def test_clipping_and_invalid_window(self):
        with patch.object(game_capture, "_read_client") as read, \
                patch.object(game_capture, "_focused_window", return_value=self.window):
            for region in ((-1, 0, 12, 12), (1900, 0, 21, 1), (10, 10, 1, 1071), (0, 0, 0, 0)):
                self.assertIsNone(game_capture.capture_client(self.rect, region=region))
            read.assert_not_called()
        with patch.object(ctypes, "windll", create=True) as dll:
            self.assertIsNone(game_capture._read_client(0, (0, 0, 2, 2), lambda: True))
            dll.user32.GetDC.assert_not_called()

    def test_bitblt_source_area_and_drop_on_switch_before_or_after_copy(self):
        for states in ((False,), (True, False), (True, True)):
            with self.subTest(states=states), patch.object(ctypes, "windll", create=True) as dll, \
                    patch.object(ctypes, "string_at", return_value=b"\x01\x02\x03\0" * 6) as pixels:
                user, gdi = dll.user32, dll.gdi32
                user.GetDC.return_value = 11
                gdi.CreateCompatibleDC.return_value = 12
                def allocate(source, header, palette, bits, file, offset):
                    self.assertEqual((header._obj.width, header._obj.height), (2, -3))
                    self.assertIsNone(file)
                    bits._obj.value = 1
                    return 13
                gdi.CreateDIBSection.side_effect = allocate
                gdi.SelectObject.return_value = 14
                result = game_capture._read_client(91, (624, 972, 2, 3), Mock(side_effect=states))
                user.GetDC.assert_called_once_with(91)
                user.ReleaseDC.assert_called_once_with(91, 11)
                gdi.DeleteObject.assert_called_once_with(13)
                gdi.DeleteDC.assert_called_once_with(12)
                if states[0]:
                    gdi.BitBlt.assert_called_once_with(12, 0, 0, 2, 3, 11, 624, 972, 0x00CC0020)
                else:
                    gdi.BitBlt.assert_not_called()
                if all(states):
                    with result:
                        self.assertEqual(result.getpixel((1, 2)), (3, 2, 1))
                else:
                    self.assertIsNone(result)
                    pixels.assert_not_called()
