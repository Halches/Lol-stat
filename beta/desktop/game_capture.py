"""Работа только с клиентской областью активного окна матча в физических пикселях."""
import ctypes
from contextlib import ExitStack
from ctypes import wintypes
import os
from pathlib import Path

GAME_EXECUTABLE = "league of legends.exe"


def _focused_window():
    if os.name != "nt":
        return None
    user = ctypes.windll.user32
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.IsIconic.argtypes = (wintypes.HWND,)
    user.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    user.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
    hwnd = user.GetForegroundWindow()
    pid = wintypes.DWORD()
    if (not hwnd or user.IsIconic(hwnd) or not user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            or not is_game_process(pid.value)):
        return None

    set_dpi = getattr(user, "SetThreadDpiAwarenessContext", None)
    previous_dpi = None
    if set_dpi:
        set_dpi.argtypes = (ctypes.c_void_p,)
        set_dpi.restype = ctypes.c_void_p
        previous_dpi = set_dpi(ctypes.c_void_p(-4))  # Per-monitor aware v2, physical pixels.
    try:
        rect, origin = wintypes.RECT(), wintypes.POINT()
        if (not user.GetClientRect(hwnd, ctypes.byref(rect)) or not user.ClientToScreen(hwnd, ctypes.byref(origin))
                or rect.right <= 0 or rect.bottom <= 0 or user.GetForegroundWindow() != hwnd):
            return None
        return hwnd, pid.value, (origin.x, origin.y, rect.right, rect.bottom)
    finally:
        if previous_dpi:
            set_dpi(previous_dpi)


def is_game_process(pid):
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    )
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        length = wintypes.DWORD(32768)
        name = ctypes.create_unicode_buffer(length.value)
        return bool(kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(length))
                    and Path(name.value).name.casefold() == GAME_EXECUTABLE)
    finally:
        kernel.CloseHandle(handle)


def foreground_game():
    focused = _focused_window()
    if not focused:
        return None
    x, y, width, height = focused[2]
    return {"x": x, "y": y, "width": width, "height": height}


class _BitmapInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
        ("planes", wintypes.WORD), ("bit_count", wintypes.WORD), ("compression", wintypes.DWORD),
        ("byte_size", wintypes.DWORD), ("x_ppm", wintypes.LONG), ("y_ppm", wintypes.LONG),
        ("colors", wintypes.DWORD), ("important", wintypes.DWORD),
    ]


def _read_client(hwnd, region, still_active, *, render=False):
    """Копируем заданный участок напрямую из DC окна. Резервного захвата рабочего стола нет."""
    from PIL import Image
    if not hwnd:
        return None
    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    user.GetDC.argtypes = (wintypes.HWND,)
    user.GetDC.restype = wintypes.HDC
    user.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
    gdi.CreateCompatibleDC.argtypes = (wintypes.HDC,)
    gdi.CreateCompatibleDC.restype = wintypes.HDC
    gdi.DeleteDC.argtypes = (wintypes.HDC,)
    gdi.CreateDIBSection.argtypes = (wintypes.HDC, ctypes.POINTER(_BitmapInfo), wintypes.UINT,
                                     ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD)
    gdi.CreateDIBSection.restype = wintypes.HBITMAP
    gdi.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
    gdi.SelectObject.restype = wintypes.HGDIOBJ
    gdi.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
    gdi.BitBlt.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                           wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD)
    x, y, width, height = region
    # PrintWindow рисует от начала клиентской области даже при смещении DC.
    # Буфер ограничен правой и нижней границами запрошенного участка.
    stride, rows = (x + width, y + height) if render else (width, height)
    if stride * rows > 34_000_000:
        return None
    if render:
        user.IsHungAppWindow.argtypes = (wintypes.HWND,)
        user.PrintWindow.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
        if user.IsHungAppWindow(hwnd):
            return None
    with ExitStack() as cleanup:
        set_dpi = getattr(user, "SetThreadDpiAwarenessContext", None)
        if set_dpi:
            previous = set_dpi(ctypes.c_void_p(-4))
            if previous:
                cleanup.callback(set_dpi, previous)
        source = user.GetDC(hwnd)
        if not source:
            return None
        cleanup.callback(user.ReleaseDC, hwnd, source)
        target = gdi.CreateCompatibleDC(source)
        if not target:
            return None
        cleanup.callback(gdi.DeleteDC, target)
        # 32 бита, BGRX, сверху вниз. Память без файла, удаляется на всех путях выхода.
        header = _BitmapInfo(ctypes.sizeof(_BitmapInfo), stride, -rows, 1, 32)
        bits = ctypes.c_void_p()
        bitmap = gdi.CreateDIBSection(source, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        if not bitmap:
            return None
        cleanup.callback(gdi.DeleteObject, bitmap)
        original = gdi.SelectObject(target, bitmap)
        if not original:
            return None
        cleanup.callback(gdi.SelectObject, target, original)
        if not bits.value or not still_active():
            return None
        if render:
            if not user.PrintWindow(hwnd, target, 0x01 | 0x02):  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
                return None
        elif not gdi.BitBlt(target, 0, 0, width, height, source, x, y, 0x00CC0020):  # SRCCOPY
            return None
        if not gdi.GdiFlush() or not still_active():
            return None
        if render and (x or y):
            # Для покупки в Python копируем только строки и столбцы области магазина.
            pixels = b"".join(ctypes.string_at(bits.value + 4 * (row * stride + x), width * 4)
                              for row in range(y, y + height))
        else:
            pixels = ctypes.string_at(bits, width * height * 4)
        return Image.frombytes("RGB", (width, height), pixels, "raw", "BGRX")


def capture_client(rect, *, region=None, tab=False, valid=None):
    """Повторная проверка процесса, окна и актуальности задачи в потоке распознавания."""
    if valid and not valid():
        return None
    focused = _focused_window()
    if not focused or not focused[0] or focused[2] != rect:
        return None
    _, _, width, height = rect
    region = region if region is not None else (0, 0, width, height)
    x, y, w, h = region
    if not (0 <= x < x + w <= width <= 16384 and 0 <= y < y + h <= height <= 8640 and w*h <= 34_000_000):
        return None

    def still_active():
        if tab:
            from desktop.native import scoreboard_key
            if not scoreboard_key():
                return False
        return (valid is None or valid()) and _focused_window() == focused

    if not still_active():
        return None
    image = _read_client(focused[0], region, still_active)
    if image is None or image.getbbox() is not None:
        return image
    # DirectX может вернуть успешный BitBlt с полностью чёрным изображением.
    image.close()
    if not still_active():
        return None
    return _read_client(focused[0], region, still_active, render=True)
