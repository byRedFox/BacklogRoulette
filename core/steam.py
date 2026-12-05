"""Steam: свои игры, клиент Steam на ПК, коллекции, поиск в магазине.

Часть пакета core (раньше — один файл core.py)."""

import functools
import json
import os
import re
import sys
import requests

from ._base import (
    STEAM_OWNED_GAMES_URL, clean_name, fetch, log
)

# --- Steam ------------------------------------------------------------------
def fetch_owned_games(api_key, steam_id, free=True):
    """Игры аккаунта из Web API. free — и бесплатные, в которые играли (без них Steam отдаёт только купленное)."""
    params = {
        "key": api_key,
        "steamid": steam_id,
        "include_appinfo": 1,
        "include_played_free_games": 1 if free else 0,
        "format": "json",
    }
    data = fetch(STEAM_OWNED_GAMES_URL, params=params).json()
    return data.get("response", {}).get("games", [])


def _drop_free_non_games(games, api_key, steam_id):
    """Среди бесплатных, в которые играли, Steam присылает и моды (Killing Floor Mod: Defence Alliance 2 и т. п.)
    — это не игры из библиотеки. Бесплатные оставляем, только если магазин Steam знает их как игру.
    Магазин не ответил — оставляем всё как есть. Возвращает appid убранных."""
    try:
        paid = {g.get("appid") for g in fetch_owned_games(api_key, steam_id, free=False)}
        free = [appid for appid in games if appid not in paid]
        if not free:
            return []
        items = store_items(free)
    except (requests.RequestException, ValueError) as e:
        log.warning("Бесплатные игры не проверены (моды могут попасть в список): %s", e)
        return []
    dropped = [appid for appid in free
               if appid not in items or items[appid]["type"] not in (None, STORE_TYPE_GAME)]
    for appid in dropped:
        log.info("Не игра, убрана из своих: «%s» (%s) — %s", games[appid]["name"], appid,
                 "магазин её не знает" if appid not in items else f"тип в магазине {items[appid]['type']}")
        del games[appid]
    return dropped


# --- Коллекции Steam --------------------------------------------------------
# Клиент Steam хранит коллекции в userdata/<account id>/config/cloudstorage/cloud-storage-namespace-1.json:
# список пар [ключ, {"value": "<json-строка>", "is_deleted": ...}], где у коллекций ключ
# "user-collections.<id>", а в value лежат {"name": ..., "added": [appid, ...], "removed": [...]}.
STEAMID64_BASE = 76561197960265728  # SteamID64 = это число + account id
SPECIAL_COLLECTIONS = {"hidden": "Скрытые", "favorite": "Избранное"}


def find_steam_dir():
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                path, _ = winreg.QueryValueEx(key, "SteamPath")
            if os.path.isdir(path):
                return os.path.normpath(path)
        except OSError:
            pass
    for path in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        if os.path.isdir(path):
            return path
    return None


@functools.lru_cache(maxsize=1)  # папки библиотек за время работы программы не меняются
def steam_library_dirs():
    """Все папки библиотек Steam на ПК (игры можно ставить на разные диски)."""
    steam_dir = find_steam_dir()
    if not steam_dir:
        return []
    dirs = [steam_dir]
    try:
        with open(os.path.join(steam_dir, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="ignore") as f:
            text = f.read()
    except OSError:
        return dirs
    for match in re.finditer(r'"path"\s+"([^"]+)"', text):
        path = os.path.normpath(match.group(1).replace("\\\\", "\\"))
        # Без учёта регистра: Steam пишет и «d:\steam», и «D:\Steam» — это одна папка
        if os.path.normcase(path) not in {os.path.normcase(d) for d in dirs}:
            dirs.append(path)
    log.info("Папки библиотек Steam: %s", ", ".join(dirs))
    return dirs


def is_installed(appid):
    """Установлена ли игра: у установленных игр Steam хранит файл appmanifest_<appid>.acf."""
    return any(os.path.exists(os.path.join(d, "steamapps", f"appmanifest_{appid}.acf"))
               for d in steam_library_dirs())


def installed_owner(appid):
    """Кем установлена игра на этом ПК: SteamID64 аккаунта (LastOwner в appmanifest), "" — неизвестно кем,
    None — не установлена. Ключ и вход не нужны — это файлы Steam на диске."""
    for library in steam_library_dirs():
        path = os.path.join(library, "steamapps", f"appmanifest_{appid}.acf")
        if os.path.exists(path):
            return _acf_values(path).get("lastowner", "")
    return None


def _steam_registry_value(name, subkey=""):
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam" + subkey) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def steam_running():
    """Запущен ли клиент Steam: пока он работает, в реестре записан его pid."""
    return bool(_steam_registry_value("pid", r"\ActiveProcess"))


def running_app_id():
    """appid игры, которая сейчас запущена через Steam (0 — ни одной)."""
    return _steam_registry_value("RunningAppID") or 0


def steam_client_account():
    """SteamID64 аккаунта, который вошёл в клиент Steam на этом ПК, или None — узнать не вышло.

    Пока Steam запущен, реестр хранит номер вошедшего аккаунта (ActiveUser). Steam закрыт — берём
    последний вошедший аккаунт из config/loginusers.vdf (отметка MostRecent).
    """
    active = _steam_registry_value("ActiveUser", r"\ActiveProcess")
    if active:
        return str(STEAMID64_BASE + int(active))
    for steam_id, block in _login_users():
        if re.search(r'"MostRecent"\s+"1"', block, re.IGNORECASE):
            return steam_id
    return None


def _login_users():
    """Аккаунты, которые входили в клиент Steam на этом ПК (config/loginusers.vdf): [(SteamID64, блок), ...]."""
    steam_dir = find_steam_dir()
    if not steam_dir:
        return []
    try:
        with open(os.path.join(steam_dir, "config", "loginusers.vdf"), encoding="utf-8", errors="ignore") as f:
            text = f.read()
    except OSError:
        return []
    return [(m.group(1), m.group(2)) for m in re.finditer(r'"(\d{17})"\s*\{([^}]*)\}', text)]


def steam_account_names():
    """Имена в Steam аккаунтов, которые входили в клиент Steam на этом ПК: {SteamID64: имя}.

    Берём только видимое всем имя профиля (PersonaName) — логин аккаунта из файла не читаем.
    """
    names = {}
    for steam_id, block in _login_users():
        persona = re.search(r'"PersonaName"\s+"([^"]*)"', block, re.IGNORECASE)
        if persona and persona.group(1).strip():
            names[steam_id] = persona.group(1).strip()
    return names


def steam_persona_name(steam_id):
    """Имя профиля Steam по SteamID — без ключа. Сначала из клиента Steam на этом ПК, иначе с открытой
    страницы профиля в Steam (её XML-версия; имя видно всем, даже у закрытого профиля). None — не узнали."""
    if not re.fullmatch(r"\d{17}", steam_id or ""):
        return None
    name = steam_account_names().get(steam_id)
    if name:
        return name
    try:
        text = fetch(f"https://steamcommunity.com/profiles/{steam_id}/", params={"xml": 1}).text
    except Exception as e:  # noqa: BLE001 — без имени покажем только SteamID
        log.warning("Имя профиля Steam (SteamID %s) не узнать: %s", short_steam_id(steam_id), e)
        return None
    match = re.search(r"<steamID>\s*(?:<!\[CDATA\[(.*?)\]\]>|([^<]*))\s*</steamID>", text, re.DOTALL)
    name = ((match.group(1) or match.group(2) or "").strip()) if match else ""
    return name or None


def other_steam_account(steam_id):
    """SteamID64 аккаунта в клиенте Steam, если это не тот, что подключён к программе. None — тот же или не узнать.

    Клиент Steam ставит игры, качает саундтреки и хранит коллекции для того, кто в нём вошёл,
    а программа может быть подключена к другому аккаунту.
    """
    client = steam_client_account()
    return client if client and steam_id and client != str(steam_id) else None


def collections_hint(steam_id):
    """Почему коллекций не нашлось — подсказка для окна импорта."""
    if not find_steam_dir():
        return "Коллекции программа читает из клиента Steam, а он на этом ПК не найден."
    other = other_steam_account(steam_id)
    if other:
        return (f"Коллекции программа читает из клиента Steam на этом ПК, а в нём вошёл другой аккаунт "
                f"(SteamID {short_steam_id(other)}). Войдите в Steam аккаунтом, подключённым к программе, "
                f"и повторите импорт.")
    return ("Коллекции программа читает из клиента Steam на этом ПК, а этим аккаунтом в него ещё не входили. "
            "Войдите в Steam этим аккаунтом и повторите импорт.")


def open_url(url):
    """Открывает steam://… ссылку. Может занять время, поэтому вызывается в фоновом потоке."""
    if sys.platform == "win32":
        os.startfile(url)
    else:
        import webbrowser

        webbrowser.open(url)


def read_steam_collections(steam_id):
    """Коллекции из клиента Steam на этом ПК: [{"id", "name", "apps": set(appid)}, ...].

    Возвращает None, если Steam или файл коллекций не найден. Динамические коллекции
    (собранные по фильтрам) пропускаются: их состав Steam вычисляет на лету и в файл не пишет.
    """
    steam_dir = find_steam_dir()
    if not steam_dir or not str(steam_id).isdigit():
        return None
    account_id = int(steam_id) - STEAMID64_BASE
    path = os.path.join(steam_dir, "userdata", str(account_id), "config", "cloudstorage",
                        "cloud-storage-namespace-1.json")
    if not os.path.exists(path):
        return None

    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    collections = []
    for entry in data:
        if not isinstance(entry, list) or len(entry) < 2 or not isinstance(entry[1], dict):
            continue
        key, item = str(entry[0]), entry[1]
        if not key.startswith("user-collections.") or item.get("is_deleted") or not item.get("value"):
            continue
        try:
            value = json.loads(item["value"])
        except (TypeError, json.JSONDecodeError):
            continue
        added = value.get("added")
        if not isinstance(added, list):
            continue
        collection_id = key.split(".", 1)[1]
        name = SPECIAL_COLLECTIONS.get(collection_id) or value.get("name") or collection_id
        apps = set(added) - set(value.get("removed") or [])
        collections.append({"id": collection_id, "name": name, "apps": apps})

    collections.sort(key=lambda c: (c["id"] not in SPECIAL_COLLECTIONS, c["name"].casefold()))
    return collections


# --- Поиск игры в магазине Steam ----------------------------------------------
# Открытый поиск магазина: ключ и вход не нужны. Найденный номер игры (appid) — это всё, что нужно
# для описания, скриншотов, трейлеров, обложек и установки через Steam.
STEAM_STORE_SEARCH_URL = "https://store.steampowered.com/api/storesearch/"
STORE_SEARCH_LIMIT = 10


def search_store(term):
    """Игры магазина Steam по названию: [{"appid", "name", "image"}, ...]. Вместо названия можно вставить
    номер игры или ссылку на её страницу в магазине."""
    term = term.strip()
    if not term:
        return []
    match = re.search(r"store\.steampowered\.com/app/(\d+)", term) or re.fullmatch(r"(\d{1,8})", term)
    if match:
        appid = int(match.group(1))
        item = store_items([appid]).get(appid)
        found = [{"appid": appid, "name": clean_name(item["name"]), "image": item.get("header") or ""}] \
            if item and item.get("name") else []
    else:
        data = fetch(STEAM_STORE_SEARCH_URL, params={"term": term, "l": "russian", "cc": "US"}).json()
        found = [{"appid": int(item["id"]), "name": clean_name(item["name"]), "image": item.get("tiny_image") or ""}
                 for item in (data or {}).get("items") or []
                 if item.get("type") == "app" and item.get("id") and item.get("name")][:STORE_SEARCH_LIMIT]
    log.info("Поиск в магазине Steam «%s»: найдено %d", term, len(found))
    return found


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .soundtracks import (
    STORE_TYPE_GAME, _acf_values, store_items
)  # noqa: E402
from .steam_login import (
    short_steam_id
)  # noqa: E402
