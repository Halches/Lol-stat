"""Причины видимости. Те же подписи получает окно и локальный API."""

QUEUES = {
    420: "Ранговая Solo/Duo",
    440: "Ранговая Flex",
    3140: "Тренировка",
    400: "Обычный драфт",
    430: "Обычная игра",
    490: "Быстрая игра",
    450: "ARAM",
    1700: "Арена",
    1710: "Арена",
    1750: "Арена 3×3",
    0: "Своя игра",
    830: "Против ботов",
    840: "Против ботов",
    850: "Против ботов",
}
LIMITED = (400, 430, 490)
BASIC = ("metrics", "standings", "objectives")


def diagnostics(owner, foreground):
    tools = owner.tools
    prefs = owner.preferences_model
    queue = tools.queue
    name = QUEUES.get(queue, f"Очередь {queue}" if queue is not None else "Режим не определён")
    mode = (
        "limited"
        if queue in LIMITED
        else "full"
        if queue in (420, 440, 3140)
        else "unknown"
        if queue is None
        else "unsupported"
    )
    if owner.previewing:
        status = "Предпросмотр. Используются примеры данных."
    elif mode == "unsupported":
        status = f"{name}. Для этого режима оверлеи недоступны."
    elif not owner.match_active:
        status = "Ожидаем матч на EUW. Доступны Solo/Duo, Flex, тренировка и обычные игры."
    else:
        status = name + (" · доступны темп, стоимость предметов и объекты." if mode == "limited" else ".")
        status += " Окно игры активно." if foreground else " Переключитесь в игру."
        status += " Данные получены." if tools.available else " Ждём свежие данные игры."
    data = owner.match_contents
    visual = data.get("metrics", {}).get("visual", {})
    missing = bool(data.get("standings", {}).get("visual", {}).get("unknown"))
    reasons = {
        "metrics": "Ждём данные игрока",
        "advice": "Нет новых сообщений",
        "build": "Нет подтверждённой сборки из драфта",
        "standings": "Ждём инвентари игроков",
        "purchase": (
            "Нет доступной покупки из драфта"
            if prefs.purchase.currentData() == "draft"
            else "Выберите предмет в быстром закупе"
        ),
        "lane": "Ждём цены предметов" if visual.get("opponent") else "Не определён соперник на позиции",
        "objectives": "Между напоминаниями",
        "tab": ("Ждём цены предметов" if missing else "Нет данных обеих команд")
        if not data.get("tab")
        else "Удерживайте Tab"
        if not owner.tab_status.get("keyDown")
        else "Ищем таблицу Tab",
    }
    if owner.purchase_status.get("state") == "loading_templates":
        reasons["purchase"] = "Загружаем значки магазина"
    cards = {}
    for key, toggle in owner.desktop.items():
        window = owner.cards.get(key, owner.scoreboard)
        visible = window.isVisible()
        if not toggle.isChecked():
            code, message = "disabled", "Отключено в профиле"
        elif visible:
            stale = key == "standings" and data.get(key, {}).get("visual", {}).get("stale")
            code, message = ("stale", "Обновляем цены") if stale else ("visible", "На экране")
        elif not owner.previewing and (mode == "unsupported" or mode == "limited" and key not in BASIC):
            code, message = "mode", "Недоступно в этом режиме"
        elif not (owner.match_active or owner.previewing):
            code, message = "waiting", "Ожидаем матч"
        elif not foreground:
            code, message = "focus", "Окно игры не активно"
        elif not owner.previewing and not tools.available and not data.get(key):
            code, message = "data", "Ждём данные игры"
        elif owner.detail_kind == "summary" and key in ("lane", "metrics", "purchase") and data.get(key):
            code, message = "summary", "В закреплённой сводке"
        elif key in ("advice", "objectives") and owner.detail_kind == "history":
            code, message = "history", "Открыт журнал"
        elif key == "advice" and owner.notice and owner.notice["kind"] == "objectives":
            code, message = "priority", "Идёт напоминание об объекте"
        elif (
            key == "objectives"
            and window.content is not None
            and prefs.safe_mode.isChecked()
            and (not prefs.alert_only.isChecked() or window.content.get("visual", {}).get("alert"))
        ):
            code, message = "no_space", "Недостаточно места над мини-картой"
        elif key == "tab":
            code, message = owner.tab_status.get("reasonCode", "data"), reasons[key]
        elif window.content is not None and key != "objectives":
            code, message = "no_space", "Недостаточно места"
        else:
            code, message = "pending", reasons[key]
        cards[key] = dict(visible=visible, reason=code, message=message, enabled=toggle.isChecked())
    selected = prefs.target.currentData()
    if selected in cards:
        status += "\n" + owner.desktop[selected].accessibleName() + " · " + cards[selected]["message"]
    if owner.placement and owner.placement.get("reason") == "no_space":
        status += "\nДля справочной панели нет места. Уменьшите карточки или отпустите Tab."
    return dict(
        queue=queue,
        name=name,
        mode=mode,
        active=owner.match_active,
        foreground=foreground,
        dataAvailable=tools.available,
        cards=cards,
    ), status
