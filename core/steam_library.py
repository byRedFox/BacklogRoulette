"""Импорт библиотеки: свои игры + семейная группа (protobuf), названия, выбор игр.

Часть пакета core (раньше — один файл core.py)."""

import base64
import json
import os
import re
import time
import requests

from ._base import (
    NAMES_CACHE_FILE, NAMES_CACHE_TTL, STEAM_APP_DETAILS_URL, STEAM_APP_LIST_URL, clean_name, fetch, log,
    mask_secrets, save_json
)

# --- Библиотека целиком: свои игры + семейная группа ---------------------------
# GetOwnedGames отдаёт только купленные вами игры. Игры семейной группы Steam отдаёт IFamilyGroupsService —
# ему нужен токен входа в магазин Steam (его выдаёт сам магазин во встроенном браузере, ключ тут не годится).
# Без входа семейные игры не проверить. Раньше программа считала семейными все игры из коллекций, которых нет
# среди покупок, — туда попадали и «Скрытые» (тысячи бесплатных лицензий и демо), и игры, доступ к которым
# давно пропал. Теперь без входа «семейными» считаются только игры из ваших собственных коллекций, и они
# помечаются как неподтверждённые: в импорт по умолчанию не идут.
SHORTCUT_APPID_MIN = 2 ** 31  # у сторонних игр, добавленных в Steam вручную, appid начинаются отсюда
APP_DETAILS_LIMIT = 40  # сколько игр, которых нет в списке магазина, проверяем по одной
MAX_STORE_APPID = 4_500_000  # примерный самый большой appid в магазине — для полосы прогресса
STEAM_FAMILY_GROUP_URL = "https://api.steampowered.com/IFamilyGroupsService/GetFamilyGroupForUser/v1/"
STEAM_FAMILY_APPS_URL = "https://api.steampowered.com/IFamilyGroupsService/GetSharedLibraryApps/v1/"
FAMILY_APP_TYPE_GAME = 1  # тип «игра» в ответе семейной библиотеки (программы, инструменты и видео — другие)
LOG_APPIDS = 40  # сколько номеров приложений перечислять в логе в одной строке
PLACEHOLDER_NAME = re.compile(r"\s*valvetestapp\s*\d*\s*$", re.IGNORECASE)  # служебное имя без названия


def fetch_family_games(token, steam_id):
    """Игры семейной группы, доступные вам (без ваших собственных): [{"appid", "name", "owners"}].

    None — вы не состоите в семейной группе. token — временный токен входа в магазин Steam: живёт только
    в памяти на время этого запроса, в лог и в файлы не попадает (в текстах ошибок он скрывается).
    """
    group = (fetch(STEAM_FAMILY_GROUP_URL, params={"access_token": token, "steamid": steam_id}).json()
             .get("response") or {})
    group_id = str(group.get("family_groupid") or "0")
    if group.get("is_not_member_of_any_group") or group_id == "0":
        return None
    data = (fetch(STEAM_FAMILY_APPS_URL, params={
        "access_token": token, "family_groupid": group_id, "steamid": steam_id, "include_own": "false",
        "include_excluded": "false", "include_free": "false", "include_non_games": "false",
        "language": "russian", "max_apps": 50000}).json().get("response") or {})
    return family_games_from_apps(data.get("apps") or [], steam_id)


def family_games_from_apps(apps, steam_id):
    """Игры общей библиотеки, доступные вам, из ответа Steam: [{"appid", "name", "owners"}]. apps — список
    {"appid", "owner_steamids", "name", "exclude_reason", "app_type"} (из Web API или из parse_family_apps)."""
    games, kinds, excluded = [], {}, 0
    for app in apps or []:
        appid = int(app.get("appid") or 0)
        owners = [str(o) for o in app.get("owner_steamids") or []]
        kind = app.get("app_type", FAMILY_APP_TYPE_GAME)
        kinds[kind] = kinds.get(kind, 0) + 1
        if not appid or str(steam_id) in owners:
            continue
        if app.get("exclude_reason"):  # владелец закрыл игру для семьи или её нельзя давать другим
            excluded += 1
            continue
        if kind != FAMILY_APP_TYPE_GAME:
            continue
        games.append({"appid": appid, "name": clean_name(app.get("name") or ""), "owners": owners})
    unnamed = [g["appid"] for g in games if not g["name"]]
    if unnamed:  # имя иногда не приходит — берём его из магазина
        try:
            items = store_items(unnamed)
            for game in games:
                if not game["name"]:
                    game["name"] = clean_name((items.get(game["appid"]) or {}).get("name") or "")
        except (requests.RequestException, ValueError) as e:
            log.warning("Названия %d семейных игр не узнать: %s", len(unnamed), e)
    games = [g for g in games if g["name"]]
    # «ValveTestApp<номер>» — служебное имя Steam у приложений без своего названия: старые сборки и
    # мультиплеерные части игр, тестовые и закрытые версии (Dark Messiah Multiplayer, кампании Medal of Honor и
    # т. п.). Семейная библиотека отдаёт их как игры, но в клиенте Steam их не видно — в список они не идут
    placeholders = sorted(g["appid"] for g in games if PLACEHOLDER_NAME.match(g["name"]))
    if placeholders:
        games = [g for g in games if not PLACEHOLDER_NAME.match(g["name"])]
        log.info("Семейная группа Steam: пропущено служебных приложений без названия (ValveTestApp…) %d: %s",
                 len(placeholders), ", ".join(map(str, placeholders[:LOG_APPIDS])))
    log.info("Семейная группа Steam: игр доступно %d, недоступно (закрыто владельцем) %d, все типы в ответе: %s",
             len(games), excluded, kinds)
    return games


# С декабря 2026 Steam не выдаёт сайту токен для api.steampowered.com. Страница «Семья» магазина спрашивает те же
# службы у самого магазина: store.steampowered.com/um/FamilyGroups/<метод>/?input_protobuf_encoded=<запрос>,
# вход — куки встроенного браузера. Запрос и ответ — в двоичном формате protobuf; номера полей — по описаниям
# служб Steam (steammessages_familygroups.steamclient.proto в открытом репозитории SteamTracking/Protobufs).
# Здесь только сборка запросов и разбор ответов; сами запросы шлёт страница во встроенном браузере (SteamWebToken).
FAMILY_MAX_APPS = 50000
PB_VARINT, PB_FIXED64, PB_BYTES, PB_FIXED32 = 0, 1, 2, 5


def _pb_varint(value):
    out = bytearray()
    value = int(value)
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _pb_key(number, kind):
    return _pb_varint(number << 3 | kind)


def _pb_read_varint(data, pos):
    result = shift = 0
    while True:
        if pos >= len(data) or shift > 63:
            raise ValueError("число оборвано")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def pb_fields(data):
    """Поля сообщения protobuf по порядку: [(номер, тип, значение)] — числа как int, строки и вложенные
    сообщения как bytes. Битые данные — ValueError."""
    fields, pos, data = [], 0, bytes(data)
    while pos < len(data):
        key, pos = _pb_read_varint(data, pos)
        number, kind = key >> 3, key & 7
        if kind == PB_VARINT:
            value, pos = _pb_read_varint(data, pos)
        elif kind == PB_FIXED64:
            value, pos = int.from_bytes(data[pos:pos + 8], "little"), pos + 8
        elif kind == PB_BYTES:
            size, pos = _pb_read_varint(data, pos)
            value, pos = data[pos:pos + size], pos + size
        elif kind == PB_FIXED32:
            value, pos = int.from_bytes(data[pos:pos + 4], "little"), pos + 4
        else:
            raise ValueError(f"неизвестный тип поля {kind}")
        if pos > len(data) or not number:
            raise ValueError("сообщение оборвано")
        fields.append((number, kind, value))
    return fields


def _b64(data):
    return base64.b64encode(data).decode("ascii")


def family_group_request(steam_id):
    """Запрос GetFamilyGroupForUser в base64: steamid (поле 1, uint64)."""
    return _b64(_pb_key(1, PB_VARINT) + _pb_varint(int(steam_id)))


def parse_family_group(data):
    """Номер семейной группы из ответа GetFamilyGroupForUser или None — вы не в семейной группе."""
    group, not_member = 0, False
    for number, kind, value in pb_fields(data):
        if number == 1 and kind in (PB_VARINT, PB_FIXED64):
            group = value
        elif number == 2 and kind == PB_VARINT:
            not_member = bool(value)
    return None if not_member or not group else group


def family_apps_request(group_id, steam_id):
    """Запрос GetSharedLibraryApps в base64 — как у прежнего запроса через Web API: без своих игр, без закрытых
    владельцем, без не-игр, названия на русском. Поля: 1 family_groupid (fixed64), 2 include_own, 3
    include_excluded, 5 language, 6 max_apps, 7 include_non_games, 8 steamid (fixed64)."""
    language = "russian".encode("ascii")
    return _b64(_pb_key(1, PB_FIXED64) + int(group_id).to_bytes(8, "little")
                + _pb_key(2, PB_VARINT) + b"\x00" + _pb_key(3, PB_VARINT) + b"\x00"
                + _pb_key(5, PB_BYTES) + _pb_varint(len(language)) + language
                + _pb_key(6, PB_VARINT) + _pb_varint(FAMILY_MAX_APPS)
                + _pb_key(7, PB_VARINT) + b"\x00"
                + _pb_key(8, PB_FIXED64) + int(steam_id).to_bytes(8, "little"))


def parse_family_apps(data):
    """Игры из ответа GetSharedLibraryApps — в том же виде, что приходил из Web API: [{"appid",
    "owner_steamids", "name", "exclude_reason", "app_type"}]. Поля игры: 1 appid, 2 owner_steamids (fixed64,
    повторяется), 6 name, 10 exclude_reason, 14 app_type (нет поля — игра)."""
    apps = []
    for number, kind, value in pb_fields(data):
        if number != 1 or kind != PB_BYTES:
            continue
        app = {"appid": 0, "owner_steamids": [], "name": "", "exclude_reason": 0, "app_type": FAMILY_APP_TYPE_GAME}
        for field, field_kind, item in pb_fields(value):
            if field == 1 and field_kind == PB_VARINT:
                app["appid"] = item
            elif field == 2 and field_kind == PB_FIXED64:
                app["owner_steamids"].append(str(item))
            elif field == 2 and field_kind == PB_BYTES:  # упакованный список
                app["owner_steamids"] += [str(int.from_bytes(item[i:i + 8], "little"))
                                          for i in range(0, len(item) - 7, 8)]
            elif field == 6 and field_kind == PB_BYTES:
                app["name"] = item.decode("utf-8", "replace")
            elif field == 10 and field_kind == PB_VARINT:
                app["exclude_reason"] = item
            elif field == 14 and field_kind == PB_VARINT:
                app["app_type"] = item
        if app["appid"]:
            apps.append(app)
    return apps


def _report(progress, text, percent):
    if progress:
        progress(text, percent)


def fetch_store_app_names(api_key, appids, progress=None):
    """Названия игр по appid из списка магазина Steam (только игры, без DLC и саундтреков)."""
    wanted = set(appids)
    names = {}
    last_appid = 0
    while wanted - names.keys():
        # Список идёт по возрастанию appid, так что по последнему appid можно оценить, сколько осталось
        share = min(last_appid / MAX_STORE_APPID, 1.0)
        _report(progress, f"Ищу названия семейных игр в магазине Steam… найдено {len(names)} из {len(wanted)}",
                20 + int(share * 65))
        params = {"key": api_key, "include_games": "true", "max_results": 50000, "last_appid": last_appid}
        response = fetch(STEAM_APP_LIST_URL, params=params).json().get("response", {})
        for app in response.get("apps", []):
            if app.get("appid") in wanted and app.get("name"):
                names[app["appid"]] = app["name"]
        if not response.get("have_more_results") or not response.get("last_appid"):
            break
        last_appid = response["last_appid"]
    return names


def fetch_app_detail_name(appid):
    """Название одной игры со страницы магазина — для снятых с продажи игр. None, если это не игра."""
    data = fetch(STEAM_APP_DETAILS_URL, params={"appids": appid, "filters": "basic"}).json()
    info = (data or {}).get(str(appid)) or {}
    details = info.get("data") or {}
    if info.get("success") and details.get("type") == "game":
        return details.get("name")
    return None


def _load_names_cache():
    """Кэш названий: {"updated": время, "names": {appid: название}, "not_games": [appid, ...]}.

    "not_games" — appid, которых нет в списке игр магазина (DLC, саундтреки, программы).
    Раз в неделю кэш сбрасывается, чтобы подхватить новые игры и переименования.
    """
    try:
        with open(NAMES_CACHE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if time.time() - data.get("updated", 0) < NAMES_CACHE_TTL:
            return {int(k): v for k, v in data.get("names", {}).items()}, set(data.get("not_games", []))
    except (FileNotFoundError, json.JSONDecodeError, ValueError, TypeError, AttributeError):
        pass
    return {}, set()


def _save_names_cache(names, not_games, keep_date):
    try:
        updated = time.time()
        if keep_date and os.path.exists(NAMES_CACHE_FILE):
            with open(NAMES_CACHE_FILE, encoding="utf-8") as f:
                updated = json.load(f).get("updated", updated)
        save_json(NAMES_CACHE_FILE, {"updated": updated, "names": {str(k): v for k, v in names.items()},
                                     "not_games": sorted(not_games)})
    except (OSError, json.JSONDecodeError, ValueError):
        log.exception("Не удалось сохранить кэш названий игр")


def resolve_app_names(api_key, appids, progress=None):
    """Названия для appid: из кэша, а для новых — из списка магазина Steam."""
    cached, not_games = _load_names_cache()
    unknown = set(appids) - cached.keys() - not_games
    if not unknown:
        log.info("Названия семейных игр взяты из кэша")
        return {a: cached[a] for a in appids if a in cached}

    log.info("Ищу названия %d игр в списке магазина Steam", len(unknown))
    found = fetch_store_app_names(api_key, unknown, progress)
    rest = sorted(unknown - found.keys())[:APP_DETAILS_LIMIT]
    for i, appid in enumerate(rest):
        _report(progress, f"Проверяю игры, снятые с продажи… {i + 1} из {len(rest)}", 85 + int(10 * i / len(rest)))
        try:
            name = fetch_app_detail_name(appid)
        except (requests.RequestException, ValueError):
            continue
        if name:
            found[appid] = name
    cached.update(found)
    not_games |= unknown - found.keys()
    _save_names_cache(cached, not_games, keep_date=bool(cached.keys() - found.keys()))
    return {a: cached[a] for a in appids if a in cached}


def load_steam_library(api_key, steam_id, progress=None, family_token=None):
    """Собирает всё для окна импорта: игры, коллекции и сведения о семейной группе.

    Игры: [{"appid", "name", "playtime" (минуты или None — неизвестно), "family": bool, "verified": bool}, ...]
    family_token — токен входа в магазин Steam (из встроенного браузера); без него семейная группа не проверяется.
    progress(текст, проценты) — необязательная функция для окна прогресса; вызывается из фонового потока.
    """
    _report(progress, "Получаю ваши игры из Steam…", 5)
    games = {}
    for game in fetch_owned_games(api_key, steam_id):
        if game.get("appid") and game.get("name"):
            games[game["appid"]] = {"appid": game["appid"], "name": clean_name(game["name"]),
                                    "playtime": game.get("playtime_forever", 0), "family": False, "verified": True}
    _drop_free_non_games(games, api_key, steam_id)
    own_count = len(games)

    # family: None — не проверяли (нет входа в магазин) или Steam не ответил; [] — не в семейной группе
    family, family_member, family_error = None, None, ""
    if isinstance(family_token, dict):
        # Семейная группа уже узнана во встроенном браузере (сайт магазина, SteamWebToken)
        _report(progress, f"Ваших игр: {own_count}. Проверяю семейную группу Steam…", 12)
        family_member = bool(family_token.get("member"))
        family = family_games_from_apps(family_token.get("apps"), steam_id) if family_member else []
    elif family_token:
        _report(progress, f"Ваших игр: {own_count}. Проверяю семейную группу Steam…", 12)
        try:
            family = fetch_family_games(family_token, steam_id)
            family_member = family is not None
            family = family or []
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            family_error = mask_secrets(e)
            log.warning("Семейную группу Steam проверить не удалось: %s", family_error)
            family = None
    for game in family or []:
        games.setdefault(game["appid"], {"appid": game["appid"], "name": game["name"], "playtime": None,
                                         "family": True, "verified": True})

    _report(progress, "Читаю коллекции Steam…", 20)
    try:
        collections = read_steam_collections(steam_id)
        collections_error = None
    except (OSError, ValueError) as e:
        collections, collections_error = None, str(e)

    unverified = set()
    if family is None:
        # Семейную группу не проверили — «семейными» считаем только игры из своих коллекций (не из служебных
        # «Скрытых» и «Избранного»): их Steam не подтвердил, и в импорт они по умолчанию не идут
        for collection in collections or []:
            if collection["id"] not in SPECIAL_COLLECTIONS:
                unverified |= {a for a in collection["apps"] if isinstance(a, int) and 0 < a < SHORTCUT_APPID_MIN}
        unverified -= games.keys()
    if unverified:
        _report(progress, f"Ищу названия игр из ваших коллекций: {len(unverified)}…", 25)
        names = resolve_app_names(api_key, unverified, progress)
        for appid, name in names.items():
            games[appid] = {"appid": appid, "name": clean_name(name), "playtime": None, "family": True,
                            "verified": False}
    _report(progress, "Готово!", 100)

    _log_library(games, own_count, family, family_member, collections, unverified)
    twins = {}
    for game in games.values():
        twins.setdefault(game["name"].casefold(), []).append(game["appid"])
    twins = {name: ids for name, ids in twins.items() if len(ids) > 1}
    if twins:
        log.info("Одно название у нескольких игр Steam (в список попадёт одна, своя): %s",
                 "; ".join(f"«{name}» — {', '.join(map(str, ids))}" for name, ids in list(twins.items())[:20]))
    if collections_error:
        log.warning("Не удалось прочитать коллекции Steam: %s", collections_error)
    hint = collections_hint(steam_id) if collections is None and not collections_error else None
    return {"games": list(games.values()), "collections": collections, "collections_error": collections_error,
            "collections_hint": hint, "family_checked": family is not None, "family_member": family_member,
            "family_error": family_error}


def _appid_list(appids):
    appids = sorted(appids)
    text = ", ".join(map(str, appids[:LOG_APPIDS]))
    return text + (f" … и ещё {len(appids) - LOG_APPIDS}" if len(appids) > LOG_APPIDS else "") if appids else "—"


def _log_library(games, own_count, family, family_member, collections, unverified):
    """Подробно в лог: что программа нашла и почему. Номера приложений не секретные — по ним в магазине Steam
    видно, что это за игра (store.steampowered.com/app/<номер>), и так сверяются цифры с клиентом Steam."""
    family_count = sum(g["family"] and g["verified"] for g in games.values())
    if family is None:
        family_text = "не проверена (нет входа в магазин Steam во встроенном браузере)"
    elif not family_member:
        family_text = "вы не состоите в семейной группе"
    else:
        family_text = f"{family_count} игр подтверждено Steam"
    log.info("Библиотека Steam: ваших игр %d, семейная группа — %s, неподтверждённых из коллекций %d, коллекций %s",
             own_count, family_text, sum(not g["verified"] for g in games.values()),
             "не найдено" if collections is None else len(collections))
    for collection in collections or []:
        apps = {a for a in collection["apps"] if isinstance(a, int)}
        own = {a for a in apps if a in games and not games[a]["family"]}
        shared = {a for a in apps if a in games and games[a]["family"] and games[a]["verified"]}
        guessed = {a for a in apps if a in games and not games[a]["verified"]}
        other = apps - own - shared - guessed
        log.info("Коллекция «%s»: номеров %d — ваших игр %d, семейных %d, неподтверждённых %d, "
                 "нет среди доступных игр %d (дополнения, программы, демо, бывшие семейные или чужие лицензии): %s",
                 collection["name"], len(apps), len(own), len(shared), len(guessed), len(other), _appid_list(other))
    if unverified:
        log.info("Неподтверждённые «семейные» (из ваших коллекций): %s", _appid_list(unverified))


def select_games(library, choice):
    """Отбирает игры для импорта по сохранённому выбору (см. ключи import_* в настройках).

    Возвращает (список игр, id коллекций из выбора, которых больше нет в Steam).
    """
    known = {game["appid"] for game in library["games"]}
    collections = {c["id"]: c for c in library["collections"] or []}

    include_ids = choice["import_include"]
    include = set()
    for collection_id in include_ids:
        if collection_id in collections:
            include |= collections[collection_id]["apps"] & known
    missing = [cid for cid in include_ids if cid not in collections]

    skip = set()
    if choice["import_skip_hidden"] and "hidden" in collections:
        skip = collections["hidden"]["apps"]
    # У одной игры бывает два номера в Steam (Civilization IV: 3900 и 34440 — старое и новое издание). Скрыли
    # одно — второе с тем же названием тоже не берём, иначе скрытая игра всё равно попадёт в список
    hidden_names = {clean_name(g["name"]).casefold() for g in library["games"] if g["appid"] in skip}

    selected = [
        game for game in library["games"]
        if (not include_ids or game["appid"] in include)
        and game["appid"] not in skip
        and clean_name(game["name"]).casefold() not in hidden_names
        and not (choice["import_unplayed"] and (game["playtime"] or 0) > 0)
        and (not game["family"] or (choice.get("import_unverified", False) if not game.get("verified", True)
                                    else choice.get("import_family", True)))
    ]
    # Две игры Steam с одним названием (своя и семейная, переиздание под тем же именем) в списке игр — одна
    # строка, поэтому и здесь оставляем одну, свою: иначе «подходит» на одну больше, чем добавится
    unique, names = [], set()
    for game in sorted(selected, key=lambda g: g["family"]):
        name = clean_name(game["name"]).casefold()
        if name not in names:
            names.add(name)
            unique.append(game)
    return unique, missing


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .soundtracks import (
    store_items
)  # noqa: E402
from .steam import (
    SPECIAL_COLLECTIONS, _drop_free_non_games, collections_hint, fetch_owned_games, read_steam_collections
)  # noqa: E402
