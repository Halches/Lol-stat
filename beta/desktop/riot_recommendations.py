"""Преобразование рекомендованных страниц локального клиента Riot в сборку v3."""
import core
import rune_catalog

if __package__:
    from .build_compatibility import normalize_patch, valid_spell_ids
else:
    from build_compatibility import normalize_patch, valid_spell_ids


def from_pages(pages, catalog, champion, role, cid, *, patch=None, map_id=11):
    """Возвращает первый пригодный вариант из ответа клиента для указанного контекста."""
    if not isinstance(pages, list) or type(cid) is not int or cid <= 0 or type(map_id) is not int:
        return {}
    catalog_champion = catalog.get("ids", {}).get(str(cid))
    if catalog_champion is not None and catalog_champion != champion:
        return {}
    if map_id == 11 and role in core.LCU_ROLE.values():
        expected_position = role
    elif map_id == 12 and role == "ARAM":
        expected_position = "NONE"
    else:
        return {}
    for page in pages:
        if not isinstance(page, dict):
            continue
        declared_champion = page.get("recommendationChampionId")
        declared_map = page.get("mapId")
        position = page.get("position")
        if declared_champion is not None and (type(declared_champion) is not int or declared_champion != cid):
            continue
        if declared_map is not None and (type(declared_map) is not int or declared_map != map_id):
            continue
        if position is not None and (not isinstance(position, str) or position.upper() != expected_position):
            continue
        primary, secondary = page.get("primaryPerkStyleId"), page.get("secondaryPerkStyleId")
        entries = page.get("perks")
        if type(primary) is not int or type(secondary) is not int or not isinstance(entries, list) or len(entries) != 9:
            continue
        ids = [entry.get("id") if isinstance(entry, dict) else None for entry in entries]
        if not all(type(value) is int for value in ids):
            continue
        perks, shards = ids[:6], ids[6:]
        if not rune_catalog.valid_page(primary, secondary, perks, shards):
            continue
        offered_spells = page.get("summonerSpellIds")
        spells = list(offered_spells) if valid_spell_ids(offered_spells) else []
        return {"riot": {
            "title": "Рекомендация Riot",
            "source": "Riot",
            "riotFallback": True,
            "champion": catalog.get("names", {}).get(champion, champion),
            "championKey": champion,
            "role": core.ROLE_RU[role],
            "mapId": map_id,
            "patch": patch if normalize_patch(patch) else None,
            "assetVersion": catalog.get("patch"),
            "canImportRunes": True,
            "canImportItems": False,
            "items": [],
            "sets": [],
            "runes": perks,
            "shards": shards,
            "spells": spells,
            "spellIds": spells,
            "spellNames": [core.SPELL_RU[core.SPELL_KEY[spell]] for spell in spells],
            "variant": {"prim": primary, "sec": secondary, "perks": perks, "shards": shards},
        }}
    return {}
