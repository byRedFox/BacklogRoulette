"""Интерфейс Backlog Roulette (PySide6 + PySide6-Fluent-Widgets). Раньше — один файл MySteamRandomApp.py.

Части загружаются по порядку зависимостей; затем каждой части подставляются имена из других частей,
которые ей нужны только при вызове (части ссылаются друг на друга, поэтому обычный импорт не подходит)."""

import importlib

_ORDER = (
    "_base",
    "common",
    "player",
    "reel",
    "media",
    "dialogs",
    "game_widgets",
    "cards",
    "notes",
    "game_page",
    "browser",
    "backdrops",
    "home",
    "library",
    "steam_web",
    "music",
    "settings",
    "about",
    "shop",
    "port_widgets",
    "port_page",
    "play",
    "ports",
    "suggestions",
    "emulators",
    "xbox",
    "collections_page",
    "logs",
    "main_window",
)

# часть → {имя: часть, где оно определено}
_NEEDS = {
    "common": {
        "WHITE": "game_widgets", "resized_font": "game_widgets",
    },
    "media": {
        "WHITE": "game_widgets", "fluent_icon": "player",
    },
    "dialogs": {
        "notify": "common", "ImageLoader": "media",
    },
    "game_widgets": {
        "notify": "common", "VideoView": "media",
    },
    "cards": {
        "confirm": "common", "card_steam_id": "game_widgets", "html_escape": "game_widgets",
        "MiniPlayerSpot": "library", "PolaroidIcon": "port_widgets", "SteamBadgeArtwork": "steam_web",
    },
    "notes": {
        "confirm": "common", "notify": "common", "WARNING_TEXT": "dialogs", "WHITE": "game_widgets",
    },
    "game_page": {
        "open_cards": "cards", "notify": "common", "ProgressRelay": "dialogs", "AchievementRow": "game_widgets",
        "CenteredFlowLayout": "game_widgets", "InfoChip": "game_widgets", "OWNED_STORE_TEXT": "game_widgets",
        "OWNED_STORE_TIP": "game_widgets", "REVIEW_SITES": "game_widgets", "Spoiler": "game_widgets",
        "VideoOverlay": "game_widgets", "card_steam_id": "game_widgets", "centered": "game_widgets",
        "clear_layout": "game_widgets", "resized_font": "game_widgets", "step_art": "game_widgets",
        "HeroHeader": "media", "ImageLoader": "media", "MediaView": "media", "Thumb": "media",
        "disk_size_text": "music", "open_notes": "notes", "show_notes_count": "notes", "fluent_icon": "player",
        "PolaroidIcon": "port_widgets", "completed_text": "port_widgets", "hltb_url": "port_widgets",
        "trophy_icon": "port_widgets",
    },
    "browser": {
        "notify": "common", "HomePage": "home", "MiniPlayer": "player",
    },
    "home": {
        "FilmBackdrop": "backdrops", "BrowserPage": "browser", "GAME_KIND_NAMES": "collections_page",
        "game_kind": "collections_page", "game_word": "collections_page", "confirm": "common",
        "hide_busy": "common", "notify": "common", "show_busy": "common", "GamePage": "game_page",
        "MiniPlayer": "player", "ask_completed": "port_widgets", "completed_text": "port_widgets",
        "external_only": "port_widgets", "link_choice": "port_widgets", "plain_label": "port_widgets",
        "CoverReel": "reel",
    },
    "library": {
        "SelectionBackdrop": "backdrops", "add_collection_menu": "collections_page", "confirm": "common",
        "notify": "common", "AddGameDialog": "dialogs", "AddGamesDialog": "dialogs", "ClearDialog": "dialogs",
        "IMPORT_KEYS": "dialogs", "ImportDialog": "dialogs", "ImportProgressDialog": "dialogs",
        "ProgressRelay": "dialogs", "CenteredFlowLayout": "game_widgets", "OWNED_STORE_TEXT": "game_widgets",
        "OWNED_STORE_TIP": "game_widgets", "WHITE": "game_widgets", "MiniPlayer": "player",
        "PortTileDelegate": "port_widgets", "completed_text": "port_widgets", "trophy_icon": "port_widgets",
        "SteamWebToken": "steam_web", "GriddbCoverDialog": "suggestions",
    },
    "steam_web": {
        "web_profile": "browser",
    },
    "music": {
        "web_profile": "browser", "confirm": "common", "hide_busy": "common", "notify": "common",
        "show_busy": "common", "WARNING_TEXT": "dialogs", "CenteredFlowLayout": "game_widgets",
        "format_ms": "game_widgets", "NEXT_ICON": "player", "PREV_ICON": "player", "fluent_icon": "player",
        "make_repeat_button": "player", "make_shuffle_button": "player", "refresh_repeat_button": "player",
        "refresh_shuffle_button": "player", "STEAM_LOGIN_URL": "steam_web", "STEAM_SOUNDTRACKS_URL": "steam_web",
        "SteamOwnedApps": "steam_web",
    },
    "settings": {
        "SelectionBackdrop": "backdrops", "confirm": "common", "notify": "common", "ProgressRelay": "dialogs",
        "WARNING_TEXT": "dialogs", "CenteredFlowLayout": "game_widgets", "disk_size_text": "music",
        "HotkeyButton": "play", "MusicPlayer": "player", "fluent_icon": "player",
    },
    "shop": {
        "WARNING_TEXT": "dialogs", "resized_font": "game_widgets", "GridFit": "library",
        "MiniPlayerSpot": "library", "two_lines": "library", "ImageLoader": "media", "plain_label": "port_widgets",
    },
    "port_widgets": {
        "LinkDialog": "browser", "WARNING_TEXT": "dialogs", "WHITE": "game_widgets",
    },
    "port_page": {
        "notify": "common", "CenteredFlowLayout": "game_widgets", "InfoChip": "game_widgets",
        "REVIEW_SITES": "game_widgets", "Spoiler": "game_widgets", "VideoOverlay": "game_widgets",
        "centered": "game_widgets", "clear_layout": "game_widgets", "resized_font": "game_widgets",
        "step_art": "game_widgets", "HeroHeader": "media", "ImageLoader": "media", "MediaView": "media",
        "Thumb": "media", "open_notes": "notes", "show_notes_count": "notes", "fluent_icon": "player",
        "_translate_texts": "port_widgets", "completed_text": "port_widgets", "external_only": "port_widgets",
        "hltb_url": "port_widgets", "link_choice": "port_widgets", "pcgamingwiki_url": "port_widgets",
        "plain_label": "port_widgets", "text_key": "port_widgets", "trophy_icon": "port_widgets",
    },
    "play": {
        "notify": "common", "show_notes_count": "notes", "fluent_icon": "player",
    },
    "ports": {
        "SelectionBackdrop": "backdrops", "add_collection_menu": "collections_page", "confirm": "common",
        "hide_busy": "common", "notify": "common", "show_busy": "common", "AddGameDialog": "dialogs",
        "CenteredFlowLayout": "game_widgets", "CoverThumbs": "library", "CoverTileDelegate": "library",
        "MiniPlayerSpot": "library", "cover_frame": "library", "make_sort_box": "library", "sort_games": "library",
        "fluent_icon": "player", "PortPage": "port_page", "MsStoreDialog": "port_widgets",
        "PortEditDialog": "port_widgets", "PortScanDialog": "port_widgets", "PortTileDelegate": "port_widgets",
        "_port_fingerprints": "port_widgets", "ask_completed": "port_widgets", "completed_text": "port_widgets",
        "plain_label": "port_widgets", "trophy_icon": "port_widgets",
    },
    "suggestions": {
        "notify": "common", "plain_label": "port_widgets",
    },
    "emulators": {
        "hide_busy": "common", "notify": "common", "show_busy": "common", "WARNING_TEXT": "dialogs",
        "fluent_icon": "player", "plain_label": "port_widgets", "LiveSuggestions": "suggestions",
    },
    "xbox": {
        "notify": "common", "WARNING_TEXT": "dialogs", "MsStoreDialog": "port_widgets",
        "plain_label": "port_widgets", "LiveSuggestions": "suggestions",
    },
    "collections_page": {
        "SelectionBackdrop": "backdrops", "pil_pixmap": "backdrops", "confirm": "common", "notify": "common",
        "WARNING_TEXT": "dialogs", "CenteredFlowLayout": "game_widgets", "WHITE": "game_widgets",
        "CoverThumbs": "library", "MiniPlayerSpot": "library", "cover_frame": "library", "two_lines": "library",
        "plain_label": "port_widgets",
    },
    "logs": {
        "confirm": "common", "notify": "common",
    },
    "main_window": {
        "AboutPage": "about", "WebPage": "browser", "CardsPage": "cards", "COLLECTION_ICON": "collections_page",
        "CollectionsPage": "collections_page", "CoverPrefetcher": "common", "confirm": "common",
        "install_hang_watchdog": "common", "notify": "common", "SteamActionDialog": "dialogs",
        "SteamGridDialog": "dialogs", "SteamLaterDialog": "dialogs", "SteamSetupDialog": "dialogs",
        "EmuGamesPage": "emulators", "HomePage": "home", "MetaCollector": "home", "LibraryPage": "library",
        "LogsPage": "logs", "MusicPage": "music", "PlayTracker": "play", "MusicPlayer": "player",
        "ReelSounds": "player", "PolaroidIcon": "port_widgets", "external_only": "port_widgets",
        "DiscGamesPage": "ports", "NativePortsPage": "ports", "SettingsPage": "settings", "ShopPage": "shop",
        "XboxGamesPage": "xbox",
    },
}

_parts = {name: importlib.import_module(f".{name}", __name__) for name in _ORDER}
for _part, _needs in _NEEDS.items():
    for _name, _owner in _needs.items():
        setattr(_parts[_part], _name, getattr(_parts[_owner], _name))

from .main_window import main  # noqa: E402
from ._base import __version__  # noqa: E402
