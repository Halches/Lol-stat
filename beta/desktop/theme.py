"""Shared Qt styles; dimensions retain the production layouts."""
from string import Template

from palette import ACCENT, ACTIVE, BG, FG, HOVER, LINE, LINE_STRONG, MUTED, PANEL, RAISED


STYLE = Template("""
QWidget {
    color: $FG;
    font-family: "Segoe UI";
    font-size: 14px;
}
QWidget#main, QWidget#body, QScrollArea { background: $BG; }
QDialog, QMessageBox { background: $RAISED; }
QMenu { background: $RAISED; color: $FG; border: 1px solid $LINE_STRONG; }
QMenu::item:selected { background: $ACTIVE; }
QWidget#journalTopbar { background: $BG; border-bottom: 1px solid $LINE; }
QLabel[role="journalBrand"] { color: $FG; font-size: 22px; font-weight: 700; }
QLabel[role="journalSubtitle"] { color: $MUTED; font-size: 12px; }
QPushButton[role="journalNav"] {
    color: $MUTED; background: transparent; border: 1px solid transparent;
    padding: 8px 16px; border-radius: 20px;
}
QPushButton[role="journalNav"]:hover { background: $HOVER; color: $FG; }
QPushButton[role="journalNav"][current="true"] {
    background: $ACTIVE; border-color: $LINE_STRONG; color: $FG;
}
QPushButton[role="journalNav"]:focus { border-color: $ACCENT; }
QFrame[role="journalRail"] { background: $BG; border-right: 1px solid $LINE; }
QLabel[role="journalProfileName"] { color: $FG; font-size: 24px; font-weight: 700; }
QLabel[role="journalRankName"] { color: $FG; font-size: 20px; font-weight: 700; }
QFrame[role="journalBanner"], QWidget[role="journalBanner"] { background: transparent; }
QLabel[role="journalHeroTitle"] { color: $FG; font-size: 32px; font-weight: 700; }
QLabel[role="journalHeroCaption"] { color: $MUTED; font-size: 16px; }
QPushButton[role="journalPrimary"] {
    background: $ACTIVE; border: 1px solid $LINE_STRONG; border-radius: 10px;
    padding: 10px 18px; color: $FG;
}
QPushButton[role="journalPrimary"]:hover { background: $HOVER; }
QPushButton[role="journalPrimary"]:focus { border: 2px solid $ACCENT; }
QLabel[role="journalStatLabel"] { color: $MUTED; font-size: 12px; }
QLabel[role="journalStatValue"] { color: $FG; font-size: 15px; }
QScrollBar:vertical { background: $BG; width: 8px; margin: 2px 0; }
QScrollBar::handle:vertical { background: $LINE_STRONG; border-radius: 4px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QLabel { background: transparent; }
QLabel[role="brand"] {
    background: $RAISED; border: 1px solid $LINE_STRONG; border-radius: 10px;
    color: $ACCENT; font-size: 22px; font-weight: 700;
}
QLabel[role="title"] { font-size: 25px; font-weight: 700; }
QLabel[role="headline"] { font-size: 34px; font-weight: 700; }
QLabel[role="section"] { font-size: 19px; font-weight: 700; }
QLabel[role="muted"], QLabel[role="itemName"] { color: $MUTED; }
QLabel[role="itemName"] { font-size: 12px; }
QLabel[role="caption"] { color: $MUTED; font-size: 13px; }
QLabel[role="captionStrong"] { color: $FG; font-size: 12px; font-weight: 600; }
QLabel[role="chip"] {
    background: $RAISED; border: 1px solid $LINE_STRONG; border-radius: 7px;
    color: $ACCENT; font-size: 12px; font-weight: 600; padding: 5px 9px;
}
QLabel[role="footer"] { color: #8c949f; font-size: 11px; }
QLabel[role="notice"] { color: $ACCENT; }
QFrame[role="panel"] { background: $PANEL; border: 1px solid $LINE; border-radius: 14px; }
QFrame[role="homeSearch"], QFrame[role="homePanel"] {
    background: $PANEL; border: 1px solid $LINE; border-radius: 14px;
}
QFrame[role="homePlaceholder"] {
    background: $BG; border: 1px solid $LINE; border-radius: 14px;
}
QLabel[role="homeConnection"] {
    background: $PANEL; border: 1px solid $LINE; border-radius: 12px;
    color: $MUTED; font-size: 13px; padding: 5px 11px;
}
QLabel[role="homeSection"] { font-size: 18px; font-weight: 650; }
QFrame[role="homeSearch"] QLabel[role="homeSection"] { font-size: 22px; }
QLabel[role="homeField"] { color: $MUTED; font-size: 12px; font-weight: 600; }
QLabel[role="homeSecondary"] { color: $MUTED; font-size: 13px; }
QLabel[role="previewChampion"] { font-size: 28px; font-weight: 700; }
QFrame#dashboardSidebar {
    border-right: 1px solid $LINE;
    background: qlineargradient(x1:0, y1:0, x2:0.7, y2:1,
                                stop:0 $RAISED, stop:0.4 $BG, stop:1 $BG);
}
QLabel[role="dashboardBrand"] { color: $FG; font-size: 16px; font-weight: 700; }
QLabel[role="dashboardBrand"][compact="true"] { font-size: 14px; }
QLabel[role="dashboardTitle"] { color: $FG; font-size: 32px; font-weight: 700; }
QLabel[role="dashboardSection"] { color: $FG; font-size: 21px; font-weight: 650; }
QFrame[role="dashboardPanel"], QFrame[role="dashboardProfile"] {
    background: $PANEL; border: 1px solid $LINE; border-radius: 14px;
}
QFrame[role="dashboardProfile"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 $RAISED, stop:0.65 $RAISED, stop:1 $PANEL);
    border-color: $LINE_STRONG;
}
QLabel[role="dashboardEyebrow"] { color: $MUTED; font-size: 14px; font-weight: 650; }
QLabel[role="dashboardMuted"] { color: $MUTED; font-size: 13px; }
QLabel[role="dashboardProfileName"] { color: $FG; font-size: 27px; font-weight: 700; }
QLabel[role="dashboardRankName"] { color: $FG; font-size: 20px; font-weight: 650; }
QLabel[role="dashboardLP"] {
    background: $RAISED; border: 1px solid $LINE_STRONG; border-radius: 7px;
    color: $ACCENT; font-size: 13px; font-weight: 600; padding: 4px 7px;
}
QLabel[role="dashboardPercent"] { color: $FG; font-size: 23px; font-weight: 700; }
QWidget[role="dashboardDivider"] { background: $LINE; }
QLabel[role="dashboardAvatar"] {
    color: $ACCENT; font-weight: 650; background: $RAISED; border: 1px solid $LINE_STRONG; border-radius: 9px;
}
QLabel[role="dashboardMatchName"] { color: $FG; font-size: 21px; font-weight: 700; }
QLabel[role="dashboardMatchStat"] { color: $FG; font-size: 20px; font-weight: 700; }
QLabel[role="dashboardOutcome"] { font-size: 13px; font-weight: 650; }
QLabel[role="dashboardMatchMeta"] { color: $MUTED; font-size: 13px; }
QFrame[role="draftSide"] { background: $PANEL; border: 1px solid $LINE; border-radius: 13px; }
QFrame[role="draftSide"] QFrame[role="panel"] { background: $RAISED; }
QLabel[role="draftChampion"] { color: $FG; font-size: 17px; font-weight: 700; }
QLabel[role="draftTeam"] { color: $FG; font-size: 14px; font-weight: 700; }
QLabel[role="draftPlayerName"] { color: $FG; font-size: 12px; font-weight: 600; }
QLabel[role="draftCardDetail"] { color: $MUTED; font-size: 11px; }
QLabel[role="draftPlayerComment"] { color: $FG; font-size: 11px; font-weight: 600; }
QLabel[role="draftPlayerComment"][tone="good"] { color: #a7dec2; }
QLabel[role="draftPlayerComment"][tone="bad"] { color: #f2abb7; }
QLabel[role="draftPlayerComment"][tone="neutral"] { color: $MUTED; }
QDialog#draftCommentPopup { background: $PANEL; border: 1px solid $LINE_STRONG; }
QDialog#draftCommentPopup QScrollArea, QWidget#draftCommentRows { background: $PANEL; }
QLabel[role="draftCommentHeading"] { color: $FG; font-size: 12px; font-weight: 600; }
QLabel[role="draftCommentHeading"][tone="good"] { color: #a7dec2; }
QLabel[role="draftCommentHeading"][tone="bad"] { color: #f2abb7; }
QLabel[role="draftCommentHeading"][tone="neutral"] { color: $MUTED; }
QLabel[role="draftCommentDetail"] { color: $MUTED; font-size: 11px; }
QLabel[role="draftTag"] { background: $RAISED; border: 1px solid $LINE_STRONG; border-radius: 5px;
                         color: $ACCENT; padding: 2px 5px; font-size: 10px; font-weight: 600; }
QLabel[role="draftTag"][tone="good"] { background: #142820; border-color: #375a49; color: #a7dec2; }
QLabel[role="draftTag"][tone="bad"] { background: #301c26; border-color: #754356; color: #f2abb7; }
QLabel[role="draftTag"][tone="neutral"] { background: $ACTIVE; border-color: $LINE_STRONG; color: $MUTED; }
QLabel[role="draftSuggestionIcon"] { background: transparent; border: 0; color: $MUTED; font-size: 11px; }
QLabel[role="draftOptionTitle"] { color: $FG; font-size: 12px; font-weight: 600; }
QLabel[role="draftOptionName"] { color: $MUTED; font-size: 10px; }
QLabel[role="draftBadge"] { color: $FG; background: $ACTIVE; border: 1px solid $LINE_STRONG;
                           border-radius: 5px; font-size: 11px; font-weight: 700; padding: 3px 6px; }
QFrame[role="item"] { background: $PANEL; border: 1px solid $LINE; border-radius: 9px; }
QFrame[role="item"]:hover { border-color: $LINE_STRONG; }
QFrame[role="loadout"] { background: $PANEL; border: 1px solid $LINE; border-radius: 9px; }
QLabel[role="icon"] {
    background: $RAISED; border: 1px solid $LINE_STRONG; border-radius: 6px;
    color: $ACCENT; font-size: 12px; font-weight: 600;
}
QLabel[role="rune"] {
    background: $RAISED; border: 1px solid $LINE_STRONG; border-radius: 11px;
    color: $ACCENT; font-size: 10px; font-weight: 600;
}
QToolTip { color: $FG; background: $RAISED; border: 1px solid $LINE_STRONG; padding: 4px; }
QPushButton, QLineEdit, QComboBox {
    background: $RAISED; border: 1px solid $LINE; border-radius: 8px;
    padding: 8px 12px; min-height: 20px;
}
QPushButton { font-weight: 600; }
QPushButton:hover { background: $HOVER; border-color: $LINE_STRONG; }
QPushButton:pressed { background: $ACTIVE; }
QPushButton:disabled { color: #858d97; background: $RAISED; border-color: $LINE; }
QPushButton:focus, QCheckBox:focus, QLineEdit:focus, QComboBox:focus { border-color: $ACCENT; }
QPushButton[role="primary"] { color: $FG; background: #252c33; border-color: #4c5b67; }
QPushButton[role="primary"]:hover { background: #343e48; }
QPushButton[role="primary"]:pressed { background: $ACTIVE; }
QPushButton[role="primary"]:disabled { color: #8c949f; background: $RAISED; border-color: $LINE; }
QPushButton[role="tab"] { color: $MUTED; font-size: 13px; min-height: 17px; padding: 6px 11px; }
QPushButton[role="tab"]:checked {
    color: $FG; background: $ACTIVE; border-color: $LINE_STRONG;
}
QPushButton[role="dashboardNav"] {
    text-align: left; color: $MUTED; font-size: 14px; font-weight: 600;
    background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 10px 8px;
}
QPushButton[role="dashboardNav"]:hover { background: $RAISED; border-color: $LINE; }
QPushButton[role="dashboardNav"][current="true"] {
    color: $FG; background: $ACTIVE; border: 1px solid $LINE_STRONG; border-left: 3px solid $ACCENT;
}
QPushButton[role="dashboardNav"]:focus, QPushButton[role="dashboardReview"]:focus,
QComboBox[role="dashboardQueue"]:focus { border-color: $ACCENT; }
QPushButton[role="dashboardReview"], QComboBox[role="dashboardQueue"] {
    min-height: 17px; padding: 5px 9px; font-size: 13px;
}
QComboBox[role="dashboardQueue"] { min-width: 80px; }
QPushButton[role="buildChoice"], QComboBox[role="buildChoice"] {
    color: $MUTED; font-size: 13px; font-weight: 600; min-height: 17px; min-width: 0;
    padding: 6px 11px; text-align: left; background: $RAISED; border-color: $LINE;
}
QComboBox[role="buildChoice"] { combobox-popup: 0; padding-right: 27px; }
QComboBox[role="buildChoice"]::drop-down { width: 22px; border: 0; }
QPushButton[role="buildChoice"]:hover, QComboBox[role="buildChoice"]:hover { border-color: $LINE_STRONG; }
QPushButton[role="buildChoice"]:focus, QComboBox[role="buildChoice"]:focus { border-color: $ACCENT; }
QPushButton[role="buildChoice"]:checked, QComboBox[role="buildChoice"][chosen="true"] {
    color: $FG; background: $ACTIVE; border-color: $LINE_STRONG;
}
QPushButton[role="draftMoreComments"] {
    color: $ACCENT; background: $ACTIVE; border: 1px solid $LINE_STRONG;
    border-radius: 5px; padding: 0 5px; font-size: 10px; min-height: 0;
}
QPushButton[role="draftMoreComments"]:hover { background: $HOVER; }
QPushButton[role="draftMoreComments"]:focus { border-color: $ACCENT; }
QPushButton[role="draftDetailsButton"] {
    color: $FG; background: $PANEL; border: 1px solid $LINE_STRONG;
    border-radius: 6px; padding: 0; min-height: 0;
}
QPushButton[role="draftDetailsButton"]:focus { border: 2px solid $ACCENT; }
QLineEdit { background: $BG; color: $FG; selection-background-color: $ACTIVE; }
QComboBox { background: $BG; color: $FG; min-width: 115px; }
QComboBox[role="draftRoleIcon"] {
    combobox-popup: 0; padding: 0; min-height: 0; min-width: 0;
    background: $PANEL; border: 1px solid $LINE_STRONG; border-radius: 7px;
}
QComboBox[role="draftRoleIcon"][manual="true"] { background: $ACTIVE; border-color: $ACCENT; }
QComboBox[role="draftRoleIcon"]:hover, QComboBox[role="draftRoleIcon"]:focus { border-color: $ACCENT; }
QComboBox[role="draftRoleIcon"]::drop-down { width: 0; border: 0; }
QComboBox[role="draftRoleIcon"]::down-arrow { image: none; }
QPushButton[role="tab"]:focus, QPushButton[role="buildChoice"]:focus,
QComboBox[role="buildChoice"]:focus, QComboBox[role="draftRoleIcon"]:focus {
    border: 2px solid $ACCENT;
}
QPushButton[role="primary"]:focus { border: 2px solid $ACCENT; }
QFrame[role="homePanel"] QPushButton:focus, QFrame[role="homePanel"] QLineEdit:focus,
QFrame[role="homeSearch"] QLineEdit:focus, QFrame[role="homeSearch"] QComboBox:focus {
    border: 2px solid $ACCENT;
}
QFrame[role="homePanel"] QCheckBox:focus::indicator { border-color: $ACCENT; }
QComboBox QAbstractItemView, QLineEdit QAbstractItemView {
    background: $RAISED; border: 1px solid $LINE_STRONG; color: $FG;
    selection-background-color: $ACTIVE;
}
QCheckBox { color: $MUTED; spacing: 7px; }
QCheckBox::indicator {
    width: 14px; height: 14px; background: $PANEL;
    border: 1px solid $LINE_STRONG; border-radius: 4px;
}
QCheckBox::indicator:checked { background: #7393a5; border: 1px solid $ACCENT; }
QSpinBox, QDoubleSpinBox {
    background: $BG; color: $FG; border: 1px solid $LINE_STRONG;
    border-radius: 6px; padding: 5px 8px; min-height: 20px;
    selection-background-color: $ACTIVE;
}
QSpinBox:focus, QDoubleSpinBox:focus { border: 2px solid $ACCENT; }
QFrame[role="overlay"] { background: $PANEL; border: 1px solid $LINE_STRONG; border-radius: 12px; }
QWidget#overlayRows { background: $PANEL; }
QLabel[role="overlayRune"] {
    background: $RAISED; border: 1px solid $LINE_STRONG; border-radius: 8px;
    color: $FG; font-size: 8px; font-weight: 600;
}
""").substitute(
    ACCENT=ACCENT, ACTIVE=ACTIVE, BG=BG, FG=FG, HOVER=HOVER, LINE=LINE,
    LINE_STRONG=LINE_STRONG, MUTED=MUTED, PANEL=PANEL, RAISED=RAISED,
)
