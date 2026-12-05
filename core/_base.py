"""Общее: пути, константы, журнал, файлы, настройки и ключи, сеть.

Часть пакета core (раньше — один файл core.py)."""

import base64
import html
import http.cookiejar
import http.server
import json
import logging
import os
import re
import sys
import threading
from logging.handlers import RotatingFileHandler
import requests

# --- Пути -----------------------------------------------------------------
# Данные лежат рядом со скриптом (или рядом с .exe после сборки PyInstaller)
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # core/ лежит в папке программы

# Ресурсы, вшитые в .exe, распаковываются во временную папку _MEIPASS
RESOURCE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)

GAMES_FILE = os.path.join(BASE_DIR, "games.json")
LEGACY_EXCEL_FILE = os.path.join(BASE_DIR, "SteamGames.xlsx")
COVERS_DIR = os.path.join(BASE_DIR, "covers")
API_KEY_FILE = os.path.join(BASE_DIR, "api_key.txt")  # ключ SteamGridDB
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")  # ключ Steam, SteamID, звук, тема
NOT_FOUND_FILE = os.path.join(BASE_DIR, "covers_not_found.json")  # игры, для которых обложку не нашли
LOGS_DIR = os.path.join(BASE_DIR, "logs")
LOG_FILE = os.path.join(LOGS_DIR, "app.log")
HANG_LOG_FILE = os.path.join(LOGS_DIR, "hang.log")  # стеки потоков, если окно перестало отвечать
NAMES_CACHE_FILE = os.path.join(BASE_DIR, "steam_app_names.json")  # названия семейных игр
NAMES_CACHE_TTL = 7 * 24 * 3600  # неделя
DETAILS_CACHE_FILE = os.path.join(BASE_DIR, "steam_details.json")  # карточки игр из магазина Steam
DETAILS_CACHE_TTL = 14 * 24 * 3600  # две недели
CACHE_DIR = os.path.join(BASE_DIR, "cache")  # фоны и логотипы для страниц игр
AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".wma", ".opus")
ICON_NAME = "icon.ico"  # рисуется скриптом make_icon.py
MUSIC_NAME = "apptheme.mp3"

COVER_SIZE = (300, 450)
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg")

STEAMGRIDDB_API_URL = "https://www.steamgriddb.com/api/v2"
STEAM_OWNED_GAMES_URL = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
STEAM_APP_LIST_URL = "https://api.steampowered.com/IStoreService/GetAppList/v1/"
STEAM_APP_DETAILS_URL = "https://store.steampowered.com/api/appdetails"
STEAM_COVER_URL = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_600x900.jpg"
STEAM_HERO_URL = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_hero.jpg"
STEAM_LOGO_URL = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/logo.png"
STEAM_REVIEWS_URL = "https://store.steampowered.com/appreviews/{appid}"
STEAM_SCHEMA_URL = "https://api.steampowered.com/ISteamUserStats/GetSchemaForGame/v2/"
STEAM_PLAYER_ACHIEVEMENTS_URL = "https://api.steampowered.com/ISteamUserStats/GetPlayerAchievements/v1/"
STEAM_GLOBAL_ACHIEVEMENTS_URL = "https://api.steampowered.com/ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/"
REQUEST_TIMEOUT = 10  # секунд

DEFAULT_SETTINGS = {
    "steam_api_key": "",
    "griddb_api_key": "",  # ключ SteamGridDB (обложки, фоны, логотипы); до 2.3 лежал открытым в api_key.txt
    "steam_id": "",
    "music_enabled": True,
    "music_volume": 40,  # 0–100
    "music_path": "",  # что играет: свой трек, папка или саундтрек Steam; пусто — встроенный apptheme.mp3
    "music_custom": "",  # своя папка или трек — остаётся в списке, даже когда играет саундтрек
    "music_shuffle_mode": "off",  # вперемешку: off, all — вся музыка (кроме встроенной), soundtracks — саундтреки
    "music_repeat": "all",  # all — папка по кругу, one — повторять один трек
    "sounds_enabled": True,  # щелчки барабана и звук остановки
    "theme": "auto",  # auto | light | dark
    # Подключение к Steam при первом запуске: "" — ещё не было, done — подключено, skipped — «Пропустить»,
    # no_key — вошли, но Steam не выдал ключ, и выбрали «Без ключа» (SteamID — только если разрешили запомнить)
    "steam_setup": "",
    # Последний выбор в окне импорта — по нему работает быстрая синхронизация
    "import_done": False,
    "import_include": [],  # id коллекций Steam
    "import_skip_hidden": True,
    "import_unplayed": False,
    "import_replace": False,
    "import_family": True,  # брать игры семейной группы, подтверждённые Steam
    "import_unverified": False,  # и «семейные» из своих коллекций, которые Steam не подтвердил (без входа в магазин)
    "library_view": "list",  # вкладка «Игры»: list — списком, grid — плиткой с обложками
    # Перевод описаний и отзывов: auto — Google, а когда он не отвечает — модулем на этом ПК;
    # local — только модулем на ПК (текст не уходит в интернет); off — не переводить
    "translate_mode": "auto",
    # Что крутит рулетка: источники через «+» — steam, ports, discs, emus, xbox («steam+ports», «discs»…),
    # all — все, где есть игры
    "roulette_pool": "steam",
    "ports_root": "", "discs_root": "",  # папки, в которых у каждой игры своя папка: туда смотрит «Найти новые»
    "emus_root": "",  # папка с образами игр для эмулятора — откуда в прошлый раз добавляли
    # Порядок игр на вкладках: name — по алфавиту, name_desc — с конца алфавита, new — сначала добавленные
    # последними, old — сначала давние; у портов и дисковых ещё played — больше наиграно, recent — недавно запускали
    "library_sort": "name", "ports_sort": "name", "discs_sort": "name", "emus_sort": "name", "xbox_sort": "name",
    # вид на вкладках портов, дисковых игр, эмуляторов и XBOX: list | grid
    "ports_view": "grid", "discs_view": "grid", "emus_view": "grid", "xbox_view": "grid",
    # Фон рулетки: film — ленты из обложек едут, still — те же ленты стоят, custom — своя картинка
    "roulette_backdrop": "film",
    "selection_backdrop": True,  # выделили игры — за списком их обложки под матовым стеклом
    "collections_style": "glass",  # вид плиток коллекций: glass | case
    # Фильтры рулетки для игр Steam: жанры (любой из), годы выхода «с» и «по», отзывы — от скольких % положительных
    "roulette_filters": {"genres": [], "year_from": None, "year_to": None, "reviews": 0},
    # Обновление программы: проверять ли GitHub самой (раз в сутки), когда проверяли, что нашли и какую
    # версию попросили пропустить
    "update_auto": True,
    "update_checked": 0,
    "update_release": None,
    "update_skip": "",
    # «Найти игры на Plati.Market»: валюта цен, порядок лотов, платформа, «Только игры» (без читов, валюты,
    # пополнений и лотов без платформы) и вид — списком или сеткой
    "shop_currency": "RUB",
    "shop_sort": "relevance",
    "shop_platform": "all",
    "shop_games_only": True,
    "shop_view": "list",
    # Снимки экрана в портах и дисковых играх: по клавише (или сочетанию) — окно игры в папку screenshots
    # и в запись сессии в «Своих заметках». vk — код клавиши Windows, mods — Alt 1, Ctrl 2, Shift 4
    "screenshots_enabled": True,
    "screenshot_hotkey": {"vk": 0x7B, "mods": 2, "text": "Ctrl+F12"},
    "screenshot_sound": True,  # свой щелчок затвора — поверх игры программа ничего не показывает
    # Снимки кнопкой Share геймпада Xbox: пока идёт игра, программа только читает кнопку через SDL — снимок тот же,
    # что по клавише. Настройки Windows и самого геймпада программа не трогает
    "screenshot_gamepad": True,
    # Коллекционные карточки (тест): показывать ли весь набор игры, вместе с недостающими (неофициальный способ)
    "cards_show_missing": True,
    "badges_sort": 0,  # витрина значков: 0 — новые первыми, 1 — старые, 2 — А→Я, 3 — Я→А
    # Иллюстрации карточек — со страницы значка во встроенном браузере, где вы вошли в Steam: "yes" — разрешили
    "cards_artwork_login": "",
    # Окно: крестик сворачивает в трей (по умолчанию — да, выключить можно в настройках); при запуске вместе
    # с Windows — сразу в трей. Сам автозапуск хранится не здесь, а в автозагрузке Windows (autostart_enabled),
    # и по умолчанию его нет
    "close_to_tray": True,
    "autostart_hidden": True,
    "tray_hint_shown": False,  # подсказка «программа работает в трее» — один раз
    # Порт или дисковая игра запустилась — окно уходит в трей, закрылась — возвращается и показывает, сколько наиграно
    "hide_while_playing": True,
}


def find_resource(name):
    """Файл рядом с программой важнее вшитого в .exe — так его легко заменить."""
    for folder in (BASE_DIR, RESOURCE_DIR):
        path = os.path.join(folder, name)
        if os.path.exists(path):
            return path
    return None


def list_audio_files(folder):
    """Все аудиофайлы в папке и её подпапках."""
    files = []
    for root, _, names in os.walk(folder):
        files += [os.path.join(root, n) for n in names if n.lower().endswith(AUDIO_EXTENSIONS)]
    return files


def natural_key(text):
    """Сортировка «как в проводнике»: трек 2 идёт раньше трека 10."""
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", text)]


def folder_tracks(folder):
    """Треки папки по порядку. Альбомы часто лежат сразу в MP3 и FLAC — одинаковые треки берём один раз."""
    best = {}
    for path in list_audio_files(folder):
        stem, ext = os.path.splitext(os.path.basename(path))
        rank = AUDIO_EXTENSIONS.index(ext.lower())  # mp3 первым: его открывают оба проигрывателя Qt
        if stem.casefold() not in best or rank < best[stem.casefold()][0]:
            best[stem.casefold()] = (rank, path)
    return sorted((path for _, path in best.values()), key=lambda p: natural_key(os.path.relpath(p, folder)))


def track_titles(paths):
    """Названия треков для плеера: без общего начала («The Medium Original Soundtrack - ») и номера трека."""
    stems = [os.path.splitext(os.path.basename(p))[0] for p in paths]
    prefix = os.path.commonprefix(stems) if len(stems) > 1 else ""
    cut = prefix.rfind(" - ")
    prefix = prefix[:cut + 3] if cut >= 0 else ""
    titles = []
    for stem in stems:
        title = re.sub(r"^\d{1,3}(?:\s*[-._)]\s*|\s+)(?=\S)", "", stem[len(prefix):])
        titles.append(title.strip() or stem)
    return titles


def same_path(a, b):
    return bool(a) and bool(b) and os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def is_steam_music(path):
    """Лежит ли папка в steamapps\\music — там Steam хранит скачанные саундтреки."""
    sep = os.sep
    return f"{sep}steamapps{sep}music{sep}" in os.path.normcase(os.path.normpath(path)) + sep


# --- Логи -------------------------------------------------------------------
log = logging.getLogger("MySteamRandom")

# Ключи API и временный токен входа попадают в адреса запросов (…?key=…, …?access_token=…) и тексты ошибок —
# в логах их прячем
_SECRET_RE = re.compile(r"(key=|access_token=|webapi_token\"?:\s*\"?|Bearer\s+)[^&\s'\"]+", re.IGNORECASE)


def mask_secrets(text):
    return _SECRET_RE.sub(r"\1***", str(text))


class _MaskSecretsFilter(logging.Filter):
    def filter(self, record):
        record.msg = mask_secrets(record.getMessage())
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = mask_secrets(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


def setup_logging():
    """Пишет логи в logs/app.log рядом с программой (до 3 файлов по 1 МБ)."""
    log.setLevel(logging.INFO)
    if log.handlers:
        return
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        handler = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    except OSError:
        return  # нет прав на запись — работаем без логов
    handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s  %(message)s", "%Y-%m-%d %H:%M:%S"))
    handler.addFilter(_MaskSecretsFilter())
    log.addHandler(handler)


def read_log(max_lines=3000):
    try:
        with open(LOG_FILE, encoding="utf-8", errors="replace") as f:
            text = "".join(f.readlines()[-max_lines:])
    except OSError:
        text = ""
    try:
        with open(HANG_LOG_FILE, encoding="utf-8", errors="replace") as f:
            hangs = f.read().strip()
    except OSError:
        hangs = ""
    if hangs:  # где застревала программа — в конце, чтобы попадало в «Копировать всё»
        text += f"\n===== Зависания (logs\\{os.path.basename(HANG_LOG_FILE)}) =====\n{hangs}\n"
    return text


def clear_log():
    """Начать журнал заново: текущий уходит в app.log.1 (прошлый app.log.1 — в app.log.2), ничего не стирается."""
    handlers = [h for h in log.handlers if isinstance(h, RotatingFileHandler)]
    if handlers:
        for handler in handlers:
            handler.doRollover()
    elif os.path.exists(LOG_FILE):
        os.replace(LOG_FILE, LOG_FILE + ".1")
    if os.path.exists(HANG_LOG_FILE):
        # Файл держит открытым сторож зависаний, поэтому не переименовываем, а дописываем в архив и обнуляем
        with open(HANG_LOG_FILE, encoding="utf-8", errors="replace") as f:
            hangs = f.read()
        if hangs.strip():
            with open(HANG_LOG_FILE + ".1", "a", encoding="utf-8") as f:
                f.write(hangs)
        with open(HANG_LOG_FILE, "w", encoding="utf-8"):
            pass


# --- Работа с файлами -------------------------------------------------------
def read_text(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return ""


def write_text(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def save_json(path, data):
    # Пишем во временный файл и подменяем, чтобы не испортить данные при сбое
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


# --- Шифрование ключей ------------------------------------------------------
# Ключи Steam Web API и SteamGridDB хранятся в settings.json не открытым текстом, а зашифрованными средствами
# Windows (DPAPI): расшифровать их может только эта учётная запись Windows на этом ПК. Скопированный на другой
# компьютер settings.json ключей не выдаст. Остальной код ничего об этом не знает: load_settings отдаёт ключи уже
# расшифрованными, а save_settings сам шифрует их перед записью.
SECRET_FIELDS = {"steam_api_key": "steam_api_key_protected", "griddb_api_key": "griddb_api_key_protected"}
_DPAPI_ENTROPY = b"Backlog Roulette: Steam Web API key"
_unprotected = {}  # расшифрованные ключи: load_settings вызывается часто, DPAPI каждый раз не дёргаем
_settings_lock = threading.RLock()


def _dpapi(data, protect):
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(raw):
        buffer = ctypes.create_string_buffer(raw, len(raw))
        return DataBlob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer

    data_in, keep_in = blob(data)
    entropy, keep_entropy = blob(_DPAPI_ENTROPY)
    data_out = DataBlob()
    crypt32 = ctypes.windll.crypt32
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ui_forbidden = 0x1  # никаких окон Windows: ошибка — значит ошибка
    if not function(ctypes.byref(data_in), None, ctypes.byref(entropy), None, None, ui_forbidden,
                    ctypes.byref(data_out)):
        raise OSError(ctypes.WinError())
    try:
        return ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(data_out.pbData, ctypes.c_void_p))


def can_protect_secrets():
    return sys.platform == "win32"


def protect_secret(text):
    return base64.b64encode(_dpapi(text.encode("utf-8"), protect=True)).decode("ascii")


def unprotect_secret(stored):
    """Расшифрованный ключ или "" — если он зашифрован на другом ПК или другой учётной записью Windows."""
    if stored in _unprotected:
        return _unprotected[stored]
    try:
        text = _dpapi(base64.b64decode(stored), protect=False).decode("utf-8")
    except (OSError, ValueError) as e:
        log.warning("Ключ из settings.json не расшифровался (%s): похоже, файл перенесли с другого ПК. "
                    "Введите ключи заново: «Настройки» → «Войти через Steam» и поле SteamGridDB", e)
        text = ""
    _unprotected[stored] = text
    return text


def _read_settings_file():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _write_settings(settings):
    data = dict(settings)
    for field, protected in SECRET_FIELDS.items():
        key = data.pop(field, "")
        data.pop(protected, None)
        if key and can_protect_secrets():
            data[protected] = protect_secret(key)
            data[field] = ""
        else:
            data[field] = key
    save_json(SETTINGS_FILE, data)


def load_settings():
    with _settings_lock:  # обложки качаются в нескольких потоках — переносить ключ должен кто-то один
        return _load_settings()


def _load_settings():
    settings = dict(DEFAULT_SETTINGS)
    settings.update(_read_settings_file())
    rewrite = False
    for field, protected in SECRET_FIELDS.items():
        stored = settings.pop(protected, "")
        if stored:
            settings[field] = unprotect_secret(stored)
        elif settings[field] and can_protect_secrets():
            rewrite = True  # до 2.3 ключ Steam лежал открытым текстом — перешифровываем на месте
    # До 2.3 ключ SteamGridDB лежал открытым текстом в api_key.txt — переносим его в settings.json зашифрованным
    legacy = read_text(API_KEY_FILE) if not settings["griddb_api_key"] and can_protect_secrets() else ""
    if legacy:
        settings["griddb_api_key"] = legacy
        rewrite = True
    if rewrite:
        try:
            _write_settings(settings)
            if legacy:
                os.remove(API_KEY_FILE)
            log.info("Ключи теперь хранятся в settings.json зашифрованными%s",
                     " (api_key.txt с открытым ключом SteamGridDB удалён)" if legacy else "")
        except OSError as e:
            log.warning("Не удалось зашифровать ключи: %s", e)
    return settings


def griddb_key():
    """Ключ SteamGridDB (пусто — не задан). Можно вызывать из фоновых потоков."""
    return load_settings()["griddb_api_key"]


def save_settings(**changes):
    with _settings_lock:
        settings = _load_settings()
        settings.update(changes)
        _write_settings(settings)


# Очистка названия: Steam иногда присылает его с HTML-кодами («Assassin&apos;s Creed») — раскрываем их,
# затем убираем символы, недопустимые в имени файла (и значки ™ ®)
def clean_name(text):
    text = re.sub(r'[<>:"/\\|?*™®©]', "", html.unescape(str(text)))
    return re.sub(r"\s+", " ", text).strip()


def title_name(text):
    """Название порта или дисковой игры, как его вписали: «James Bond: Blood Stone» — с двоеточием и прочими
    знаками, по нему точнее ищутся SteamGridDB, Википедия и Steam. Убираются только служебные символы и ™ ® ©.
    Обложки и картинки всё равно хранятся под clean_name — для имени файла знаки убираются там."""
    text = re.sub(r"[\x00-\x1f\x7f™®©]", "", html.unescape(str(text)))
    return re.sub(r"\s+", " ", text).strip()


_http = threading.local()


def _http_session():
    """Одно соединение на поток: requests.get каждый раз заново разбирает файл сертификатов (~75 мс) и в это время
    держит Python — интерфейс подвисает, пока в фоне качаются обложки. Сессия разбирает его один раз и держит
    соединение с сервером открытым. Куки от серверов сессия не запоминает: каждый запрос — как раньше, без них."""
    session = getattr(_http, "session", None)
    if session is None:
        session = requests.Session()
        session.cookies.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
        _http.session = session
    return session


def fetch(url, **kwargs):
    response = _http_session().get(url, timeout=REQUEST_TIMEOUT, **kwargs)
    response.raise_for_status()
    return response


class ServiceBusy(Exception):
    """Сайт (SteamGridDB, Google) сейчас не отвечает или отвечает пустотой. Текст — для пользователя."""


OWN_KINDS = ("port", "disc", "emu", "xbox")  # свои списки игр — не из Steam
