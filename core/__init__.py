"""Логика без интерфейса: список игр, обложки, Steam, настройки.

Раньше — один файл core.py. Части лежат рядом; здесь все их имена собраны обратно, поэтому
`import core` и `core.xxx` работают как прежде."""

from ._base import (
    API_KEY_FILE, AUDIO_EXTENSIONS, BASE_DIR, CACHE_DIR, COVERS_DIR, COVER_SIZE, DEFAULT_SETTINGS,
    DETAILS_CACHE_FILE, DETAILS_CACHE_TTL, GAMES_FILE, HANG_LOG_FILE, ICON_NAME, IMAGE_EXTENSIONS,
    LEGACY_EXCEL_FILE, LOGS_DIR, LOG_FILE, MUSIC_NAME, NAMES_CACHE_FILE, NAMES_CACHE_TTL, NOT_FOUND_FILE,
    OWN_KINDS, REQUEST_TIMEOUT, RESOURCE_DIR, SECRET_FIELDS, SETTINGS_FILE, STEAMGRIDDB_API_URL,
    STEAM_APP_DETAILS_URL, STEAM_APP_LIST_URL, STEAM_COVER_URL, STEAM_GLOBAL_ACHIEVEMENTS_URL, STEAM_HERO_URL,
    STEAM_LOGO_URL, STEAM_OWNED_GAMES_URL, STEAM_PLAYER_ACHIEVEMENTS_URL, STEAM_REVIEWS_URL, STEAM_SCHEMA_URL,
    ServiceBusy, _DPAPI_ENTROPY, _MaskSecretsFilter, _SECRET_RE, _dpapi, _http, _http_session, _load_settings,
    _read_settings_file, _settings_lock, _unprotected, _write_settings, can_protect_secrets, clean_name, clear_log,
    fetch, find_resource, folder_tracks, griddb_key, is_steam_music, list_audio_files, load_settings, log,
    mask_secrets, natural_key, protect_secret, read_log, read_text, same_path, save_json, save_settings,
    setup_logging, title_name, track_titles, unprotect_secret, write_text
)
from .autostart import (
    AUTOSTART_APPROVED_KEY, AUTOSTART_ARG, AUTOSTART_KEY, AUTOSTART_NAME, autostart_command, autostart_enabled,
    set_autostart
)
from .library import (
    GameLibrary, read_legacy_excel
)
from .covers import (
    COVER_CHECKS_FILE, COVER_CHECKS_VERSION, GENERATED_BOTTOM_RATIO, GENERATED_EDGE_MAX, GENERATED_EMPTY_TOP,
    GENERATED_MIDDLE_MIN, GENERATED_RATIO, GENERATED_TOP_BOTTOM_MAX, GENERATED_TOP_MIDDLE, GENERATED_TOP_MIN,
    GRIDDB_RETRY_PAUSE, NOT_FOUND_VERSION, _content_generated, _cover_checks_lock, _load_cover_checks,
    _save_cover_checks, clear_covers, cover_detail, cover_from_griddb, cover_snapshot, delete_cover,
    download_cover, download_from_steamgriddb, find_cover, forget_cover_checks, load_not_found, looks_generated,
    mark_custom_cover, restore_cover, save_cover_bytes, save_not_found, upgrade_generated_covers
)
from .steam import (
    SPECIAL_COLLECTIONS, STEAMID64_BASE, STEAM_STORE_SEARCH_URL, STORE_SEARCH_LIMIT, _drop_free_non_games,
    _login_users, _steam_registry_value, collections_hint, fetch_owned_games, find_steam_dir, installed_owner,
    is_installed, open_url, other_steam_account, read_steam_collections, running_app_id, search_store,
    steam_account_names, steam_client_account, steam_library_dirs, steam_persona_name, steam_running
)
from .steam_login import (
    LOGIN_TIMEOUT, OPENID_NS, OPENID_SELECT, STEAMGRIDDB_KEY_PAGE, STEAMGRIDDB_KEY_RE, STEAM_API_KEY_PAGE,
    STEAM_KEY_RE, STEAM_OPENID_ID_RE, STEAM_OPENID_URL, STEAM_PLAYER_SUMMARIES_URL, STEAM_PRIVACY_PAGE, SteamLogin,
    SteamLoginError, _LOGIN_PAGE, check_griddb_key, check_steam_key, short_steam_id, verify_steam_login
)
from .steam_library import (
    APP_DETAILS_LIMIT, FAMILY_APP_TYPE_GAME, FAMILY_MAX_APPS, LOG_APPIDS, MAX_STORE_APPID, PB_BYTES, PB_FIXED32,
    PB_FIXED64, PB_VARINT, SHORTCUT_APPID_MIN, STEAM_FAMILY_APPS_URL, STEAM_FAMILY_GROUP_URL, _appid_list, _b64,
    _load_names_cache, _log_library, _pb_key, _pb_read_varint, _pb_varint, _report, _save_names_cache,
    family_apps_request, family_games_from_apps, family_group_request, fetch_app_detail_name, fetch_family_games,
    fetch_store_app_names, load_steam_library, parse_family_apps, parse_family_group, pb_fields, resolve_app_names,
    select_games
)
from .msstore import (
    MSSTORE_CACHE_DIR, MSSTORE_CACHE_TTL, MS_CATALOG, MS_ID_RE, MS_IMAGE_HOSTS, MS_LANGUAGES, MS_LINK_RE,
    MS_MARKET, _ms_https, _msstore_cache_path, _msstore_details_live, _msstore_lock, _msstore_memory,
    msstore_details, msstore_id_from_text, msstore_match, msstore_search
)
from .details import (
    DETAILS_VERSION, MAX_MOVIES, MAX_SCREENSHOTS, REVIEWS_CACHE_FILE, REVIEWS_CACHE_TTL, REVIEWS_FILTER_HELPFUL,
    REVIEWS_PURCHASE_ALL, REVIEWS_VERSION, REVIEW_EXCERPTS, REVIEW_MAX_CHARS, SHOTS_CACHE_LIMIT, SHOT_MAX_WIDTH,
    STEAMSPY_URL, STEAM_PROFILE_ACHIEVEMENTS_URL, STEAM_REVIEWS_API_URL, TRANSLATE_URL, UNTRANSLATED_TTL,
    _details_lock, _details_ttl, _load_details_cache, _movie_sources, _player_achievements, _profile_achievements,
    _prune_shots, _reviews_json, _reviews_lock, _shot_cache_path, _shots_lock, _shrink_shot, _steamspy_summary,
    _strip_html, _with_parent_media, fetch_game_details, fetch_image, fetch_reviews, get_achievements,
    get_game_details, get_reviews, needs_translation, score_description, translate_details
)
from .translate import (
    GOOGLE_REST, LOCAL_MODEL_DIR, LOCAL_MODEL_MAX_BYTES, LOCAL_MODEL_MAX_FILES, LOCAL_MODEL_SHA256,
    LOCAL_MODEL_URL, LOCAL_SENTENCE_RE, TRANSLATE_BACKUP_URL, TRANSLATE_CHUNK, TRANSLATE_MODES,
    TRANSLATE_RETRY_PAUSE, _google_backup, _google_first, _google_rest_until, _google_translate, _gtx, _is_russian,
    _load_local_engine, _local_engine, _local_lock, _model_members, _to_russian, _unload_local_engine,
    download_local_model, local_engine_available, local_model_info, local_translate, remove_local_model,
    translate_long, translate_mode, translate_to_russian, translation_enabled
)
from .artwork import (
    ANIMATED_MAX, ART_KINDS, GRIDDB_KIND_NAMES, GRIDDB_SECTIONS, GRIDDB_VARIANTS_FILE, GRIDDB_VARIANTS_MAX,
    GRIDDB_VARIANTS_TTL, HERO_WIDTH, LOGO_SIZE, MISS_VERSION, ROULETTE_BACKDROP_BLUR, ROULETTE_BACKDROP_FILE,
    ROULETTE_BACKDROP_WIDTH, _animated_list_path, _animated_path, _art_path, _blurred_cover_hero, _current_art,
    _download_art, _get_artwork_any, _griddb_game_id, _griddb_game_id_any, _griddb_variant_urls,
    _griddb_variants_lock, _known_missing, _load_animated_list, _load_griddb_variants, _plain_title, _same_picture,
    _save_animated_list, _save_art_variant, _trimmed_logo, _variant_key, art_identity, clear_artwork_misses,
    discard_animated_variants, download_animated_hero, find_animated_hero, get_artwork, keep_animated_hero,
    make_backdrop, next_griddb_art, roulette_backdrop, save_roulette_backdrop
)
from .backdrops import (
    COLLECTION_COVER_BLUR, COLLECTION_COVER_SIZE, FILM_BLUR, FILM_BORDER, FILM_COLOR, FILM_FRAME, FILM_FRAMES,
    FILM_GAP, FILM_HOLES, FILM_HOLE_COLOR, SELECTION_BLUR, SELECTION_MAX, SELECTION_SIZE, _collage, _fit_cover,
    collection_cover, film_strips, selection_backdrop
)
from .game_collections import (
    COLLECTIONS_FILE, COLLECTION_KINDS, COLLECTION_NAME_MAX, CollectionLibrary, ROULETTE_FILE, RouletteList,
    collection_ref
)
from .phone import (
    PHONE_EXPORT_FORMAT, PHONE_EXPORT_VERSION, PHONE_KINDS, _export_port, _phone_ref, _plain_int, _read_json_file,
    phone_export, save_phone_export
)
from .soundtracks import (
    COVER_RATIO, COVER_WORDS, SOUNDTRACKS_FILE, SOUNDTRACKS_RETRY, SOUNDTRACK_IMAGES_DIR, STATE_FULLY_INSTALLED,
    STEAM_ASSETS_URL, STEAM_STORE_ITEMS_URL, STORE_ASSET_NAMES, STORE_ITEMS_BATCH, STORE_TYPE_GAME,
    STORE_TYPE_MUSIC, _acf_values, _album_image, _assets_cache, _assets_lock, _describe_music, _embedded_art,
    _embedded_image, _id3_picture, _load_soundtrack_cache, _owned_items, _pad_edges, _save_soundtrack_cache,
    _soundtracks_lock, _steam_asset, _steam_cover, _store_image, _syncsafe, _to_recycle_bin, blurred_cover,
    cached_owned_soundtracks, find_soundtracks, folder_size, forget_owned_soundtracks, owned_apps, owned_games,
    owned_soundtracks, remove_soundtrack, soundtrack_details, soundtrack_paths, soundtracks_synced, steam_assets,
    store_items
)
from .steam_meta import (
    REVIEW_LEVELS, STEAM_META_BUSY_PAUSE, STEAM_META_FILE, STEAM_META_MAX_ERRORS, STEAM_META_PAUSE,
    STEAM_META_RETRY, STEAM_META_SAVE_EVERY, STEAM_META_STORE_TTL, STEAM_META_VERSION, _meta_lock, _review_percent,
    _save_steam_meta, _store_meta, collect_steam_meta, filters_active, load_steam_meta, meta_matches, meta_ready,
    meta_year, release_year
)
from .plati import (
    PLATI_ITEM_URL, PLATI_MAX_PAGES, PLATI_MIN_QUERY, PLATI_PAGE_SIZE, PLATI_SEARCH_URL, PLATI_TEXT_MAX,
    SHOP_BONUS_RE, SHOP_CURRENCIES, SHOP_DLC_RE, SHOP_JUNK_RE, SHOP_KINDS, SHOP_PLATFORMS, SHOP_REGIONS,
    _SHOP_WORD_RE, _fix_mojibake, _plati_item, _shop_labels, _shop_number, _shop_text, search_plati, shop_words
)
from .ports import (
    DISCS_FILE, EMULATORS_FILE, ERROR_ELEVATION_REQUIRED, GITHUB_API_URL, GITHUB_HEADERS, GITHUB_NOT_OWNERS,
    GITHUB_REPO_RE, GitHubLimit, GitHubMissing, PORTS_FILE, PORT_CHECK_EVERY, PORT_EXES_LIMIT, PORT_EXE_SCAN_MAX,
    PORT_HISTORY_FETCH, PORT_HISTORY_MAX, PORT_JUNK_EXE_RE, PORT_LAUNCHER_EXE_RE, PORT_MINOR_EXE_RE,
    PORT_NAME_JUNK_RE, PORT_NOTES_MAX, PORT_PROJECT_RE, PORT_README_MAX, PORT_README_RE, PORT_SCAN_DEPTH,
    PORT_SCAN_FILES, PORT_SEARCH_RESULTS, PORT_SKIP_DIRS, PORT_TEXT_FILES, PORT_TEXT_RE, PORT_WORD_SKIP,
    PortLibrary, XBOX_FILE, _GITHUB_BYTES_RE, _GITHUB_WIDE_RE, _PROC_API, _file_fingerprint, _github, _port_exes,
    _port_repo_hint, _port_text_files, _port_words, _proc_api, _read_small_text, _release_item, _release_page,
    _repo_matches, _repos_in_binary, _repos_in_text, check_port_exe, check_ports_updates, fetch_port_about,
    fetch_port_releases, folder_programs, folder_running, is_disc, is_emu, is_port, is_xbox, launch_port,
    markdown_to_text, merge_port_history, needs_russian, parse_github_repo, playtime_text, port_exe_path,
    port_fingerprint, port_has_update, port_name_from_folder, running_processes, running_programs,
    scan_port_folder, scan_ports_root, search_port_repos, track_game_processes, translate_port_text
)
from .update import (
    UPDATE_ASSET, UPDATE_CHECK_EVERY, UPDATE_DOWNLOAD_PREFIX, UPDATE_DOWNLOAD_TIMEOUT, UPDATE_MAX_SIZE,
    UPDATE_MIN_SIZE, UPDATE_NOTES_MAX, UPDATE_REPO, UPDATE_SUM_ASSET, _SHA256_RE, _expected_sum,
    _release_asset_url, apply_update, can_self_update, download_update, finish_update, latest_release,
    newer_version, restart_program, version_tuple
)
from .emulators import (
    DISC_DB_FILES, DISC_DB_MAX, DISC_IMAGES, DISC_READ_MAX, DISC_TAG_RE, EMULATORS, EMU_ARGS_UPGRADES, EMU_ARG_MAX,
    EMU_BAD_ROM_EXTENSIONS, EMU_DISCS_MAX, EMU_GENERIC_ARGS, EMU_ROM_EXTENSIONS, EMU_SCAN_DEPTH, EMU_SCAN_FILES,
    EMU_SYSTEMS, RETROARCH_CORES, _CUE_FILE_RE, _PSP_RE, _PS_BOOT_RE, _PS_FILE_RE, _clean_emu_game, _disc_header,
    _disc_image, _disc_parts, _disc_set_key, _header_title, _title_without_tags, default_emulator_args,
    detect_emulator, disc_number, emu_system_color, emu_system_title, emulator_args, emulator_game_name,
    emulator_site, emulator_systems, emulator_title, find_disc_set, game_discs, griddb_suggestions, guess_system,
    identify_rom, join_emulator_args, rom_name, rom_problem, scan_roms, sort_discs, split_emulator_args,
    store_suggestions
)
from .notes import (
    MONTHS_GENITIVE, NOTES_DIR, NOTES_VERSION, NOTE_KINDS, _NOTE_DATE_RE, _NOTE_ID_RE, _clean_note,
    _drop_missing_screenshots, _note_path, _read_note, _screenshot_exists, empty_note, load_note, new_session,
    note_count, note_keys, note_markdown, russian_date, save_note
)
from .screenshots import (
    FRAME_ALIKE, FRAME_GRID, GAMEPAD_LINE_MAX, GamepadShareWatcher, HOTKEY_NAMES, MOD_ALT, MOD_CONTROL,
    MOD_NOREPEAT, MOD_SHIFT, SCREENSHOTS_DIR, SCREENSHOT_SAVING_MAX, SOLO_HOTKEYS, ScreenshotError, VK_ESCAPE,
    VK_F12, VK_F4, VK_PAUSE, VK_SCROLL, VK_SNAPSHOT, VK_TAB, _WIN_API, _grab, _is_black, _win_api,
    attach_screenshot, capture_window, delete_screenshot, foreground_fullscreen, foreground_window, frame_sample,
    frames_alike, gamepad_share_command, hotkey_problem, new_screenshot_path, register_hotkey, save_screenshot,
    screenshot_file, screenshot_folder, screenshot_hotkey, sdl_library, unregister_hotkey
)
from .cards import (
    ARTWORK_CACHE_VERSION, BADGES_FILE, BADGES_TTL, BADGES_VERSION, BADGE_APPS_FILE, BADGE_APPS_LIMIT,
    BADGE_APPS_RECHECK, BADGE_IMAGES_DIR, BADGE_IMAGES_FILE, BADGE_NONE_TTL, BADGE_PAGE_TIMEOUT, CARDS_FILE,
    CARDS_MAX_PAGES, CARDS_TTL, CARD_ARTWORK_DIR, CARD_ARTWORK_FILE, CARD_ARTWORK_MAX, CARD_ARTWORK_NONE_TTL,
    CARD_IMAGES_DIR, CARD_IMAGE_MAX, CARD_SETS_FILE, CARD_SETS_TTL, CardsUnavailable, MARKET_PAUSE,
    NON_GAME_BADGE_APPIDS, STEAM_BADGES_API_URL, STEAM_BADGE_URL, STEAM_ECONOMY_IMAGE, STEAM_INVENTORY_URL,
    STEAM_MARKET_SEARCH_URL, _BADGE_IMAGE_HOSTS, _FOIL_SUFFIX, _ICON_RE, _artwork_entry, _artwork_link,
    _badge_app_names, _badge_file, _card_from_description, _card_title, _is_artwork_url, _js_unescape,
    _listed_steam_games, _market_card_set, _market_pause_until, _read_cache, _set_artwork, _store_game_name,
    badge_image, badge_info, cached_badge, cached_badge_infos, cached_card_count, card_artwork, card_image_url,
    card_set, download_card_image, game_badge, has_set_artwork, load_badges, load_owned_cards, owned_game_names,
    parse_set_artwork, remember_set_artwork
)
from .wiki import (
    WIKI_API_URL, WIKI_GAME_RE, WIKI_HEADERS, WIKI_QUERY, WIKI_ROMAN, WIKI_TEXT_MAX, _wiki_numbers,
    _wiki_title_fits, _wiki_words, fetch_wiki_summary
)
from .trailers import (
    TRAILERS_DIR, TRAILER_CACHE_FILES, TRAILER_MAX_HEIGHT, TRAILER_PREVIEW_FILES, TRAILER_PREVIEW_MIN_HEIGHT,
    TRAILER_THREADS, TrailerCancelled, _box, _box_bytes, _boxes, _find, _fragment_samples, _full_box,
    _hls_attributes, _hls_segments, _hls_variant, _parse_init, _patched, _playlist_lines, _previews,
    _previews_lock, _previews_running, _prune_trailers, _rebuild, _remux, _runs, _sample_table, _timescale,
    _trailer_path, _trak, cached_trailer, trailer_file
)
from .sounds import (
    SAMPLE_RATE, _shot_fail_samples, _shutter_samples, _tick_samples, _win_samples, _write_wav, generate_sounds
)
