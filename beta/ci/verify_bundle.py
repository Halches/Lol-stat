"""Проверяет фактическую поставку Windows до загрузки артефакта."""
from hashlib import sha256
from importlib import metadata
import json
from pathlib import Path
import re
import sys

import pefile
from PyInstaller.archive.readers import CArchiveReader


def check(ok, message):
    if not ok:
        raise ValueError(message)


def audit(path):
    pack = CArchiveReader(str(path))
    names = {n.replace("\\", "/"): n for n in pack.toc}
    modules = pack.open_embedded_archive("PYZ.pyz").toc
    check("desktop.native" in modules and "native" not in modules,
          "Оверлеи и захват Tab должны использовать единую привязку Win32 из desktop.native")
    for module in ("desktop.app_version", "desktop.update_service", "automation", "ui_api",
                   "desktop.live_overlays", "desktop.local_access", "desktop.game_capture", "riot_ca"):
        check(module in modules, "Не включён модуль " + module)
    for name in names:
        check(not re.search(r"(^|/)(?:\.env(?:\..*)?|data\.json|lockfile|transaction\.json|.*\.(?:pfx|key|p12|log|ini|db))$"
                            r"|qopensslbackend|opencv_videoio_ffmpeg|lib(?:ssl|crypto).*x64", name, re.I),
              "Посторонний файл в архиве")
    result = {}
    versions = {"python314.dll": "3.14.11", "_ssl.pyd": "3.14.11", "libssl-3.dll": "3.5.10",
                "libcrypto-3.dll": "3.5.10", "PySide6/Qt6Core.dll": "6.12.1.0",
                "PySide6/plugins/tls/qschannelbackend.dll": "6.12.1.0"}
    for name, expected in versions.items():
        pe = pefile.PE(data=pack.extract(names[name]), fast_load=True)
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY[k] for k in
                                              ("IMAGE_DIRECTORY_ENTRY_RESOURCE", "IMAGE_DIRECTORY_ENTRY_IMPORT")])
        actual = next(s.entries[b"FileVersion"].decode() for block in pe.FileInfo for entry in block
                      for s in getattr(entry, "StringTable", []) if b"FileVersion" in s.entries)
        check(actual == expected, f"{name} версии {actual} вместо {expected}")
        result[name] = actual
        if name == "_ssl.pyd":
            deps = {i.dll.decode().lower() for i in pe.DIRECTORY_ENTRY_IMPORT}
            check({"libssl-3.dll", "libcrypto-3.dll"} <= deps, "Не распознаны библиотеки Python TLS")
    # Сравниваем содержимое модулей с установленными из фиксированных колёс.
    for package, name in (("opencv-python-headless", "cv2/cv2.pyd"), ("pillow", "PIL/_imaging.cp314-win_amd64.pyd"),
                          ("numpy", "numpy/_core/_multiarray_umath.cp314-win_amd64.pyd")):
        dist = metadata.distribution(package)
        check(sha256(pack.extract(names[name])).digest() == sha256(dist.locate_file(name).read_bytes()).digest(),
              "Модуль отличается от исходного колеса " + package)
        result[package] = dist.version
    catalogue = json.loads(pack.extract("catalog.json"))
    check(not {"games", "matches", "history", "players", "profile", "puuid"}.intersection(catalogue),
          "Лишние данные в каталоге")
    items = catalogue.get("items")
    check(isinstance(items, dict) and items and all(
        isinstance(item, dict) and isinstance(item.get("maps"), dict)
        and item["maps"].get("11") is True for item in items.values()),
        "В поставке есть предметы без подтверждённой доступности в Ущелье")
    result["itemsMap11"] = len(items)
    return result


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1])), indent=2))
