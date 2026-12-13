"""Офлайн-копии журнала. Политика общая для Qt и фоновых задач."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from time import time

from desktop.profile_schema import clean_profile

MAX_PROFILE = 8_000_000
RETENTION = {0: "Общий ПК · без копии", 7: "7 дней", 30: "30 дней", 90: "90 дней"}


class Privacy:
    def __init__(self, settings):
        self.lock = RLock()
        days = settings.value("privacy/offlineDays", "30", type=str)
        self.days = next((key for key in RETENTION if days == str(key)), 0)
        cutoff = settings.value("privacy/notBefore", "0", type=str)
        self.cutoff = int(cutoff) if cutoff.isdecimal() and len(cutoff) <= 11 else int(time())

    def change(self, settings, days):
        if type(days) is not int or days not in RETENTION:
            raise ValueError
        with self.lock:
            # Увеличение срока не возвращает устаревшие копии. Файлы не удаляются.
            self.cutoff = max(self.cutoff, int(time()) - min(days, self.days) * 86400)
            self.days = days
            settings.setValue("privacy/notBefore", str(self.cutoff))
            settings.setValue("privacy/offlineDays", days)
            settings.sync()

    def allows(self, stamp):
        now = time()
        return bool(self.days and type(stamp) in (int, float) and self.cutoff < stamp
                    and now - self.days * 86400 <= stamp <= now + 60)


def read_copy(path, limit, privacy=None):
    if privacy and (not privacy.days or not privacy.allows(path.stat().st_mtime)):
        return None
    if path.is_symlink() or not path.is_file():
        return None
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        return None
    return json.loads(raw.decode("utf-8"))


def write_copy(path, data, limit, privacy=None):
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > limit:
        raise ValueError("Объём локальной копии превышает лимит.")
    with privacy.lock if privacy else RLock():
        if privacy and not privacy.days:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = None
        try:
            with NamedTemporaryFile("wb", dir=path.parent, delete=False) as stream:
                pending = Path(stream.name)
                stream.write(raw)
            pending.replace(path)
            pending = None
        finally:
            if pending:
                pending.unlink(missing_ok=True)


class ProfileMemory:
    def __init__(self, path=None, *, privacy=None):
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/state")
        self.path = Path(path) if path is not None else local / "LoLHelper/last-profile.json"
        self.privacy = privacy

    def allows_cached(self, profile):
        stamp = (profile or {}).get("savedAt")
        return type(stamp) is int and stamp > 0 and (not self.privacy or self.privacy.allows(stamp))

    def load(self):
        try:
            saved = read_copy(self.path, MAX_PROFILE, self.privacy)
            if (not isinstance(saved, dict) or type(saved.get("version")) is not int
                    or saved["version"] != 1 or not self.allows_cached(saved)):
                return None
            return dict(clean_profile(saved["data"]), savedAt=saved["savedAt"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
            return None

    def save(self, data):
        if self.privacy and not self.privacy.days:
            return
        try:
            snapshot = dict(version=1, savedAt=int(time()), data=clean_profile(data))
            write_copy(self.path, snapshot, MAX_PROFILE, self.privacy)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
            pass
