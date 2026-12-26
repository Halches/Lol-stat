"""Проверка частей сборки, которые LoL Helper передаёт игровому клиенту."""
import re

import core
import rune_catalog


PARTS = ("runes", "items", "spells")
_PATCH = re.compile(r"([0-9]{1,4})\.([0-9]{1,3})(?:\.[0-9]+)*")
_ROLE_KEYS = {
    **{alias.casefold(): key for key, label in core.ROLE_RU.items() if key for alias in (key, label)},
    "верх": "TOP", "центр": "MIDDLE", "низ": "BOTTOM", "поддержка": "UTILITY",
}
_MAP_MODES = {11: "classic", 12: "aram", 30: "arena"}
_QUEUE_MODES = {420: "classic", 440: "classic", 450: "aram", 1700: "arena"}
_MODES = {
    "classic": "classic", "ranked": "classic",
    "aram": "aram", "arena": "arena", "cherry": "arena",
    "urf": "urf", "oneforall": "oneforall", "ultbook": "ultbook",
}
# Доступность этих заклинаний в Riot Data Dragon 16.23.1 (summoner.json).
_SPELL_MODE_PATCH = (16, 23)
_RESTRICTED_SPELLS = {11: "classic", 12: "classic", 13: "aram", 32: "aram"}


def manual_import_parts(build, spells_only):
    """Части одного ручного действия. Скрытые наборы повторно проверяет экспорт."""
    if not build:
        return ()
    checked = (build.get("compatibility") or {}).get("parts", {})
    if spells_only:
        return ("spells",) if checked.get("spells", {}).get("ok", True) else ()
    available = []
    if build.get("canImportRunes", True) and checked.get("runes", {}).get("ok", True):
        available.append("runes")
    if not build.get("riotFallback") and build.get("canImportItems", True) and checked.get("items", {}).get("ok", True):
        available.append("items")
    return tuple(available)


def normalize_patch(value):
    """Сопоставляет патч игры и публичные обозначения сезона 2026."""
    match = _PATCH.fullmatch(value.strip()) if isinstance(value, str) else None
    if match:
        major, minor = map(int, match.groups())
        if major and minor:
            return (16 if major in (26, 2026) else major), minor
    return None


def _record(value):
    return value if isinstance(value, dict) else {}


def _sequence(value):
    return isinstance(value, (list, tuple))


def _text_key(value):
    return value.strip().casefold() if isinstance(value, str) else ""


def _numeric_id(value):
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
        return int(value)
    return None


def _check_context(build, champion, role, map_id, errors, warnings):
    expected_role = _ROLE_KEYS.get(_text_key(role))
    expected_mode = _MAP_MODES.get(map_id)
    if build.get("championKey") is not None and _text_key(build["championKey"]) != _text_key(champion):
        errors.append("Чемпион сборки не совпадает с выбранным чемпионом.")
    if build.get("role") is not None and expected_role:
        if _ROLE_KEYS.get(_text_key(build["role"])) != expected_role:
            errors.append("Роль сборки не совпадает с выбранной позицией.")
    if map_id in (11, 12) and expected_role and (expected_role == "ARAM") != (map_id == 12):
        errors.append("Выбранная роль не подходит для карты драфта.")

    for field in ("mapId", "map_id"):
        if (declared_map := _numeric_id(build.get(field))) is not None and declared_map != map_id:
            errors.append("Карта сборки не совпадает с картой драфта.")

    modes = []
    for field in ("mode", "gameMode"):
        if build.get(field) is not None:
            modes.append(_MODES.get(_text_key(build[field])))
    for field in ("queueId", "queue"):
        if (queue := build.get(field)) is not None:
            if isinstance(queue, dict):
                queue = queue.get("id")
            modes.append(_QUEUE_MODES.get(_numeric_id(queue)))
    if expected_mode and any(mode and mode != expected_mode for mode in modes):
        errors.append("Режим сборки не совпадает с режимом драфта.")
    if expected_mode and not modes and build.get("riotFallback"):
        warnings.append("Riot не указал режим для этой страницы рун.")
    elif not expected_mode or not modes or None in modes:
        warnings.append("Режим сборки или драфта не подтверждён.")
    return expected_mode


def _check_patch(catalog, build, game_patch, errors, warnings):
    patch = normalize_patch(build.get("patch"))
    current = normalize_patch(catalog.get("patch"))
    game = normalize_patch(game_patch)
    if patch is None:
        warnings.append("Точный патч сборки неизвестен. Проверка использует доступные идентификаторы.")
    if current is None:
        warnings.append("Патч каталога неизвестен. Проверка использует доступные идентификаторы.")
    if patch and current and patch != current:
        errors.append(f"Патч сборки {patch[0]}.{patch[1]} не совпадает с патчем каталога {current[0]}.{current[1]}.")
    if game is None:
        warnings.append("Патч игры не подтверждён клиентом LoL.")
    elif current and game != current:
        errors.append(f"Патч игры {game[0]}.{game[1]} не совпадает с патчем каталога {current[0]}.{current[1]}.")
    elif current is None and patch and game != patch:
        errors.append(f"Патч сборки {patch[0]}.{patch[1]} не совпадает с патчем игры {game[0]}.{game[1]}.")
    return current


def _check_runes(build, errors):
    if build.get("canImportRunes") is False:
        errors.append("В сборке нет страницы рун для импорта.")
        return
    variant = _record(build.get("variant"))
    primary, secondary = variant.get("prim"), variant.get("sec")
    perks, shards = variant.get("perks"), variant.get("shards")
    if not (type(primary) is int and type(secondary) is int
            and _sequence(perks) and _sequence(shards)
            and all(type(value) is int for row in (perks, shards) for value in row)
            and rune_catalog.valid_page(primary, secondary, perks, shards)):
        errors.append("Для импорта нужна полная страница из шести рун и трёх осколков.")
        return
    for key, imported in (("runes", perks), ("shards", shards)):
        if key in build:
            visible = build[key]
            if not _sequence(visible) or list(visible) != list(imported):
                errors.append("Отображаемые руны и осколки отличаются от страницы импорта.")
                return


def valid_spell_ids(spells):
    return (_sequence(spells) and len(spells) == 2 and spells[0] != spells[1]
            and all(type(value) is int and value in core.SPELL_KEY for value in spells))


def _check_spells(catalog, build, mode, catalog_patch, errors, warnings):
    spells = build.get("spells")
    visible = build.get("spellIds", spells)
    if not valid_spell_ids(spells) or not valid_spell_ids(visible) or list(spells) != list(visible):
        errors.append("Для импорта нужны два подтверждённых разных заклинания призывателя.")
        return
    if mode not in ("classic", "aram"):
        return
    spell_modes = _record(catalog.get("spell_modes"))
    for spell in spells:
        key = core.SPELL_KEY[spell]
        name = core.SPELL_RU.get(key, key)
        allowed = spell_modes.get(key)
        if _sequence(allowed) and all(_text_key(value) for value in allowed):
            allowed = {_text_key(value) for value in allowed}
        elif catalog_patch == _SPELL_MODE_PATCH:
            allowed = {_RESTRICTED_SPELLS[spell]} if spell in _RESTRICTED_SPELLS else {"classic", "aram"}
        else:
            warnings.append(f"Доступность заклинания «{name}» в режиме драфта не подтверждена.")
            continue
        if mode not in allowed:
            errors.append(f"Заклинание «{name}» недоступно в режиме драфта.")


def _check_items(catalog, build, map_id, errors, warnings):
    sets = build.get("sets")
    if build.get("canImportItems") is False or not _sequence(sets) or not sets:
        errors.append("Резерв Riot не содержит рекомендаций предметов." if build.get("riotFallback")
                      else "В сборке нет наборов предметов для импорта.")
        return
    items = _record(catalog.get("items"))
    unknown = set()
    for item_set in sets:
        if not _sequence(item_set) or len(item_set) != 2:
            errors.append("Набор предметов повреждён.")
            continue
        title, blocks = item_set
        if not isinstance(title, str) or not _sequence(blocks):
            errors.append("Набор предметов повреждён.")
            continue
        has_items = False
        for block in blocks:
            if (not _sequence(block) or len(block) != 2 or not isinstance(block[0], str)
                    or not _sequence(block[1])):
                errors.append(f"Раздел набора «{title}» повреждён.")
                continue
            label, ids = block
            has_items |= bool(ids)
            for item in ids:
                if type(item) is not int or not 0 < item < 2**31:
                    errors.append(f"В разделе «{label}» указан некорректный идентификатор предмета.")
                    continue
                key = str(item)
                if key not in items:
                    errors.append(f"Предмет {item} из раздела «{label}» отсутствует в каталоге.")
                    continue
                maps = _record(_record(items[key]).get("maps"))
                available = maps.get(str(map_id), maps.get(map_id))
                if available is False:
                    errors.append(f"Предмет {item} из раздела «{label}» недоступен на карте драфта.")
                elif available is not True:
                    unknown.add(item)
        if not has_items:
            errors.append(f"В наборе «{title}» нет предметов для импорта.")
    if unknown:
        ids = ", ".join(str(item) for item in sorted(unknown))
        warnings.append(f"Доступность предметов {ids} на карте драфта не подтверждена.")


def _result(errors, warnings, **extra):
    return {
        "ok": not errors,
        "errors": list(dict.fromkeys(errors)),
        "warnings": list(dict.fromkeys(warnings)),
        **extra,
    }


def check_build(catalog, build, *, champion, role, map_id=11, parts=PARTS, game_patch=None):
    """Проверяет общий контекст и даёт отдельный результат для каждой запрошенной части."""
    if not _sequence(parts) or not parts or any(part not in PARTS for part in parts):
        return _result(["Выберите руны, предметы или заклинания для импорта."], [], parts={})
    build, catalog = _record(build), _record(catalog)
    errors, warnings = [], []
    mode = _check_context(build, champion, role, map_id, errors, warnings)
    patch = _check_patch(catalog, build, game_patch, errors, warnings)
    results = {}
    for part in dict.fromkeys(parts):
        part_errors, part_warnings = list(errors), list(warnings)
        if part == "runes":
            _check_runes(build, part_errors)
        elif part == "items":
            _check_items(catalog, build, map_id, part_errors, part_warnings)
        elif part == "spells":
            _check_spells(catalog, build, mode, patch, part_errors, part_warnings)
        results[part] = _result(part_errors, part_warnings)
    return _result(
        [message for result in results.values() for message in result["errors"]],
        [message for result in results.values() for message in result["warnings"]],
        parts=results,
    )
