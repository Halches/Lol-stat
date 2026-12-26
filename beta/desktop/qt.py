"""Windows shell for the beta companion."""
import re
import sys
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

if __name__ == "__main__" and not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEvent, QMargins, QRect, QSettings, QSignalBlocker, QSize, QStringListModel, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QCheckBox, QComboBox, QCompleter, QFrame, QGridLayout, QHBoxLayout,
    QLayout, QLineEdit, QScrollArea, QVBoxLayout, QWidget,
)

from desktop.auto_import import AutoImport
from desktop.build_compatibility import manual_import_parts
from desktop.coach import CoachPage
from desktop.local_access import MODE_KEY, MODES as API_MODES, LocalAccess
from desktop.profile_memory import RETENTION, Privacy, ProfileMemory
from desktop.rune_guard import RuneGuard
from artwork import Artwork, DraftHero, loadout_catalog
from automation import AutomationServer, main as automation_main
from build_choice import BuildChoice
from draft import DraftScreen
from home import Dashboard, MatchList, logo_path, set_portrait
from theme import STYLE
from widgets import button, icon_label, label, panel
from worker import Companion, DDRAGON, DRAFT_PHASES, HOME_PHASES, ROLES, SOURCE_ERRORS
from desktop.task_queue import QueueExecutor, shutdown_shared_queue
from desktop.voice_assistant import Assistant, AssistantPage
from desktop.update_page import UpdatePage
from desktop.update_service import apply_update, confirm_startup, last_update_error
from overlays import OverlayControls
from connection import connection_view
from navigation import navigation_icon
from desktop.live_overlays import LiveFeed, overlay_context
from journal_pages import JournalBanner, ProfileRail
from desktop.champion_pages import ChampionJournal, TierList, ModeMenu
from desktop.champion_stats import mode_matches
from desktop.formula_host import FormulaHost
from desktop.formulas import FormulasPage


PHASES = {
    "offline": "Ожидаем клиент League of Legends",
    "pick": "Выберите чемпиона и роль",
    "loading": "Загружаем сборку…",
    "no_build": "Сборка для этого патча недоступна",
    "game": "Матч идёт",
    "ended": "Матч завершён",
}
PHASE_LABELS = {"offline": "КЛИЕНТ", "pick": "ДРАФТ", "loading": "ДРАФТ", "no_build": "ДРАФТ",
                "draft": "ДРАФТ", "game": "МАТЧ", "ended": "ПОСЛЕ МАТЧА"}
HOME_CONNECTION = {
    "offline": "Ожидаем клиент LoL",
    "Matchmaking": "Идёт поиск матча",
    "ReadyCheck": "Найден матч",
}
HOME_PAGES = {
    "overview": "Главная",
    "history": "История матчей",
    "champions": "Чемпионы",
    "tiers": "Тир-лист",
    "overlays": "Оверлеи",
    "builds": "Сборки",
    "coach": "Тренер",
    "formulas": "Формулы",
    "assistant": "Голосовой помощник",
    "settings": "Настройки",
    "updates": "Обновление",
}
PRIMARY_PAGES = {"overview": "Обзор", "history": "Матчи", "champions": "Чемпионы",
                 "tiers": "Тир-лист", "overlays": "Оверлеи"}
REVIEW_RETRY_SECONDS = 30


def draft_window_bounds(area, frame):
    available_width = area.width() - frame.left() - frame.right()
    available_height = area.height() - frame.top() - frame.bottom()
    width = min(1540, max(1, available_width - 32))
    height = min(880, max(1, available_height - 32))
    return QRect(area.x() + frame.left() + (available_width - width) // 2,
                 area.y() + frame.top() + (available_height - height) // 2, width, height)


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("main")
        self.setWindowTitle("LoL Helper · EUW")
        self.setMinimumWidth(670)
        self.resize(1570, 940)
        self.setWindowIcon(QIcon(str(logo_path())))
        self.executor = QueueExecutor(max_workers=1, priority=5)
        self.preview_executor = QueueExecutor(max_workers=1, priority=60)
        if "--smoke" in sys.argv:
            from PySide6.QtCore import QTemporaryDir
            self.smoke_settings = QTemporaryDir()
            if not self.smoke_settings.isValid():
                raise RuntimeError("Не удалось создать каталог проверочных настроек")
            self.settings = QSettings(self.smoke_settings.filePath("settings.ini"), QSettings.Format.IniFormat)
        else:
            self.settings = QSettings("LoL Helper", "Closed Beta")
        self.local_access = LocalAccess(self.settings)
        self.privacy = Privacy(self.settings)
        smoke = getattr(self, "smoke_settings", None)
        self.profile_memory = ProfileMemory(smoke.filePath("last-profile.json") if smoke else None, privacy=self.privacy)
        self.companion = Companion(profile_memory=self.profile_memory)
        self.companion.rank_history.privacy = self.privacy
        self.auto_import = AutoImport(self)
        self.companion.rune_guard = RuneGuard(privacy=self.privacy)
        self.formulas = FormulaHost(self)
        self.assistant = Assistant(self.settings, self.companion, self,
                                   running="--probe" not in sys.argv and "--smoke" not in sys.argv)
        self.snapshot = {"phase": "offline"}
        self.job = self.export_job = None
        self.role_change_pending = False
        self.connection_retry_pending = False
        self.connection_retry_running = False
        self.draft_action_focus = None
        self.notice_draft_key = None
        self.draft_key = None
        self.flow_generation = None
        self.choice = None
        self.chosen_manually = False
        self.draft_build = None
        self.applied_build = self.pending_build = None
        self.match_build = None
        self.preview_job = None
        self.preview_options = {}
        self.preview_choice = None
        self.preview_target = None
        self.preview_patch = None
        self.preview_action_focus = None
        self.preview_session_context = None
        self.preview_revision = 0
        self.preview_request_revision = None
        self.champion_index = {}
        self.champion_catalog = None
        self.latest_match = None
        self.draft_active = False
        self.normal_geometry = None
        self.auto_review_opened = None
        self.auto_review_retry = None
        self.probe = "--probe" in sys.argv
        self.auto_open_review = not self.probe and "--smoke" not in sys.argv
        self.shown_build = None
        self.loadout_catalog = loadout_catalog()
        self.artwork = Artwork(self)
        self.artwork.changed.connect(self.render_art)
        if self.probe:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.overlays = OverlayControls(self, self.settings, self.artwork, self.loadout_catalog, probe=self.probe)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.home_page = "overview"
        self.menu_sidebar = self.build_menu_sidebar()
        self.menu_sidebar.hide()
        self.journal_topbar = self.build_journal_topbar()
        outer.addWidget(self.journal_topbar)
        self.journal_topbar.hide()
        content_row = QHBoxLayout()
        content_row.setContentsMargins(0, 0, 0, 0)
        content_row.setSpacing(0)
        outer.addLayout(content_row, 1)
        content_row.addWidget(self.menu_sidebar)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content_row.addWidget(self.scroll, 1)
        body = QWidget()
        body.setObjectName("body")
        self.scroll.setWidget(body)
        layout = self.body_layout = QVBoxLayout(body)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(22, 18, 22, 14)
        layout.setSpacing(13)
        self.game_header = QWidget()
        header = QHBoxLayout(self.game_header)
        header.setContentsMargins(0, 0, 0, 0)
        brand = label("L", "brand")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand.setFixedSize(42, 42)
        header.addWidget(brand)
        identity = QVBoxLayout()
        identity.setSpacing(1)
        identity.setContentsMargins(5, 0, 0, 0)
        identity.addWidget(label("LoL Helper", "title"))
        identity.addWidget(label("EUW · Solo/Duo и Flex", "caption"))
        header.addLayout(identity)
        header.addStretch()
        self.assistant_mute = button("Голос: выкл", lambda checked: self.assistant_page.master.setChecked(checked), "tab")
        self.assistant_mute.setCheckable(True)
        self.assistant_mute.setAccessibleName("Включить или выключить голосового помощника")
        self.assistant_mute.setEnabled(bool(self.assistant.pack.voices))
        header.addWidget(self.assistant_mute)
        self.stage = label("КЛИЕНТ", "chip")
        header.addWidget(self.stage, alignment=Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.game_header)

        self.hero = DraftHero()
        hero_contents = QVBoxLayout(self.hero)
        hero_contents.setContentsMargins(20, 18, 20, 18)
        hero_contents.setSpacing(3)
        hero_contents.addStretch()
        self.headline = label("Подключаемся к клиенту LoL…", "headline", wrap=True)
        hero_contents.addWidget(self.headline)
        self.status = label("", "captionStrong", wrap=True)
        hero_contents.addWidget(self.status)
        hero_contents.addStretch()
        layout.addWidget(self.hero)

        self.workspace = QWidget()
        menu = QVBoxLayout(self.workspace)
        menu.setContentsMargins(0, 0, 0, 0)
        menu.setSpacing(14)
        layout.addWidget(self.workspace)
        self.menu_header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.page_title = label("", "dashboardTitle", wrap=True)
        self.menu_header.addWidget(self.page_title, 1)
        self.home_connection = label("", "homeConnection")
        self.topbar_status.addWidget(self.home_connection)
        menu.addLayout(self.menu_header)
        self.journal_banner = JournalBanner(self.journal_action)
        menu.addWidget(self.journal_banner)
        self.update_banner = QWidget()
        self.update_banner_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.update_banner)
        self.update_banner_layout.setContentsMargins(0, 0, 0, 0)
        self.update_banner_text = label("", "notice", wrap=True)
        self.update_banner_layout.addWidget(self.update_banner_text, 1)
        self.update_banner_button = button("Открыть обновление", lambda: self.show_home_page("updates"), "tab")
        self.update_banner_layout.addWidget(self.update_banner_button)
        self.update_banner.hide()
        menu.addWidget(self.update_banner)
        self.menu_notice = self.slot(menu)
        self.dashboard = Dashboard(self.artwork, self.open_match_review,
                                   lambda: self.show_home_page("history"), self.open_latest_review)
        self.dashboard.retry.clicked.connect(self.retry_connection)
        self.dashboard.builds.clicked.connect(lambda: self.show_home_page("builds"))
        self.dashboard.voice.clicked.connect(self.test_connection_voice)
        self.match_history = MatchList(self.artwork, self.open_match_review)
        self.coach = CoachPage(self)
        self.champions_page = ChampionJournal(self)
        self.tier_list = TierList(self, not self.probe and "--smoke" not in sys.argv)
        self.mode_menus["champions"].bind(self.champions_page.mode)
        self.mode_menus["tiers"].bind(self.tier_list.mode)
        self.overlays_page = QWidget()
        self.overlays_page_layout = QVBoxLayout(self.overlays_page)
        self.overlays_page_layout.setContentsMargins(0, 0, 0, 0)
        self.build_page = QWidget()
        main_column = QVBoxLayout(self.build_page)
        main_column.setContentsMargins(0, 0, 0, 0)
        main_column.addWidget(self.build_search())
        main_column.addWidget(self.build_preview_placeholder())
        self.settings_page = self.slot(menu)
        self.assistant_page = AssistantPage(self.assistant)
        self.assistant.changed.connect(self.update_assistant_button)
        self.update_assistant_button()
        self.updates_page = UpdatePage(
            self.settings, self.can_restart,
            running=not self.probe and "--smoke" not in sys.argv)
        self.updates_page.restart.connect(self.close)
        self.updates_page.changed.connect(self.update_update_notice)
        self.formulas_page = FormulasPage(self.formulas)
        self.formulas.page = self.formulas_page
        self.home_views = {"overview": self.dashboard, "history": self.match_history, "builds": self.build_page,
                           "champions": self.champions_page, "tiers": self.tier_list, "overlays": self.overlays_page,
                           "assistant": self.assistant_page, "formulas": self.formulas_page, "coach": self.coach,
                           "settings": self.settings_page.parentWidget(), "updates": self.updates_page}
        for key, view in self.home_views.items():
            if key != "settings":
                menu.addWidget(view)

        self.build_elsewhere = self.slot(layout)

        self.build_panel, build_contents = panel()
        self.build_contents = build_contents
        self.preview_hero = DraftHero()
        self.preview_hero.setMinimumHeight(108)
        preview_contents = QVBoxLayout(self.preview_hero)
        preview_contents.setContentsMargins(16, 13, 16, 13)
        preview_contents.setSpacing(3)
        self.preview_champion = label("", "previewChampion", wrap=True)
        self.preview_context = label("", "captionStrong", wrap=True)
        preview_contents.addStretch()
        preview_contents.addWidget(self.preview_champion)
        preview_contents.addWidget(self.preview_context)
        preview_contents.addStretch()
        build_contents.addWidget(self.preview_hero)
        self.build_heading = label("Сборка", "section")
        build_contents.addWidget(self.build_heading)
        self.choice_grid = QGridLayout()
        self.choice_grid.setSpacing(5)
        self.choice_columns = None
        self.choices = {}
        for key, title in (("pick", "Популярная"), ("win", "По винрейту"), ("unusual", "Нестандартная")):
            choice = button(title, lambda _checked=False, key=key: self.choose_variant(key), "buildChoice")
            choice.setCheckable(True)
            self.choices[key] = choice
        self.otp_choice = BuildChoice(self.artwork, "Мейнеры")
        self.extra_build_choice = BuildChoice(self.artwork, "Другие сборки")
        for combo in (self.otp_choice, self.extra_build_choice):
            combo.currentIndexChanged.connect(lambda index, combo=combo: self.choose_special_build(combo, index))
        self.choice_widgets = [*self.choices.values(), self.otp_choice, self.extra_build_choice]
        build_contents.addLayout(self.choice_grid)
        self.build_source_button = button("Турнир на Leaguepedia", self.open_build_source, "tab")
        self.build_source_button.setIcon(navigation_icon("external"))
        build_contents.addWidget(self.build_source_button, alignment=Qt.AlignmentFlag.AlignLeft)
        item_header = QHBoxLayout()
        self.item_heading = label("Порядок покупки", "captionStrong", wrap=True)
        item_header.addWidget(self.item_heading, 1)
        self.stats = label("", "chip")
        item_header.addWidget(self.stats)
        build_contents.addLayout(item_header)
        self.item_grid = QGridLayout()
        self.item_grid.setSpacing(8)
        self.item_slots = []
        for _ in range(6):
            tile, contents = panel("item")
            tile.setMinimumHeight(96)
            contents.setContentsMargins(6, 7, 6, 7)
            contents.setSpacing(5)
            icon = icon_label(32, "icon")
            name = label("", "itemName", wrap=True)
            name.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            name.setMinimumHeight(43)
            contents.addWidget(icon, alignment=Qt.AlignmentFlag.AlignHCenter)
            contents.addWidget(name, 1)
            self.item_slots.append((tile, icon, name))
        build_contents.addLayout(self.item_grid)
        self.situational = label("", "caption", wrap=True)
        build_contents.addWidget(self.situational)
        build_contents.addWidget(self.build_loadout())
        self.import_button = button("Импортировать руны и предметы", self.import_build, "primary")
        self.spell_button = button("Импортировать заклинания", lambda: self.import_build(spells_only=True))
        self.import_timer = label("", "chip")
        build_contents.addWidget(self.import_timer, alignment=Qt.AlignmentFlag.AlignRight)
        self.import_actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.import_actions.addWidget(self.import_button)
        self.import_actions.addWidget(self.spell_button)
        build_contents.addLayout(self.import_actions)
        self.draft_import_slot = self.slot(build_contents)
        self.import_hint = label("", "caption", wrap=True)
        build_contents.addWidget(self.import_hint)
        self.build_home = main_column
        self.build_home.addWidget(self.build_panel)
        self.build_compact = None
        self.arrange_build(wide=True)
        self.draft_screen = DraftScreen(self.artwork, self.set_draft_tab, self.set_draft_role)
        self.artwork.changed.connect(self.draft_screen.paint_artwork)
        self.draft_screen.notice_slot.addWidget(self.auto_import.warning)
        self.draft_screen.hide()
        layout.addWidget(self.draft_screen, 1)

        self.review_button = button("Открыть разбор матча", lambda: self.open_site(saved=True), "primary")
        layout.addWidget(self.review_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.notice = label("", "notice", wrap=True)
        self.notice.hide()
        self.notice_home = self.slot(layout)
        self.notice_home.addWidget(self.notice)

        self.settings_panel = self.build_settings()
        self.settings_panel.installEventFilter(self)
        self.profile_rail.queue.currentIndexChanged.connect(self.sync_profile_queue)
        self.dashboard.queue.currentIndexChanged.connect(self.sync_chart_queue)
        self.settings_elsewhere = self.slot(layout)
        self.settings_elsewhere.addWidget(self.settings_panel)
        layout.addStretch()
        layout.addWidget(label(
            "LoL Helper is not endorsed by Riot Games and does not reflect the views or opinions of Riot Games or anyone "
            "officially involved in producing or managing Riot Games properties. Riot Games and all associated properties "
            "are trademarks or registered trademarks of Riot Games, Inc.", "footer", wrap=True,
        ))
        self.build_panel.hide()
        self.review_button.hide()
        self.update_champion_index()
        self.timer = QTimer(self)
        if not self.probe and "--smoke" not in sys.argv:
            self.timer.timeout.connect(self.poll)
            self.timer.start(225)
        self.automation = AutomationServer(self, directory=smoke.filePath("automation") if smoke else None)
        self.automation.add("security_mode", "Доступ к локальному API", self.security_mode, "choice")
        self.automation.add("privacy_retention", "Срок использования офлайн-копий", self.privacy_retention, "choice")
        self.automation.add("site_auto_review", self.site_auto_review.text(), self.site_auto_review, "checkbox")
        self.auto_import.register(self.automation)
        self.coach.register(self.automation)
        self.formulas_page.register(self.automation)
        QApplication.instance().focusChanged.connect(self.reveal_focused_control)
        for page, control in self.nav_buttons.items():
            self.automation.add(f"menu_{page}", HOME_PAGES[page], control, "button")
        for control, control_widget in (
            ("import_build", self.import_button), ("open_review", self.review_button),
            ("save_settings", self.save_button), ("open_site", self.site_button),
            ("choose_popular", self.choices["pick"]), ("choose_winrate", self.choices["win"]),
            ("choose_unusual", self.choices["unusual"]), ("open_build_source", self.build_source_button),
            ("import_spells", self.spell_button),
            ("connection_retry", self.dashboard.retry), ("connection_builds", self.dashboard.builds),
            ("connection_voice", self.dashboard.voice),
            ("build_example", self.build_example),
            ("settings_advanced", self.settings_advanced),
            ("settings_privacy", self.settings_privacy),
            ("overlay_laboratory", self.overlays.laboratory_toggle),
            ("navigation_toggle", self.navigation_toggle),
            ("journal_primary", self.journal_banner.action),
            ("preview_build", self.preview_button), ("open_latest_review", self.dashboard.matches.latest),
            ("open_match_history", self.dashboard.matches.history), ("show_more_matches", self.match_history.more),
            ("draft_stats_tab", self.draft_screen.stats_tab), ("draft_build_tab", self.draft_screen.build_tab),
        ):
            self.automation.add(control, control_widget.text(), control_widget, "button")
        self.automation.add("draft_duel", "Матч против этого чемпиона", self.draft_screen.duel, "choice")
        for (role, title), card in zip(ROLES.items(), self.draft_screen.cards["allies"]):
            card.evidence_slot = role.lower()
            self.automation.add(f"draft_comments_{role.lower()}", f"Все комментарии · {title}",
                                card.more_comments, "button")
        for side, title in (("allies", "союзник"), ("enemies", "соперник")):
            for index, card in enumerate(self.draft_screen.cards[side], 1):
                if side == "enemies":
                    self.automation.add(f"draft_comments_enemies_{index}", f"Все комментарии · соперник {index}",
                                        card.more_comments, "button")
                self.automation.add(f"draft_role_{side}_{index}", f"Роль · {title} {index}",
                                    card.role_icon, "choice")
                self.automation.add(f"draft_details_{side}_{index}", f"Детали статистики · {title} {index}",
                                    card.insight_button, "button")
        for key, toggle in self.overlays.desktop.items():
            self.automation.add("overlay" if key == "build" else f"overlay_{key}", toggle.accessibleName(), toggle, "checkbox")
            edit = self.overlays.gallery.configure[key]
            self.automation.add(f"overlay_configure_{key}", edit.accessibleName(), edit, "button")
        for key, (title, widget, kind) in self.overlays.preferences_model.controls.items():
            self.automation.add(key, title, widget, kind)
        self.automation.add("site", "Адрес закрытого сайта", self.site, "text")
        self.automation.add("champion_search", "Чемпион", self.champion_input, "text")
        self.automation.add("preview_role", "Роль", self.role_input, "choice")
        self.automation.add("other_build", "Другие сборки", self.extra_build_choice, "choice")
        self.automation.add("otp_build", "Мейнеры", self.otp_choice, "choice")
        self.automation.add("rank_history_queue", "Очередь графика ранга", self.dashboard.queue, "choice")
        self.automation.add("profile_rank_queue", "Очередь ранга в профиле", self.profile_rail.queue, "choice")
        self.automation.add("overview_period", "Период сводки игрока", self.dashboard.summary_period, "choice")
        self.automation.add("history_filter_champion", "Фильтр истории: чемпион", self.match_history.filter_champion, "text")
        self.automation.add("history_filter_result", "Фильтр истории: результат", self.match_history.filter_result, "choice")
        self.automation.add("history_filter_queue", "Фильтр истории: очередь", self.match_history.filter_queue, "choice")
        self.automation.add("update_action", "Проверить или установить обновление", self.updates_page.action, "button")
        self.automation.add("update_github", "Все выпуски на GitHub", self.updates_page.github, "button")
        for key, widget, kind in (
            ("assistant_enabled", self.assistant_page.master, "checkbox"),
            ("assistant_voice", self.assistant_page.voice, "choice"),
            ("assistant_category", self.assistant_page.category, "choice"),
            ("assistant_role", self.assistant_page.role, "choice"),
            ("assistant_test", self.assistant_page.test, "button"),
            ("assistant_stop", self.assistant_page.stop, "button"),
            ("assistant_mute", self.assistant_mute, "button"),
        ):
            title = widget.text() if kind == "button" else widget.accessibleName()
            self.automation.add(key, title, widget, kind)
        for (scope, topic), widget in self.assistant_page.checks.items():
            self.automation.add(f"assistant_{scope.lower() or 'common'}_{topic}", widget.accessibleName(), widget, "checkbox")
        for key, widget, kind in (
            ("main_scroll", self.scroll, "scroll"),
            ("profile_scroll", self.menu_sidebar, "scroll"),
            ("open_update_offer", self.update_banner_button, "button"),
            ("assistant_volume", self.assistant_page.volume, "integer"),
            ("assistant_cs_target", self.assistant_page.cs, "number"),
            ("overlay_theme", self.overlays.desktop_theme, "choice"),
            ("overlay_scale", self.overlays.desktop_scale, "integer"),
            ("overlay_preview", self.overlays.desktop_preview, "checkbox"),
            ("game_overlay_scale", self.overlays.game_scale, "integer"),
            ("game_overlay_preview", self.overlays.game_preview, "toggle"),
            ("game_overlay_next_object", self.overlays.objective_preview, "button"),
            ("game_overlay_expand", self.overlays.drawer_header, "toggle"),
            ("game_overlay_scroll", self.overlays.drawer_scroll, "scroll"),
            ("overview_show_more", self.dashboard.matches.more, "button"),
        ):
            title = widget.accessibleName() or (widget.text() if hasattr(widget, "text") else "") or widget.toolTip() or key
            self.automation.add(key, title, widget, kind)
        for key, widget in self.overlays.in_game.items():
            self.automation.add(f"game_overlay_{key}", widget.text(), widget, "checkbox")
        for (scope, topic), widget in self.assistant_page.previews.items():
            self.automation.add(f"assistant_example_{scope.lower() or 'common'}_{topic}",
                                "Прослушать: " + self.assistant_page.checks[(scope, topic)].accessibleName(), widget, "button")
        for index, (_card, _title, _date, _body, link) in enumerate(self.updates_page.notes, 1):
            self.automation.add(f"update_notes_{index}", f"Полный патчноут · {index}", link, "button")
        self.live_feed = LiveFeed(self.companion, self)
        self.live_feed.options = self.overlays.preferences_model.options
        self.live_feed.purchase_enabled = lambda: self.overlays.desktop["purchase"].isChecked()
        self.live_feed.changed.connect(self.update_live_cards)
        self.home_active = None
        self.paint_snapshot()
        if self.auto_open_review and self.local_access.mode != "off" and not self.automation.start():
            self.security_hint.setText("Не удалось запустить локальный API. Закройте и снова откройте помощник.")

    def update_live_cards(self, contents):
        context = overlay_context(self.companion)
        limited = context.get("limited", False)
        session = context.get("generation"), context.get("gameId")
        playing = self.snapshot.get("phase") == "game" or (
            limited and self.snapshot.get("queueId") == context.get("queue"))
        current = (playing and context.get("active") and self.live_feed.session == session
                   and monotonic() - context.get("observedAt", 0) < 4)
        data = dict(contents) if current else {}
        if current and not limited and self.assistant.session == session and self.assistant.text_message and monotonic() < self.assistant.text_until:
            if self.assistant.flag("assistant/enabled", False):
                data["advice"] = {"title": "Подсказка", "lines": [self.assistant.text_message]}
        data["build"] = self.match_build if current and not limited and self.live_feed.build_session == session else None
        self.overlays.tools.observe(session if playing else None, self.snapshot.get("queueId"),
                                    self.live_feed.raw_snapshot if current else None, data, self.overlays.preferences_model,
                                    self.snapshot.get("comparisonPoints"))
        self.overlays.purchase_status = self.live_feed.purchase_status
        self.overlays.update_match(playing, data)

    @staticmethod
    def slot(layout):
        widget = QWidget()
        contents = QVBoxLayout(widget)
        contents.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(widget)
        return contents

    def update_assistant_button(self):
        enabled = self.assistant.flag("assistant/enabled", False)
        self.assistant_mute.setChecked(enabled)
        self.assistant_mute.setText("Голос: вкл" if enabled else "Голос: выкл")

    def build_menu_sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("sidebarContent")
        layout = self.sidebar_layout = QVBoxLayout(sidebar)
        layout.setSpacing(5)
        self.sidebar_identity = QHBoxLayout()
        self.sidebar_identity.setSpacing(8)
        self.sidebar_mark = icon_label(34, "")
        set_portrait(self.sidebar_mark, QPixmap(str(logo_path())), "L")
        self.sidebar_brand = label("LoL Helper", "dashboardBrand")
        self.sidebar_identity.addWidget(self.sidebar_mark)
        self.sidebar_identity.addWidget(self.sidebar_brand, 1)
        self.profile_rail = ProfileRail(self.artwork)
        layout.addWidget(self.profile_rail)
        layout.addSpacing(6)
        self.nav_buttons = {}
        for key, title in HOME_PAGES.items():
            control = button(title, lambda _checked=False, page=key: self.show_home_page(page),
                             "journalNav" if key in PRIMARY_PAGES else "dashboardNav")
            control.setAccessibleName(title)
            control.setToolTip(title)
            control.setIcon(navigation_icon(key))
            control.setIconSize(QSize(20, 20))
            self.nav_buttons[key] = control
            if key not in PRIMARY_PAGES:
                layout.addWidget(control)
        layout.addStretch()
        self.navigation_toggle = button("Свернуть меню", self.toggle_navigation, "tab")
        self.navigation_toggle.setAccessibleName("Свернуть меню навигации")
        layout.addWidget(self.navigation_toggle)
        scroll = QScrollArea()
        scroll.setObjectName("dashboardSidebar")
        scroll.setAccessibleName("Профиль и дополнительные разделы")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(sidebar)
        return scroll

    def build_journal_topbar(self):
        bar = QWidget()
        bar.setObjectName("journalTopbar")
        contents = self.topbar_layout = QGridLayout(bar)
        contents.setContentsMargins(18, 10, 18, 10)
        contents.setHorizontalSpacing(16)
        contents.setVerticalSpacing(8)
        contents.setColumnStretch(1, 1)
        contents.addLayout(self.sidebar_identity, 0, 0)
        navigation = self.primary_navigation = QHBoxLayout()
        navigation.setContentsMargins(0, 0, 0, 0)
        navigation.setSpacing(4)
        self.mode_menus = {}
        for key in PRIMARY_PAGES:
            if navigation.count():
                navigation.addStretch()
            navigation.addWidget(self.nav_buttons[key])
            if key in ("champions", "tiers"):
                menu = self.mode_menus[key] = ModeMenu(self, key, PRIMARY_PAGES[key])
                navigation.addWidget(menu)
        self.narrow_topbar = False
        contents.addLayout(navigation, 0, 1)
        self.topbar_status = QVBoxLayout()
        self.topbar_status.setContentsMargins(0, 0, 0, 0)
        contents.addLayout(self.topbar_status, 0, 2)
        return bar

    def sync_profile_queue(self):
        index = self.dashboard.queue.findData(self.profile_rail.queue.currentData())
        if index >= 0:
            self.dashboard.queue.setCurrentIndex(index)

    def reveal_focused_control(self, _previous, focused):
        if focused is None or not focused.isVisibleTo(self):
            return
        for scroll in (self.menu_sidebar, self.scroll):
            if scroll.widget().isAncestorOf(focused):
                scroll.ensureWidgetVisible(focused)

    def sync_chart_queue(self):
        with QSignalBlocker(self.profile_rail.queue):
            self.profile_rail.queue.setCurrentIndex(self.profile_rail.queue.findData(self.dashboard.queue.currentData()))
        self.profile_rail.paint_rank()

    def refresh_profile_rail(self):
        profile = self.snapshot.get("homeProfile") or {}
        summary = self.dashboard.summary_model(period="all")
        self.profile_rail.populate(profile, summary if profile.get("historyAvailable") else None)

    def open_champion_history(self, champion):
        mode = self.champions_page.mode.currentData()
        profile = self.snapshot.get("homeProfile") or {}
        if (not self.is_home() or mode in ("mastery", "synergy")
                or not any(row.get("portrait") == champion for row in mode_matches(profile.get("matches", []), mode))):
            return
        self.match_history.select_champion(champion, mode)
        self.show_home_page("history")

    def journal_action(self):
        if self.home_page in {"overview", "champions"}:
            self.show_home_page("history")
        elif self.home_page == "tiers":
            self.show_home_page("champions")
        elif self.home_page == "history":
            self.open_latest_review()
        elif self.home_page == "overlays":
            self.overlays.desktop_preview.setChecked(not self.overlays.desktop_preview.isChecked())

    def place_overlay_preferences(self):
        target = self.overlays_page_layout if self.home_active and self.home_page == "overlays" else self.settings_panel.layout()
        if self.overlays.preferences.parentWidget() is not target.parentWidget():
            target.insertWidget(0 if target is self.overlays_page_layout else 3, self.overlays.preferences)
        self.overlays.preferences.show()

    def toggle_navigation(self):
        self.settings.setValue("navigation/collapsed", not self.navigation_collapsed())
        self.arrange_home()

    def navigation_collapsed(self):
        return (self.settings.value("navigation/collapsed", type=bool)
                if self.settings.contains("navigation/collapsed") else self.width() < 900)

    def paint_navigation(self):
        collapsed = self.navigation_collapsed()
        self.sidebar_brand.setVisible(not collapsed)
        self.navigation_toggle.setIcon(navigation_icon("expand" if collapsed else "toggle"))
        self.navigation_toggle.setText("" if collapsed else "Свернуть меню")
        self.navigation_toggle.setToolTip("Развернуть меню" if collapsed else "Свернуть меню")
        self.navigation_toggle.setAccessibleName("Развернуть меню навигации" if collapsed else "Свернуть меню навигации")
        for key, control in self.nav_buttons.items():
            title = PRIMARY_PAGES.get(key, HOME_PAGES[key])
            if key == "updates" and self.updates_page.available:
                title += " •"
            control.setText(title if key in PRIMARY_PAGES else "" if collapsed else title)
            control.setAccessibleDescription("Текущий раздел" if key == self.home_page else "Открыть раздел " + HOME_PAGES[key])
            current = key == self.home_page
            if control.property("current") != current:
                control.setProperty("current", current)
                control.style().unpolish(control)
                control.style().polish(control)

    def update_update_notice(self):
        available = self.updates_page.available
        self.update_banner.setVisible(bool(available))
        self.update_banner_text.setText(f"Доступна новая версия LoL Helper {available.version}" if available else "")
        self.paint_navigation()

    def arrange_build(self, *, wide, compact=False):
        columns = 6 if wide and not compact else 3
        margins = (16, 13, 16, 13) if wide else (11, 9, 11, 9)
        self.build_contents.setContentsMargins(*margins)
        self.build_contents.setSpacing(10 if wide else 7)
        for index, (tile, _, name) in enumerate(self.item_slots):
            self.item_grid.removeWidget(tile)
            tile.setMinimumHeight(96 if wide else 77)
            name.setMinimumHeight(43 if wide else 28)
            self.item_grid.addWidget(tile, index // columns, index % columns)
        for index in range(6):
            self.item_grid.setColumnStretch(index, int(index < columns))
        direction = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        self.loadout_columns.setDirection(QBoxLayout.Direction.TopToBottom if compact else direction)
        self.loadout_columns.setSpacing(12 if wide else 6)
        self.import_actions.setDirection(direction)
        self.import_actions.setSpacing(8 if wide else 5)
        self.arrange_choices()
        self.build_contents.activate()
        self.build_panel.updateGeometry()

    def arrange_choices(self):
        columns = 1 if self.draft_active and self.height() >= 780 else 2
        if columns == self.choice_columns:
            return
        self.choice_columns = columns
        for index, widget in enumerate(self.choice_widgets):
            self.choice_grid.removeWidget(widget)
            self.choice_grid.addWidget(widget, index // columns, index % columns)
        for index in range(2):
            self.choice_grid.setColumnStretch(index, int(index < columns))

    def arrange_home(self):
        compact_sidebar = self.width() < 1180
        collapsed = self.navigation_collapsed()
        self.menu_sidebar.setFixedWidth(64 if collapsed else 220 if compact_sidebar else 248)
        inset = 8 if collapsed else 10 if compact_sidebar else 14
        self.sidebar_layout.setContentsMargins(inset, 14, inset, 12)
        margin = 14 if self.width() < 900 else 22
        self.body_layout.setContentsMargins(margin, 12, margin, 14)
        self.paint_navigation()
        narrow = self.width() < 1120
        for key in PRIMARY_PAGES:
            item = self.nav_buttons[key]
            compact = self.width() < 840
            if item.property("compact") != compact:
                item.setProperty("compact", compact)
                item.setIcon(QIcon() if compact else navigation_icon(key))
                item.style().unpolish(item)
                item.style().polish(item)
        if self.narrow_topbar != narrow:
            self.narrow_topbar = narrow
            self.topbar_layout.removeItem(self.primary_navigation)
            if narrow:
                self.topbar_layout.addLayout(self.primary_navigation, 1, 0, 1, 3)
            else:
                self.topbar_layout.addLayout(self.primary_navigation, 0, 1)
        self.profile_rail.setVisible(not collapsed)
        self.profile_rail.set_compact(compact_sidebar or self.height() < 850)
        self.dashboard.set_profile_external(not collapsed)
        if self.sidebar_brand.property("compact") != compact_sidebar:
            self.sidebar_brand.setProperty("compact", compact_sidebar)
            self.sidebar_brand.style().unpolish(self.sidebar_brand)
            self.sidebar_brand.style().polish(self.sidebar_brand)
            self.sidebar_brand.updateGeometry()
            self.sidebar_mark.setFixedSize(28 if compact_sidebar else 34, 28 if compact_sidebar else 34)
            self.sidebar_identity.setSpacing(6 if compact_sidebar else 8)
            set_portrait(self.sidebar_mark, QPixmap(str(logo_path())), "L")
        width = self.width() - self.menu_sidebar.width() - 2 * margin - self.scroll.verticalScrollBar().sizeHint().width()
        self.journal_banner.reflow(width)
        self.dashboard.reflow(width)
        self.match_history.reflow(width)
        self.settings_panel.setFixedWidth(min(694, width))
        compact = width < 660
        self.menu_header.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
        self.update_banner_layout.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
        self.assistant_page.reflow(width)
        if compact != self.build_compact:
            self.build_compact = compact
            self.search_row.setDirection(
                QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
            )
            self.arrange_build(wide=True, compact=compact)

    def show_home_page(self, page):
        if page != self.home_page:
            self.home_page = page
            self.set_notice("")
            self.scroll.verticalScrollBar().setValue(0)
        self.page_title.setText(HOME_PAGES[page])
        if page == "tiers":
            self.tier_list.activate()
        self.page_title.setVisible(page not in PRIMARY_PAGES and page != "formulas")
        for name, view in self.home_views.items():
            view.setVisible(name == page)
        self.paint_navigation()
        self.update_home_status()
        self.place_overlay_preferences()
        profile = self.snapshot.get("homeProfile") or {}
        self.journal_banner.configure(page, len(profile.get("matches", [])), bool(getattr(self, "latest_match", None)))

    def update_home_status(self):
        info = connection_view(self.snapshot)
        title = {"offline": "Клиент не подключён", "ready": "Клиент подключён"}.get(info.get("state"), info["title"])
        if self.snapshot.get("phase") == "Lobby":
            queue = self.snapshot.get("queueId")
            title = "Лобби Flex · ожидаем выбор чемпионов" if queue == 440 else "Лобби · ожидаем выбор чемпионов"
        self.home_connection.setText("Просмотр доступен без игры" if self.home_page == "builds" else title)
        self.home_connection.setWordWrap(True)
        self.home_connection.setMinimumWidth(0)
        self.home_connection.setMaximumWidth(300 if self.width() >= 1000 else self.width() - 44)

    def retry_connection(self):
        if (self.export_job is not None or self.role_change_pending
                or self.connection_retry_pending or self.connection_retry_running):
            return
        self.connection_retry_pending = True
        self.dashboard.retry.setEnabled(False)
        self.dashboard.retry.setToolTip("Повторное подключение уже ожидает выполнения.")
        self.dashboard.connection_message.setText("Повторяем подключение к клиенту…")

    def test_connection_voice(self):
        self.show_home_page("assistant")
        self.assistant_page.test.click()

    def set_home_active(self, home):
        if home == self.home_active:
            return
        self.home_active = home
        self.menu_sidebar.setVisible(home)
        self.journal_topbar.setVisible(home)
        self.menu_notice.parentWidget().setVisible(home and bool(self.notice.text()))
        self.settings_elsewhere.parentWidget().setVisible(not home and not self.draft_active)
        self.notice_home.parentWidget().setVisible(not home and not self.draft_active and bool(self.notice.text()))
        if home:
            self.build_home.addWidget(self.build_panel)
            self.settings_page.addWidget(self.settings_panel, alignment=Qt.AlignmentFlag.AlignLeft)
            self.menu_notice.addWidget(self.notice)
            self.arrange_home()
            self.show_home_page(self.home_page)
            controls = [*(c for key in PRIMARY_PAGES for c in (self.nav_buttons[key], self.mode_menus.get(key)) if c),
                        self.profile_rail.queue,
                        *(control for key, control in self.nav_buttons.items() if key not in PRIMARY_PAGES),
                        self.navigation_toggle, self.scroll, self.journal_banner.action, self.dashboard.queue,
                        self.dashboard.matches.latest, self.dashboard.matches.history, self.dashboard.summary_period,
                        self.champion_input, self.role_input, self.preview_button,
                        *self.choice_widgets, self.build_source_button,
                        self.settings_privacy, self.security_mode, self.privacy_retention,
                        self.overlays.preferences_model.profile,
                        *(control for key in self.overlays.gallery.order for control in
                          (self.overlays.desktop[key], self.overlays.gallery.configure[key])),
                        self.overlays.desktop_theme, self.overlays.desktop_scale,
                        *(widget for key, (_, widget, _) in self.overlays.preferences_model.controls.items()
                          if key != "overlay_profile"),
                        self.overlays.laboratory_toggle, self.overlays.desktop_preview,
                        self.settings_advanced, self.site, self.save_button, self.site_button, self.site_auto_review,
                        *self.assistant_page.focus_controls(),
                        self.updates_page.action, self.updates_page.github]
            for before, after in zip(controls, controls[1:]):
                QWidget.setTabOrder(before, after)
        else:
            self.settings_panel.setMinimumWidth(0)
            self.settings_panel.setMaximumWidth(694)
            self.settings_elsewhere.addWidget(self.settings_panel)
            if not self.draft_active:
                self.build_elsewhere.addWidget(self.build_panel)
                self.notice_home.addWidget(self.notice)
            self.place_overlay_preferences()
        self.settings_panel.setVisible(not self.draft_active)
        self.notice.setVisible(bool(self.notice.text()))

    def set_draft_active(self, active):
        if active == self.draft_active:
            return
        self.draft_active = active
        if not active:
            self.draft_screen.duel.clear()
            self.draft_screen.duel.hide()
            self.draft_screen.roster = None
        (self.draft_import_slot if active else self.home_import_slot).addWidget(self.auto_import.bar)
        self.auto_import.bar.show()
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if active else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.hero.setVisible(not active)
        self.settings_panel.setVisible(not active)
        self.draft_screen.setVisible(active)
        self.workspace.setVisible(not active)
        self.settings_elsewhere.parentWidget().setVisible(not active and not self.home_active)
        self.notice_home.parentWidget().setVisible(not active and not self.home_active and bool(self.notice.text()))
        if active:
            self.normal_geometry = self.geometry()
            self.draft_screen.show_tab("stats", "")
            self.draft_screen.build_layout.addWidget(self.build_panel)
            self.draft_screen.notice_slot.addWidget(self.notice)
            if not self.isMaximized():
                window = self.windowHandle()
                frame = window.frameMargins() if window else QMargins()
                self.setGeometry(draft_window_bounds(self.screen().availableGeometry(), frame))
            self.update_draft_layout()
            self.set_draft_focus_order()
            if self.isActiveWindow():
                tab = self.draft_screen.stats_tab
                tab.setFocus(Qt.FocusReason.OtherFocusReason)
                QTimer.singleShot(0, self, lambda: self.scroll.ensureWidgetVisible(tab) if tab.hasFocus() else None)
        else:
            build_slot = self.build_home if self.is_home() else self.build_elsewhere
            build_slot.addWidget(self.build_panel)
            notice_slot = self.menu_notice if self.is_home() else self.notice_home
            notice_slot.addWidget(self.notice)
            if self.normal_geometry is not None and not self.isMaximized():
                self.setGeometry(self.normal_geometry)
        self.build_compact = None
        self.arrange_build(wide=not active)
        self.notice.setVisible(bool(self.notice.text()))
        self.scroll.verticalScrollBar().setValue(0)

    def set_draft_tab(self, tab):
        if self.draft_active and tab in {"stats", "build"}:
            self.draft_screen.show_tab(tab, "")
            self.paint_snapshot()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.draft_active:
            self.update_draft_layout()
            self.arrange_choices()
        elif self.home_active:
            self.arrange_home()

    def update_draft_layout(self):
        margins = self.scroll.widget().layout().contentsMargins()
        available = self.width() - margins.left() - margins.right() - self.scroll.verticalScrollBar().sizeHint().width()
        compact = available < self.draft_screen.side_by_side_width()
        self.draft_screen.set_compact(compact)
        seconds = (self.snapshot.get("draft") or {}).get("seconds")
        if seconds is not None:
            self.import_timer.setText(f"{seconds // 60:02}:{seconds % 60:02}")
        self.import_timer.setVisible(compact and seconds is not None and self.snapshot.get("phase") == "draft")

    def set_draft_focus_order(self):
        screen = self.draft_screen
        controls = [self.scroll, screen.stats_tab, screen.build_tab, screen.duel, *self.choice_widgets,
                    self.build_source_button, self.import_button, self.spell_button]
        for cards in screen.cards.values():
            for card in cards:
                controls.extend((card.role_icon, card.insight_button, card.more_comments))
        for before, after in zip(controls, controls[1:]):
            QWidget.setTabOrder(before, after)

    def build_search(self):
        self.search_panel, contents = panel("homeSearch")
        contents.setContentsMargins(20, 17, 20, 20)
        contents.setSpacing(14)
        contents.addWidget(label("Поиск сборки", "homeSection"))
        self.build_access_hint = label(
            "Просматривайте сборки без запущенной игры. Импорт рун, предметов и заклинаний станет доступен "
            "в драфте после подтверждения чемпиона.", "homeSecondary", wrap=True)
        contents.addWidget(self.build_access_hint)
        fields = QHBoxLayout()
        fields.setSpacing(10)
        self.champion_input = QLineEdit()
        self.champion_names = QStringListModel(self.champion_input)
        completer = QCompleter(self.champion_names, self.champion_input)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setMaxVisibleItems(8)
        self.champion_input.setCompleter(completer)
        self.champion_input.setPlaceholderText("Начните вводить имя")
        self.champion_input.setMaxLength(48)
        self.champion_input.textChanged.connect(self.preview_input_changed)
        self.champion_input.returnPressed.connect(self.request_preview)
        self.role_input = QComboBox()
        for role, title in ROLES.items():
            self.role_input.addItem(title, role)
        self.role_input.setPlaceholderText("Выберите роль")
        self.role_input.setCurrentIndex(-1)
        self.role_input.currentIndexChanged.connect(self.preview_input_changed)
        for title, field, stretch in (("Чемпион", self.champion_input, 1), ("Роль", self.role_input, 0)):
            column = QVBoxLayout()
            column.setSpacing(6)
            field_label = label(title, "homeField")
            field_label.setBuddy(field)
            column.addWidget(field_label)
            column.addWidget(field)
            fields.addLayout(column, stretch)
        self.preview_button = button("Показать сборку", self.request_preview, "primary")
        self.search_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.search_row.setSpacing(10)
        self.search_row.addLayout(fields, 1)
        self.search_row.addWidget(self.preview_button, alignment=Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        contents.addLayout(self.search_row)
        self.build_example = button("Пример: Виктор · центр", self.fill_build_example, "tab")
        contents.addWidget(self.build_example, alignment=Qt.AlignmentFlag.AlignLeft)
        return self.search_panel

    def fill_build_example(self):
        self.champion_input.setText("Виктор" if "виктор" in self.champion_index else "Viktor")
        self.role_input.setCurrentIndex(self.role_input.findData("MIDDLE"))
        self.champion_input.setFocus()

    def build_preview_placeholder(self):
        self.preview_placeholder, contents = panel("homePlaceholder")
        contents.setContentsMargins(20, 18, 20, 19)
        contents.setSpacing(6)
        contents.addWidget(label("Предпросмотр сборки", "homeSection"))
        self.preview_hint = label("Здесь появятся предметы, руны и заклинания.", "homeSecondary", wrap=True)
        contents.addWidget(self.preview_hint)
        self.preview_message = label("", "notice", wrap=True)
        self.preview_message.hide()
        contents.addWidget(self.preview_message)
        return self.preview_placeholder

    def build_settings(self):
        settings_panel, contents = panel("homePanel")
        settings_panel.setMaximumWidth(694)
        contents.setContentsMargins(17, 15, 17, 16)
        contents.setSpacing(12)
        self.home_import_slot = self.slot(contents)
        self.home_import_slot.addWidget(self.auto_import.bar)
        self.build_privacy(contents)
        contents.addWidget(self.overlays.preferences)
        contents.addWidget(label("Игровые параметры сохраняются сразу при изменении.", "homeSecondary", wrap=True))
        self.settings_advanced = button("Дополнительно · сайт разбора матчей", lambda: None, "tab")
        self.settings_advanced.setCheckable(True)
        self.settings_advanced.setAccessibleName("Показать дополнительные настройки сайта")
        contents.addWidget(self.settings_advanced)
        self.site_settings = QWidget()
        site_contents = QVBoxLayout(self.site_settings)
        site_contents.setContentsMargins(0, 3, 0, 0)
        site_contents.setSpacing(10)
        site_contents.addWidget(label(
            "Необязательное подключение к сайту с подробностями матчей. Нужен запущенный сервер по этому адресу. "
            "Для сборок, оверлея и голосового помощника сайт не требуется.", "homeSecondary", wrap=True))
        self.settings_advanced.toggled.connect(self.site_settings.setVisible)
        self.site_settings.hide()
        contents.addWidget(self.site_settings)

        site_group = QVBoxLayout()
        site_group.setSpacing(6)
        site_label = label("Адрес закрытого сайта", "homeField")
        self.site = QLineEdit(self.settings.value("site", "", type=str))
        self.site.setMaxLength(512)
        self.site.setPlaceholderText("http://127.0.0.1:8000")
        self.site.returnPressed.connect(self.save)
        site_label.setBuddy(self.site)
        site_group.addWidget(site_label)
        site_group.addWidget(self.site)
        site_contents.addLayout(site_group)

        site_actions = QHBoxLayout()
        site_actions.setSpacing(8)
        self.save_button = button("Сохранить адрес", self.save)
        self.site_button = button("Открыть сайт", self.open_site)
        site_actions.addWidget(self.save_button)
        site_actions.addWidget(self.site_button)
        site_contents.addLayout(site_actions)
        self.site_auto_review = QCheckBox("Открывать разбор после матча")
        self.site_auto_review.setAccessibleDescription(
            "Браузер передаст номер завершённого матча сохранённому сайту. Для нового адреса нужно новое согласие.")
        site_contents.addWidget(self.site_auto_review)
        self.site_hint = label("", "homeSecondary", wrap=True)
        site_contents.addWidget(self.site_hint)
        self.site.textChanged.connect(self.refresh_review_consent)
        self.site_auto_review.toggled.connect(self.set_review_consent)
        self.refresh_review_consent()
        return settings_panel

    def eventFilter(self, watched, event):
        if watched is self.settings_panel and event.type() in (QEvent.Type.Show, QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            # Галерея меняет число колонок, подсказки переносятся. Учитываем высоту всей вкладки.
            height = watched.layout().totalHeightForWidth(watched.width())
            if height > 0 and height != watched.minimumHeight():
                watched.setMinimumHeight(height)
        return super().eventFilter(watched, event)

    def build_privacy(self, contents):
        self.settings_privacy = button("Конфиденциальность и локальный API", lambda: None, "tab")
        self.settings_privacy.setCheckable(True)
        contents.addWidget(self.settings_privacy)
        section = QWidget()
        fields = QVBoxLayout(section)
        fields.setContentsMargins(0, 4, 0, 4)
        fields.setSpacing(8)
        contents.addWidget(section)
        section.hide()
        self.settings_privacy.toggled.connect(section.setVisible)

        def choices(title, options, current):
            caption = label(title, "homeField")
            combo = QComboBox()
            caption.setBuddy(combo)
            for value, text in options.items():
                combo.addItem(text, value)
            combo.setCurrentIndex(combo.findData(current))
            fields.addWidget(caption)
            fields.addWidget(combo)
            return combo

        self.security_mode = choices("Доступ к локальному API", API_MODES, self.local_access.mode)
        if self.local_access.elevated:
            self.security_mode.model().item(self.security_mode.findData("full")).setEnabled(False)
        self.security_hint = label("", "homeSecondary", wrap=True)
        fields.addWidget(self.security_hint)
        self.security_mode.currentIndexChanged.connect(self.change_access)
        self.privacy_retention = choices("Срок использования офлайн-копий", RETENTION, self.privacy.days)
        self.privacy_hint = label("", "homeSecondary", wrap=True)
        fields.addWidget(self.privacy_hint)
        self.privacy_retention.currentIndexChanged.connect(self.change_retention)
        self.privacy_retention.setAccessibleDescription(
            "Режим общего ПК отключает сохранение профиля, графика ранга, целей и копий рун на диске.")
        self.refresh_privacy()

    def refresh_privacy(self):
        detail = {
            "off": "Приложение не принимает команды и запросы через локальный API.",
            "read": "Другие программы этой учётной записи Windows могут читать профиль и историю матчей.",
            "control": "Программы этой учётной записи Windows могут читать историю и менять настройки интерфейса.",
            "full": "До закрытия программы разрешены также импорт в LoL, действия в драфте, переходы на сайты и обновление.",
        }[self.local_access.mode]
        if self.local_access.elevated:
            detail += " Полный доступ недоступен. Запустите помощник без прав администратора."
        elif self.local_access.mode == "control":
            detail += " Для импорта, действий в драфте, переходов на сайты и обновления нужен полный доступ."
        self.security_hint.setText(detail)
        self.security_mode.setAccessibleDescription(detail)
        self.privacy_hint.setText(
            ("Офлайн-профиль доступен после выхода из LoL. Срок отсчитывается с последнего сохранения. "
             "На общем ПК выберите режим без копии." if self.privacy.days else
             "Профиль, график ранга, цели и копии рун доступны только в этом сеансе. "
             "После отключения клиента профиль скрывается.") + " Старые файлы остаются на диске.")

    def change_access(self):
        mode = self.security_mode.currentData()
        if mode not in API_MODES or mode == "full" and self.local_access.elevated:
            with QSignalBlocker(self.security_mode):
                self.security_mode.setCurrentIndex(self.security_mode.findData(self.local_access.mode))
            return
        previous = self.local_access.mode
        self.local_access.mode = mode
        if mode != "full":
            self.settings.setValue(MODE_KEY, mode)
            self.settings.sync()
        self.refresh_privacy()
        if mode == "off":
            # Сразу отклоняем новые команды. Сначала успеваем отдать подтверждение отключения.
            QTimer.singleShot(100, self, self.close_disabled_api)
        elif previous == "off" and (self.auto_open_review or "--test-api" in sys.argv):
            if not self.automation.start(legacy=self.auto_open_review):
                self.security_hint.setText("Не удалось запустить локальный API. Закройте и снова откройте помощник.")

    def close_disabled_api(self):
        if self.local_access.mode == "off":
            self.automation.close()

    def change_retention(self):
        self.privacy.change(self.settings, self.privacy_retention.currentData())
        self.refresh_privacy()
        self.paint_snapshot()

    def update_champion_index(self):
        catalog = getattr(self.companion, "catalog", {})
        if catalog is self.champion_catalog:
            return
        if self.preview_options and self.preview_patch != catalog.get("patch"):
            self.preview_options = {}
            self.preview_choice = None
            self.set_preview_message("Патч обновился. Загрузите сборку ещё раз.")
        self.champion_catalog = catalog
        entries = {alias: int(cid) for cid, key in catalog.get("ids", {}).items()
                   for alias in (catalog.get("names", {}).get(key, key), key)}
        self.champion_index = {alias.casefold(): cid for alias, cid in entries.items()}
        self.champion_names.setStringList(sorted(entries, key=str.casefold))

    def build_loadout(self):
        self.loadout_panel, contents = panel("loadout")
        contents.setContentsMargins(11, 8, 11, 9)
        self.loadout_columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.loadout_columns.setSpacing(12)
        self.runes = QWidget()
        runes = QVBoxLayout(self.runes)
        runes.setContentsMargins(0, 0, 0, 0)
        runes.setSpacing(5)
        runes.addWidget(label("Руны", "captionStrong"))
        rune_groups = QHBoxLayout()
        rune_groups.setSpacing(11)
        self.rune_icons = []
        for sizes in ((30, 26, 26, 26), (26, 26), (22, 22, 22)):
            row = QHBoxLayout()
            row.setSpacing(4)
            icons = [icon_label(size, "rune") for size in sizes]
            for icon in icons:
                row.addWidget(icon)
            self.rune_icons.append(icons)
            rune_groups.addLayout(row)
        rune_groups.addStretch()
        runes.addLayout(rune_groups)
        self.loadout_columns.addWidget(self.runes, 1)

        self.spells = QWidget()
        spells = QVBoxLayout(self.spells)
        spells.setContentsMargins(0, 0, 0, 0)
        spells.setSpacing(5)
        spells.addWidget(label("Заклинания", "captionStrong"))
        spell_row = QHBoxLayout()
        spell_row.setSpacing(11)
        self.spell_icons = []
        for _ in range(2):
            cell = QWidget()
            row = QHBoxLayout(cell)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(5)
            icon = icon_label(29, "icon")
            name = label("", "caption")
            row.addWidget(icon)
            row.addWidget(name)
            spell_row.addWidget(cell)
            self.spell_icons.append((cell, icon, name))
        spells.addLayout(spell_row)
        self.loadout_columns.addWidget(self.spells)
        contents.addLayout(self.loadout_columns)
        self.loadout_panel.hide()
        return self.loadout_panel

    def set_notice(self, text, *, draft_key=None):
        self.notice_draft_key = draft_key
        self.notice.setText(text)
        self.notice.setVisible(bool(text))
        self.notice_home.parentWidget().setVisible(bool(text) and not self.home_active and not self.draft_active)
        self.menu_notice.parentWidget().setVisible(bool(text) and bool(self.home_active))

    def validated_site(self, address=None):
        site = (self.site.text() if address is None else address).strip().rstrip("/")
        message = "Введите адрес закрытого сайта без пути."
        if (len(site) > 512 or not site.isprintable() or any(c.isspace() for c in site)
                or any(ch in site for ch in "\\%?#")):
            raise ValueError(message)
        try:
            url = urlsplit(site)
            port = url.port
        except ValueError:
            raise ValueError(message) from None
        local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
        parsed = QUrl(site, QUrl.ParsingMode.StrictMode)
        if ((url.scheme != "https" and not local) or not url.hostname or not parsed.host()
                or url.username is not None or url.path or url.query or url.fragment
                or port == 0 or url.netloc.endswith(":") or not parsed.isValid()
                or parsed.scheme() != url.scheme or parsed.port() != (port or -1)
                or local and parsed.host() != url.hostname):
            raise ValueError(message)
        return bytes(parsed.toEncoded()).decode("ascii")

    def saved_site(self):
        try:
            return self.validated_site(self.settings.value("site", "", type=str))
        except ValueError:
            return ""

    def has_review_consent(self, site=None):
        site = self.saved_site() if site is None else site
        return bool(site and self.settings.value("privacy/reviewOrigin", "", type=str) == site)

    def refresh_review_consent(self):
        saved = self.saved_site()
        try:
            current = self.validated_site()
        except ValueError:
            current = ""
        with QSignalBlocker(self.site_auto_review):
            self.site_auto_review.setEnabled(bool(saved and current == saved))
            self.site_auto_review.setChecked(self.has_review_consent(saved))
        if saved:
            # Разрешаем перенос даже очень длинного имени получателя.
            address = "\u200b".join(saved[i:i+24] for i in range(0, len(saved), 24))
            self.site_hint.setText(f"При открытии разбора сайт {address} получит номер матча. "
                                   + ("Сначала сохраните новый адрес." if current != saved else
                                      "При смене адреса автоматическое открытие выключится."))
        else:
            self.site_hint.setText("Сохраните адрес, чтобы разрешить передачу номера завершённого матча через браузер.")

    def set_review_consent(self, enabled):
        saved = self.saved_site()
        if enabled:
            try:
                if saved and saved == self.validated_site():
                    self.settings.setValue("privacy/reviewOrigin", saved)
            except ValueError:
                pass
        else:
            self.settings.remove("privacy/reviewOrigin")
        self.settings.sync()
        self.refresh_review_consent()

    def save(self):
        try:
            site = self.validated_site() if self.site.text().strip() else ""
            if not site or site != self.saved_site():
                self.settings.remove("privacy/reviewOrigin")
                self.auto_review_retry = None
            self.settings.setValue("site", site)
            self.settings.sync()
            self.refresh_review_consent()
            self.set_notice("Адрес сайта сохранён." if site else "Адрес сайта удалён.")
        except ValueError as error:
            self.set_notice(str(error))

    def open_site(self, *, saved=False, path=None, automatic=False):
        try:
            address = self.settings.value("site", "", type=str) if saved else None
            site = self.validated_site(address)
        except ValueError as error:
            self.set_notice(str(error))
            if self.home_active:
                self.scroll.ensureWidgetVisible(self.notice)
            return False
        if automatic and not self.has_review_consent(site):
            return False
        match_id = self.snapshot.get("matchId") if saved else None
        destination = path or (f"/matches/{match_id}" if match_id else "/")
        if destination != "/" and not re.fullmatch(r"/matches/(?:EUW1_[0-9]{1,20}|latest)", destination):
            self.set_notice("Некорректный номер матча. Откройте историю заново.")
            return False
        if not QDesktopServices.openUrl(QUrl(site + destination, QUrl.ParsingMode.StrictMode)):
            self.set_notice("Не удалось открыть браузер.")
            return False
        return True

    def open_latest_review(self):
        match_id = self.snapshot.get("matchId") or (self.latest_match or {}).get("id")
        self.open_match_review(match_id or "latest")

    def open_match_review(self, match_id):
        self.open_site(saved=True, path=f"/matches/{match_id}")

    def is_home(self):
        return self.snapshot.get("home", self.snapshot.get("phase", "offline") in HOME_PHASES)

    def can_restart(self):
        return (self.is_home() and self.export_job is None
                and self.snapshot.get("phase") in HOME_PHASES
                and not self.snapshot.get("pollFailed")
                and self.companion.restart_allowed() is True)

    def current_preview_target(self):
        champion = self.champion_index.get(self.champion_input.text().strip().casefold())
        return champion, self.role_input.currentData()

    def update_preview_context(self):
        generation = self.snapshot.get("flowGeneration")
        account = ((self.snapshot.get("homeProfile") or {}).get("profile") or {}).get("riot")
        # The profile may be absent during a match or a temporary read failure.
        # Keep the last confirmed identity only within the same LCU generation.
        if not account and self.preview_session_context and generation == self.preview_session_context[0]:
            account = self.preview_session_context[1]
        context = generation, account
        if context == self.preview_session_context:
            return
        self.preview_session_context = context
        self.preview_revision += 1
        had_preview = bool(self.preview_options) or self.preview_job is not None
        self.preview_options = {}
        self.preview_choice = None
        if had_preview:
            self.set_preview_message(
                "Сессия клиента изменилась. Дождитесь завершения предыдущего запроса и загрузите сборку заново."
                if self.preview_job is not None else "Сессия клиента изменилась. Загрузите сборку заново.")

    def set_preview_message(self, text):
        self.preview_message.setText(text)
        self.preview_message.setVisible(bool(text))
        self.preview_hint.setVisible(not text)

    def preview_input_changed(self, *_args):
        if self.current_preview_target() != self.preview_target:
            self.preview_options = {}
            self.preview_choice = None
            self.set_preview_message(
                "Загружаем предыдущую сборку. Дождитесь завершения, затем нажмите «Показать сборку»."
                if self.preview_job is not None else "")
        elif self.preview_job is not None:
            self.set_preview_message("Загружаем сборку…")
        self.paint_snapshot()

    def request_preview(self):
        if not self.is_home() or self.preview_job is not None:
            return
        self.update_preview_context()
        target = self.current_preview_target()
        if not all(target):
            self.set_preview_message("Выберите чемпиона из списка и укажите роль.")
            return
        self.preview_options = {}
        self.preview_choice = None
        self.preview_target = target
        self.preview_patch = self.companion.catalog.get("patch")
        self.preview_request_revision = self.preview_revision
        self.set_preview_message("Загружаем сборку…")
        self.preview_job = self.preview_executor.submit(self.companion.preview_build, *target, include_specials=True)
        focused = self.preview_button.hasFocus()
        self.paint_snapshot()
        if focused:
            self.preview_action_focus = self.focusWidget()

    def finish_preview(self):
        if not self.preview_job or not self.preview_job.done():
            return
        self.update_preview_context()
        job, self.preview_job = self.preview_job, None
        previous_focus, self.preview_action_focus = self.preview_action_focus, None
        if self.preview_request_revision != self.preview_revision:
            self.set_preview_message("Сессия клиента изменилась. Нажмите «Показать сборку», чтобы загрузить новый вариант.")
        elif self.preview_target == self.current_preview_target():
            options = {}
            if self.preview_patch != self.companion.catalog.get("patch"):
                message = "Патч обновился. Загрузите сборку ещё раз."
            else:
                try:
                    options = job.result()
                    message = "" if options else "Для этой роли нет сборки на текущем патче."
                except SOURCE_ERRORS:
                    message = "Источник сборок временно недоступен. Попробуйте ещё раз."
            self.preview_options = options
            self.set_preview_message(message)
        else:
            self.set_preview_message("Выбор изменён. Нажмите «Показать сборку», чтобы загрузить новый вариант.")
        restore_focus = previous_focus is not None and self.focusWidget() is previous_focus
        self.paint_snapshot()
        if restore_focus and self.is_home() and self.isActiveWindow():
            self.preview_button.setFocus(Qt.FocusReason.OtherFocusReason)
            self.scroll.ensureWidgetVisible(self.preview_button)

    def choose_variant(self, choice):
        if self.is_home() and choice in self.preview_options:
            self.preview_choice = choice
            self.paint_snapshot()
        elif self.snapshot.get("phase") == "draft" and choice in self.snapshot.get("buildOptions", {}):
            self.choice = choice
            self.chosen_manually = True
            self.paint_snapshot()

    def choose_special_build(self, combo, index):
        if index >= 0:
            self.choose_variant(combo.itemData(index))

    def open_build_source(self):
        if source := (self.shown_build or {}).get("sourceUrl"):
            if isinstance(source, str) and source.startswith("https://lol.fandom.com/wiki/") and len(source) <= 2048:
                url = QUrl(source, QUrl.ParsingMode.StrictMode)
                if (url.isValid() and url.authority() == "lol.fandom.com" and not url.hasQuery()
                        and not url.hasFragment() and url.path().startswith("/wiki/") and "\\" not in url.path()
                        and ".." not in url.path().split("/") and url.path().isprintable()):
                    if QDesktopServices.openUrl(url):
                        return
            self.set_notice("Не удалось открыть проверенную ссылку на источник сборки.")

    def paint_special_builds(self, options, choice, can_choose):
        groups = {self.otp_choice: {}, self.extra_build_choice: {}}
        for key, build in options.items():
            if key not in self.choices and build.get("title"):
                combo = self.otp_choice if key.startswith("otp:") else self.extra_build_choice
                groups[combo][key] = build
        for combo, builds in groups.items():
            with QSignalBlocker(combo):
                combo.populate(builds)
                combo.select_key(choice)
            combo.setVisible(can_choose and bool(builds))
            combo.setEnabled(self.export_job is None and not self.role_change_pending)
        self.build_source_button.setVisible(can_choose and bool((self.shown_build or {}).get("sourceUrl")))

    def import_build(self, *, spells_only=False, selected_parts=None, restore=None):
        if (self.export_job is not None or self.role_change_pending
                or self.snapshot.get("phase") != "draft" or not self.snapshot.get("locked")):
            return
        button = self.spell_button if spells_only else self.import_button
        focused = button.hasFocus()
        draft_key = self.snapshot.get("draftKey")
        draft_id = draft_key[3] if draft_key else None
        parts = selected_parts or (("runes",) if restore else manual_import_parts(self.shown_build, spells_only))
        if not parts:
            return
        self.auto_import.record(parts)
        self.pending_build = (self.flow_generation, draft_key, self.shown_build) if "items" in parts else None
        self.set_notice("Автоимпорт…" if selected_parts else "Импортируем…", draft_key=draft_key)
        extra = {"selected_parts": parts, "restore": restore} if selected_parts or restore else {"manual_parts": parts}
        self.export_job = self.executor.submit_priority(
            0, self.companion.export, draft_key, self.choice, spells_only,
            revision=(self.shown_build or {}).get("revision", ""), **extra,
        )
        self.paint_snapshot()
        if focused:
            self.draft_action_focus = draft_id, button, self.focusWidget()

    def role_picker(self, side, slot):
        return next((card.role_icon for card in self.draft_screen.cards.get(side, [])
                     if card.data.get("roleSlot") == slot), None)

    def set_draft_role(self, side, slot, role):
        draft_id = (self.snapshot.get("draft") or {}).get("gameId")
        if (self.role_change_pending or self.export_job is not None or not draft_id or slot is None
                or self.snapshot.get("phase") not in DRAFT_PHASES):
            return
        picker = self.role_picker(side, slot)
        focused = picker and (picker.hasFocus() or picker.view().hasFocus() or picker.view().isVisible())
        self.role_change_pending = True
        self.job = self.executor.submit(self.companion.snapshot, home=True,
                                        role_change=(draft_id, side, slot, role))
        self.paint_snapshot()
        if focused:
            self.draft_action_focus = draft_id, (side, slot), self.focusWidget()

    def paint_draft_action_result(self):
        saved, self.draft_action_focus = self.draft_action_focus, None
        restore = saved and self.isActiveWindow() and self.focusWidget() is saved[2]
        self.paint_snapshot()
        if restore and saved[0] == (self.snapshot.get("draft") or {}).get("gameId"):
            target = self.role_picker(*saved[1]) if isinstance(saved[1], tuple) else saved[1]
            if target and target.isVisible() and target.isEnabled():
                target.setFocus(Qt.FocusReason.TabFocusReason)
                self.scroll.ensureWidgetVisible(target)

    def poll(self):
        self.finish_preview()
        if self.export_job:
            if not self.export_job.done():
                return
            job, self.export_job = self.export_job, None
            try:
                report = job.result()
                if self.pending_build:
                    self.auto_import.finish_items(report)
                    if report.get("itemsSaved"):
                        self.applied_build = self.pending_build
                self.auto_import.last = report["results"]
                message = " · ".join(self.auto_import.last)
            except SOURCE_ERRORS:
                message = "Клиент LoL временно недоступен."
                self.auto_import.last = [message]
            self.pending_build = None
            self.set_notice(message, draft_key=self.notice_draft_key)
            self.paint_draft_action_result()
        if self.job:
            if not self.job.done():
                return
            job, self.job = self.job, None
            previous = self.snapshot
            retried, self.connection_retry_running = self.connection_retry_running, False
            try:
                self.snapshot = job.result()
            except SOURCE_ERRORS:
                self.snapshot = {"phase": "offline", "pollFailed": True}
            role_changed, self.role_change_pending = self.role_change_pending, False
            if role_changed:
                self.paint_draft_action_result()
            elif retried or self.snapshot != previous or self.champion_catalog is not self.companion.catalog:
                self.paint_snapshot()
        if parts := self.auto_import.ready():
            self.import_build(selected_parts=parts)
            return
        self.open_pending_review()
        options = {"home": True, "history_limit": self.match_history.limit}
        if self.connection_retry_pending:
            options["refresh_connection"] = True
            self.connection_retry_pending = False
            self.connection_retry_running = True
        self.job = self.executor.submit(self.companion.snapshot, **options)

    def current_profile_account(self):
        # Запрос профиля выполняется в другом потоке. Сверяем сеанс и снимок
        # перед записью, не передавая служебный ключ аккаунта в локальный API.
        owner = getattr(self.companion, "home_profile", None)
        if not isinstance(owner, dict) or not isinstance(owner.get("_accountKey"), str):
            return None
        generation = getattr(self.companion, "flow_generation", None)
        if type(generation) is int and generation != self.snapshot.get("flowGeneration"):
            return None
        if (getattr(self.companion, "profile_cached", False) is True
                or (self.snapshot.get("connection") or {}).get("profileCached")):
            return None
        if self.is_home():
            profile = self.snapshot.get("homeProfile") or {}
            if not profile or profile.get("profile") != owner.get("profile") or profile.get("matches") != owner.get("matches"):
                return None
        return owner["_accountKey"]

    def paint_snapshot(self):
        connection = self.snapshot.get("connection") or {}
        if connection.get("profileCached") and not self.profile_memory.allows_cached(self.snapshot.get("homeProfile")):
            self.snapshot = dict(self.snapshot, homeProfile=None, latestMatch=None, analysisUnavailable=[],
                                 connection=dict(connection, profileCached=False, profileAvailable=False,
                                                 savedAt=None, history="unavailable"))
        self.update_preview_context()
        phase = self.snapshot.get("phase")
        home = self.is_home()
        self.coach.setEnabled(home)
        if not home and (self.coach.rows or self.coach.account) and not self.coach.bound():
            self.coach.populate({}, None)
        leaving_home = self.home_active and not home
        drafting = phase in DRAFT_PHASES
        if self.notice_draft_key is not None and (not drafting or self.notice_draft_key != self.snapshot.get("draftKey")):
            self.set_notice("")
        self.set_draft_active(drafting)
        self.auto_import.refresh()
        if drafting:
            roster = self.snapshot.get("draft") or {}
            goal = self.coach.model.get("goal") or {}
            key = self.snapshot.get("draftKey")
            message = ""
            if (goal and key and [self.snapshot.get("queueId"), key[1]] == goal["group"]
                    and len(goal["games"]) < 5 and roster.get("profileConfirmed")):
                message = self.coach.progress.text()
            self.draft_screen.goal.setVisible(bool(message))
            self.draft_screen.goal.setText(message)
            self.draft_screen.update_roster(roster)
            self.update_draft_layout()
            can_change_role = (bool(roster.get("gameId")) and not self.snapshot.get("draftInterrupted")
                               and not self.role_change_pending and self.export_job is None)
            for cards in self.draft_screen.cards.values():
                for card in cards:
                    card.role_icon.setEnabled(can_change_role)
        else:
            self.import_timer.hide()
        self.update_champion_index()
        self.formulas_page.setEnabled(home and phase in HOME_PHASES)
        self.set_home_active(home)
        self.preview_button.setEnabled(self.preview_job is None)
        if home or leaving_home:
            profile = (self.snapshot.get("homeProfile") or {}) if home else {}
            self.latest_match = self.snapshot.get("latestMatch") if home else None
            if home:
                self.update_home_status()
                self.coach.populate(profile, self.current_profile_account(), current_account=self.current_profile_account)
            self.dashboard.populate(profile, connection_view(self.snapshot))
            self.dashboard.retry.setEnabled(not self.connection_retry_pending and not self.connection_retry_running
                                            and self.export_job is None
                                            and not self.role_change_pending
                                            and not (self.snapshot.get("connection") or {}).get("refreshing", False))
            self.dashboard.retry.setToolTip("Загрузка профиля или действие клиента уже выполняется. Дождитесь завершения."
                                           if not self.dashboard.retry.isEnabled() else "Повторно найти клиент и загрузить профиль.")
            self.match_history.populate(profile.get("matches", []), profile.get("historyAvailable", False),
                                        profile.get("historyHasMore", False))
            self.champions_page.populate(profile)
            self.tier_list.populate(profile)
            self.refresh_profile_rail()
            self.journal_banner.configure(self.home_page, len(profile.get("matches", [])), bool(self.latest_match))
        options = self.preview_options if home else self.snapshot.get("buildOptions", {})
        draft_key = self.snapshot.get("draftKey")
        generation = self.snapshot.get("flowGeneration")
        if (generation != self.flow_generation or draft_key is not None and draft_key != self.draft_key
                or draft_key is None and phase not in {"game", "ended"}):
            self.flow_generation, self.draft_key = generation, draft_key
            self.choice = self.draft_build = None
            self.chosen_manually = False
        if self.applied_build and (self.applied_build[0] != generation or phase not in DRAFT_PHASES | {"game"}):
            self.applied_build = None
        choice = self.preview_choice if home else self.choice
        if options and (choice not in options or (drafting and not self.chosen_manually and "pick" in options)):
            choice = next(iter(options))
            if home:
                self.preview_choice = choice
            else:
                self.choice = choice
                self.chosen_manually = False
        build = options.get(choice) or (None if home else self.snapshot.get("build"))
        if drafting:
            self.draft_build = build
        self.match_build = None
        if phase == "game" and draft_key is not None:
            if self.applied_build and self.applied_build[:2] == (generation, draft_key):
                self.draft_build = self.applied_build[2]
            elif self.draft_build is None or (self.draft_build.get("riotFallback") and build and build.get("items")):
                self.draft_build = build
            self.match_build = build = self.draft_build
        self.live_feed.build = self.match_build
        self.live_feed.build_session = (generation, draft_key[3]) if self.match_build and draft_key else None
        self.stage.setText(PHASE_LABELS.get(phase, "ЛОББИ"))
        if build:
            patch = build.get('patch') or 'не подтверждён'
            context = f"{build['role']}  ·  Патч {patch}  ·  {build['source']}"
            self.headline.setText(build["champion"])
            self.status.setText(context)
            if home:
                self.preview_champion.setText(build["champion"])
                self.preview_context.setText(context)
        else:
            self.headline.setText(PHASES.get(phase, "Лобби подключено · ожидаем выбор чемпионов"))
            self.status.clear()
        self.hero.setVisible(not home and not drafting)
        self.game_header.setVisible(not home)
        self.status.setVisible(bool(self.status.text()))
        self.workspace.setVisible(home)
        self.build_elsewhere.parentWidget().setVisible(not home and not drafting and bool(build))
        self.preview_placeholder.setVisible(home and not build)
        self.preview_hero.setVisible(home and bool(build))
        self.build_heading.setVisible(not home and not drafting)
        self.build_panel.setVisible(bool(build))
        if drafting:
            details = "" if build else self.headline.text()
            if self.snapshot.get("draftInterrupted"):
                details = "Связь с клиентом LoL прервалась. Импорт приостановлен."
            self.draft_screen.show_tab(self.draft_screen.tab, details)
        if build != self.shown_build:
            self.shown_build = build
            self.render_art()
        self.paint_build_controls(build, options, choice, home=home, phase=phase)
        self.review_button.setVisible(bool(self.snapshot.get("matchId")) and not home)
        self.open_pending_review()
        self.update_live_cards(self.live_feed.contents)

    def paint_build_controls(self, build, options, choice, *, home, phase):
        can_choose = home or phase == "draft"
        self.paint_special_builds(options, choice, can_choose)
        reserve = (build or {}).get("riotFallback")
        heading = (build or {}).get("itemHeading") or "Порядок покупки"
        if reserve:
            if can_choose and any(key.startswith("otp:") for key in options):
                heading = "Сборки с предметами в списке «Мейнеры»"
            elif can_choose and any(option.get("items") for option in options.values()):
                heading = "Выберите другую сборку для просмотра предметов"
            elif self.snapshot.get("buildsLoading"):
                heading = "Загружаем сборки с предметами…"
            else:
                heading = "На странице Riot нет рекомендаций предметов"
        self.item_heading.setText(heading)
        equipped = {item["id"] for item in (build or {}).get("items", [])}
        alternates = [f"{item['name']} · {item['reason']}" for item in self.snapshot.get("situationalItems", [])
                     if item["id"] not in equipped]
        self.situational.setText("Ситуативно\n" + "\n".join(alternates) if alternates else "")
        self.situational.setVisible(phase in DRAFT_PHASES and bool(alternates))
        sample = build.get("sample") if build else None
        rate = build.get("winRate") if build else None
        stats = ""
        if sample and rate is not None:
            count = f"{sample:,}".replace(",", " ")
            percentage = f"{rate:.1f}".replace(".", ",")
            stats = f"{percentage}% побед · игр: {count}"
        self.stats.setText(stats)
        self.stats.setToolTip((build or {}).get("source", ""))
        self.stats.setVisible(bool(stats))
        spells = build.get("spellNames", []) if build else []
        compatibility = (build or {}).get('compatibility') or {}
        checked_parts = compatibility.get('parts') or {}
        parts = manual_import_parts(build, False)
        can_apply_spells = bool(manual_import_parts(build, True))
        can_import = bool(self.snapshot.get("locked")) and self.export_job is None and not self.role_change_pending
        for key, option in self.choices.items():
            option.setChecked(choice == key)
            option.setVisible(can_choose and len(options) > 1 and key in options)
            option.setEnabled(self.export_job is None and not self.role_change_pending)
            option.setToolTip((options.get(key) or {}).get("source", ""))
        self.import_button.setVisible(phase == "draft")
        self.import_button.setEnabled(can_import and bool(parts))
        self.import_button.setText({
            ("runes", "items"): "Импортировать руны и предметы",
            ("runes",): "Импортировать руны",
            ("items",): "Импортировать предметы",
            (): "Импорт недоступен",
        }[parts])
        lock_hint = "Зафиксируйте чемпиона в клиенте LoL, чтобы применить сборку."
        awaiting_lock = phase == "draft" and not self.snapshot.get("locked") and not self.snapshot.get("draftInterrupted")
        if reserve:
            explanations = [message for part in ('runes', 'spells')
                            for message in checked_parts.get(part, {}).get('errors', [])]
        else:
            explanations = list(compatibility.get('errors', []))
        explanations.extend(compatibility.get('warnings', []))
        hint = lock_hint if awaiting_lock else ' '.join(dict.fromkeys(explanations))
        self.import_hint.setText(hint)
        self.import_hint.setVisible(bool(hint))
        self.import_button.setToolTip(hint if awaiting_lock or len(parts) < 2 else "")
        self.spell_button.setToolTip(lock_hint if awaiting_lock else "")
        self.spell_button.setVisible(phase == "draft" and bool(spells))
        self.spell_button.setEnabled(can_import and can_apply_spells)

    def open_pending_review(self):
        match_id = self.snapshot.get("matchId")
        if (not self.auto_open_review or not match_id or not self.snapshot.get("postGameReady")
                or match_id == self.auto_review_opened):
            return
        address = self.saved_site()
        if not self.has_review_consent(address):
            return
        now = monotonic()
        key = match_id, address
        if self.auto_review_retry and self.auto_review_retry[0] == key and now < self.auto_review_retry[1]:
            return
        if self.open_site(saved=True, automatic=True):
            self.auto_review_opened = match_id
            self.auto_review_retry = None
        else:
            self.auto_review_retry = key, now + REVIEW_RETRY_SECONDS

    def render_art(self):
        build = self.shown_build or {}
        champion = build.get("championKey")
        version = build.get("assetVersion")
        splash = f"{DDRAGON}/cdn/img/champion/splash/{champion}_0.jpg" if champion else None
        art = self.artwork.image(splash)
        self.hero.set_art(art)
        self.preview_hero.set_art(art)
        items = build.get("items", [])
        for index, (tile, icon, name) in enumerate(self.item_slots):
            if index >= len(items):
                tile.hide()
                continue
            item = items[index]
            name.setText(item["name"])
            tile.setToolTip(item["name"])
            tile.show()
            url = f"{DDRAGON}/cdn/{version}/img/item/{item['id']}.png" if version else None
            self.artwork.set_icon(icon, item["name"], url)
        self.render_loadout(build, version or self.loadout_catalog["version"])

    def render_loadout(self, build, version):
        runes = build.get("runes", [])
        shards = build.get("shards", [])
        spell_names = build.get("spellNames", [])
        spell_ids = build.get("spellIds", [])
        rune_catalog = self.loadout_catalog["runes"]
        spell_catalog = self.loadout_catalog["spells"]
        for icons, ids in zip(self.rune_icons, (runes[:4], runes[4:6], shards[:3])):
            for index, icon in enumerate(icons):
                icon.setVisible(index < len(ids))
                if index < len(ids):
                    rune = rune_catalog.get(str(ids[index]))
                    title = rune["name"] if rune else f"Руна {ids[index]}"
                    url = f"{DDRAGON}/cdn/img/{rune['image']}" if rune else None
                    self.artwork.set_icon(icon, title, url)
        for index, (cell, icon, name) in enumerate(self.spell_icons):
            cell.setVisible(index < len(spell_names))
            if index < len(spell_names):
                spell = spell_catalog.get(str(spell_ids[index])) if index < len(spell_ids) else None
                title = spell["name"] if spell else spell_names[index]
                name.setText(title)
                url = f"{DDRAGON}/cdn/{version}/img/spell/{spell['image']}" if spell else None
                self.artwork.set_icon(icon, title, url)
        self.runes.setVisible(bool(runes or shards))
        self.spells.setVisible(bool(spell_names))
        self.loadout_panel.setVisible(bool(runes or shards or spell_names))

    def closeEvent(self, event):
        self.timer.stop()
        self.assistant.close()
        self.updates_page.close()
        self.automation.close()
        self.live_feed.close()
        self.overlays.close()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.preview_executor.shutdown(wait=False, cancel_futures=True)
        self.companion.close()
        shutdown_shared_queue(wait=False)
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Window()
    if "--smoke" in sys.argv:
        if "--test-api" in sys.argv and not window.automation.start(legacy=False):
            raise RuntimeError("Не удалось запустить изолированную проверку API")
        from desktop.game_formulas import compare_defenses
        if compare_defenses(3000, 100, 30, (60, 40, 0))['winners'] != ['mr']:
            raise RuntimeError('Не прошла проверка защитного расчёта')
        for key in ('hp', 'armor', 'mr', 'ad', 'ap', 'attack_speed', 'haste', 'movement',
                    'tenacity', 'adaptive', 'crit', 'mana', 'regen', 'lifesteal', 'penetration', 'heal_power'):
            if window.formulas.icons.label('stat', key, 22).pixmap().isNull():
                raise RuntimeError('В EXE отсутствует игровая иконка: ' + key)
    if "--smoke" not in sys.argv and (error := last_update_error()):
        window.show_home_page("updates")
        window.updates_page.status.setText(f"Обновление не установлено. {error}")
    window.show()
    if "--smoke" in sys.argv:
        QTimer.singleShot(60000 if "--test-api" in sys.argv else 2000, window.close)
    else:
        QTimer.singleShot(0, confirm_startup)
    return app.exec()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--apply-update":
        raise SystemExit(apply_update(sys.argv[2]))
    if "--api" in sys.argv:
        sys.argv.remove("--api")
        raise SystemExit(automation_main(require_pid=True))
    raise SystemExit(main())
