"""Временный приоритет выбранной страницы в игровом магазине Ущелья."""
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile

from response_limits import parse_json, read_limited


# Файл сортируется перед !!!blitz-0.json и штатными RIOT_ItemSet_*.json.
# Поля LCU и имена чужих файлов при этом менять не нужно.
FILENAME = "!!!!lolhelper-0.json"
RANK = 2_147_483_647
MAX_BYTES = 256 * 1024


class Conflict(Exception):
    """Файл принадлежит другому приложению или изменён после экспорта."""


def _path(root, *, create=False):
    if (not isinstance(root, Path) or not root.is_absolute() or ".." in root.parts
            or root.drive.startswith("\\\\") or not (root / "LeagueClientUx.exe").is_file()):
        raise OSError("Не подтверждён каталог клиента")
    directory = root / "Config"
    for folder in (directory, directory / "Global", directory / "Global/Recommended"):
        if create and folder != directory:
            folder.mkdir(exist_ok=True)
        info = folder.lstat()
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise Conflict
    return directory / "Global/Recommended" / FILENAME


def _encode(page):
    return json.dumps(page, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _marked(page):
    # Удаляем только свой файл с точно теми байтами, которые записали.
    return _encode(dict(page, lolHelperV1=sha256(_encode(page)).hexdigest()))


def _read(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise Conflict
    try:
        with path.open("rb") as source:
            raw = read_limited(source, MAX_BYTES)
        page = parse_json(raw)
        if not isinstance(page, dict) or "lolHelperV1" not in page:
            raise Conflict
        del page["lolHelperV1"]
        if _marked(page) != raw:
            raise Conflict
        return page
    except ValueError as error:
        raise Conflict from error


def _draft_id(game_id):
    # Не помещаем в общую папку ни ID аккаунта, ни номер матча.
    return sha256(str(game_id).encode()).hexdigest()


def discard(root, *, draft_id=None, champion=None):
    """При выходе из драфта или матча, а также при смене чемпиона."""
    if not isinstance(root, Path):
        return
    try:
        path = _path(root)
        page = _read(path)
        if page is None:
            return
        if (draft_id and page.get("lolHelperDraft") == _draft_id(draft_id)
                and (not champion or page.get("associatedChampions") == [champion])):
            return
        if _read(path) == page:
            path.unlink()
    except (Conflict, OSError):
        # Не затрагиваем чужие и изменённые файлы. Занятый файл проверим при следующем опросе.
        return


def _publish(root, path, previous, raw, confirm):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix="LoLHelper-", suffix=".tmp",
                                     delete_on_close=False) as output:
        temporary = Path(output.name)
        output.write(raw)
        output.close()
        if not confirm():
            return "cancelled"
        if _path(root) != path or _read(path) != previous:
            return "conflict"
        if previous is not None:
            os.replace(temporary, path)
        elif os.name == "nt":
            # В отличие от replace, на Windows rename не заменит внезапно появившийся файл.
            os.rename(temporary, path)
        else:
            os.link(temporary, path)
            temporary.unlink()
        return "prepared"


def _write(root, page, confirm):
    path = _path(root, create=True)
    previous = _read(path)
    if previous == page:
        return "prepared" if confirm() and _read(path) == page else "cancelled"
    try:
        raw = _marked(page)
        if len(raw) > MAX_BYTES:
            return "unavailable"
        result = _publish(root, path, previous, raw, confirm)
        if result == "prepared" and _read(path) != page:
            return "unavailable"
        return result
    finally:
        # LCU уже принял другой вариант. При сбое его подготовки не оставляем
        # предыдущую сборку первой. Чужую или параллельную запись не трогаем.
        if previous is not None and _path(root) == path and _read(path) == previous:
            path.unlink()


def prepare(root, key, source, confirm):
    """Только первый, уже проверенный через LCU набор выбранной в драфте сборки."""
    result = {"championKey": key[0], "title": source["title"], "selected": None}
    if source.get("associatedChampions") != [key[2]] or source.get("associatedMaps") != [11]:
        return dict(result, status="cancelled")
    page = {field: source[field] for field in ("title", "uid", "blocks", "associatedChampions", "associatedMaps")}
    page.update(championKey=key[0], map="SR", mode="any", type="custom", priority=True,
                sortrank=RANK, lolHelperDraft=_draft_id(key[3]))
    try:
        status = _write(root, page, confirm)
    except (Conflict, FileExistsError):
        status = "conflict"
    except (OSError, ValueError):
        status = "unavailable"
    if status == "prepared":
        result.update(priority=True, sortrank=RANK)
    return dict(result, status=status)
