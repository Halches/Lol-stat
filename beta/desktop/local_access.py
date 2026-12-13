"""Права локального API. Проверка действует на оба канала и все экземпляры виджетов."""

import ctypes
import os
from time import monotonic


MODES = {"off": "Выключено", "read": "Только чтение", "control": "Управление интерфейсом",
         "full": "Полный доступ до закрытия"}
MODE_KEY = "privacy/apiMode"
MAX_CLIENTS = 16
MAX_PER_SECOND = 24


def elevated():
    """При недоступности данных об уровне доступа исключаем чувствительные команды."""
    if os.name != "nt":
        return False
    from ctypes import wintypes
    try:
        token = wintypes.HANDLE()
        kernel = ctypes.WinDLL("kernel32")
        security = ctypes.WinDLL("advapi32")
        # TOKEN_QUERY, псевдодескриптор текущего процесса.
        if not security.OpenProcessToken(wintypes.HANDLE(-1), 0x0008, ctypes.byref(token)):
            return True
        try:
            flag, size = wintypes.DWORD(), wintypes.DWORD()
            # TokenElevation = 20, TOKEN_ELEVATION состоит из одного DWORD.
            ok = security.GetTokenInformation(token, 20, ctypes.byref(flag), ctypes.sizeof(flag), ctypes.byref(size))
            return not ok or size.value != ctypes.sizeof(flag) or flag.value != 0
        finally:
            kernel.CloseHandle(token)
    except (AttributeError, OSError, ValueError):
        return True


def pipe_process(socket):
    """PID процесса на другом конце канала Windows до передачи запроса."""
    from ctypes import wintypes
    try:
        server = wintypes.ULONG()
        pipe = wintypes.HANDLE(int(socket.socketDescriptor()))
        if ctypes.WinDLL("kernel32").GetNamedPipeServerProcessId(pipe, ctypes.byref(server)):
            return server.value
    except (AttributeError, OSError, TypeError, ValueError):
        pass
    return None


class RequestBudget:
    def __init__(self):
        self.at = monotonic()
        self.left = MAX_PER_SECOND * 2

    def accept(self):
        now = monotonic()
        self.left = min(MAX_PER_SECOND * 2, self.left + (now - self.at) * MAX_PER_SECOND)
        self.at = now
        if self.left < 1:
            return False
        self.left -= 1
        return True


class LocalAccess:
    """Повысить разрешения можно только в самом окне, полные права не записываются."""

    def __init__(self, settings):
        self.elevated = elevated()
        saved = settings.value(MODE_KEY, "control", type=str)
        self.mode = saved if saved in ("control", "read", "off") else "read"

    @property
    def full(self):
        return self.mode == "full" and not self.elevated

    def describe(self):
        return dict(mode=self.mode, elevatedOrUnknown=self.elevated, sensitive=self.full,
                    maxPerSecond=MAX_PER_SECOND, maxClients=MAX_CLIENTS)

    def denial(self, method, operation="read"):
        if self.mode == "off":
            return "Локальный API выключен в настройках приложения."
        if method in ("read", "describe", "find", "state") or method == "window" and operation == "read":
            return ""
        if self.mode == "read":
            return "В настройках приложения разрешено только чтение."
        if method == "window" and operation == "close" and not self.full:
            return "Для закрытия окна нужен полный доступ."
        return ""

    def control_denial(self, key):
        if self.mode in ("read", "off"):
            return self.denial("set")
        if key in ("security_mode", "privacy_retention", "site_auto_review"):
            return ""
        # Прочие и автоматически обнаруженные действия доступны только с явным
        # разрешением. В частности, выбор варианта в драфте влияет на автоимпорт.
        if self.full or key.startswith(("menu_", "overlay_", "game_overlay_", "assistant_", "formula_",
                                        "connection_", "profile_", "history_filter_", "tier_list_", "champion_",
                                        "coach_", "draft_comments_", "draft_details_", "draft_evidence_")):
            return ""
        if key in ("overlay", "main_scroll", "overview_period", "overview_show_more", "show_more_matches",
                   "rank_history_queue", "open_match_history", "navigation_toggle", "settings_advanced", "settings_privacy",
                   "build_example", "preview_build", "preview_role", "draft_duel", "draft_stats_tab",
                   "draft_build_tab", "open_update_offer", "champions_section", "champions_next", "champions_prev"):
            return ""
        return ("Чувствительные команды недоступны при повышенных или неизвестных правах."
                if self.elevated else "Разрешите полный доступ до закрытия в настройках самого приложения.")

    def can_select(self, key, value, current):
        if key == "security_mode":
            return value in MODES and list(MODES).index(value) <= list(MODES).index(self.mode)
        if key == "privacy_retention":
            return type(value) is int and value <= current
        if key == "site_auto_review":
            return value is False
        return True
