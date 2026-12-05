"""Саундтреки Steam, картинки магазина Steam, удаление скачанного.

Часть пакета core (раньше — один файл core.py)."""

import hashlib
import io
import json
import math
import os
import re
import struct
import sys
import threading
import time
import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from ._base import (
    BASE_DIR, CACHE_DIR, IMAGE_EXTENSIONS, clean_name, fetch, folder_tracks, log, natural_key, save_json
)

# --- Саундтреки Steam -------------------------------------------------------
# Купленный саундтрек Steam качает в <библиотека>\steamapps\music\<папка альбома>, а рядом с играми кладёт
# appmanifest_<appid>.acf: в нём appid альбома, его название и имя папки (installdir). К какой игре относится
# альбом, узнаём у магазина: открытый IStoreBrowseService/GetItems пачкой отвечает, какие приложения —
# саундтреки (тип 11) и чей это саундтрек (parent_appid). Ключ API для него не нужен.
# Какие саундтреки куплены, Web API не отдаёт — это знает только магазин после входа на сайт
# (store.steampowered.com/dynamicstore/userdata), его читает встроенный браузер программы.
SOUNDTRACKS_FILE = os.path.join(BASE_DIR, "steam_soundtracks.json")
SOUNDTRACKS_RETRY = 24 * 3600  # магазин не ответил — спросим снова через сутки
SOUNDTRACK_IMAGES_DIR = os.path.join(CACHE_DIR, "soundtrack")
COVER_WORDS = ("cover", "folder", "front", "album", "art")  # так обычно называют обложку в папке альбома
COVER_RATIO = (0.6, 1.4)  # обложка альбома — квадратная или чуть вытянутая; шапки и логотипы не подходят
STEAM_STORE_ITEMS_URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
STEAM_ASSETS_URL = "https://shared.akamai.steamstatic.com/store_item_assets/"
STORE_TYPE_MUSIC = 11  # тип «саундтрек» в ответе магазина
STORE_TYPE_GAME = 0  # тип «игра»; нулевое значение магазин иногда не присылает вовсе
STORE_ITEMS_BATCH = 100  # столько appid в одном запросе — адрес не выходит слишком длинным
STATE_FULLY_INSTALLED = 4  # флаг StateFlags в appmanifest: скачано целиком
_soundtracks_lock = threading.Lock()


def _acf_values(path):
    """appid, name, installdir, StateFlags и LastOwner (SteamID64 аккаунта, который скачал приложение)
    из appmanifest_*.acf — первые встреченные, они в начале файла."""
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            text = f.read()
    except OSError:
        return {}
    values = {}
    for key, value in re.findall(r'^\s*"(appid|name|installdir|stateflags|lastowner)"\s+"([^"]*)"', text,
                                 re.MULTILINE | re.IGNORECASE):
        values.setdefault(key.lower(), value)
    return values


def find_soundtracks(log_result=True):
    """Скачанные саундтреки Steam: [{"appid" (или None), "name", "folder", "tracks": [путь, ...],
    "owner": SteamID64 скачавшего аккаунта или ""}, ...]."""
    albums, seen = [], set()
    for library in steam_library_dirs():
        steamapps = os.path.join(library, "steamapps")
        music = os.path.join(steamapps, "music")
        if not os.path.isdir(music):
            continue
        manifests = {}
        try:
            for file_name in os.listdir(steamapps):
                if file_name.startswith("appmanifest_") and file_name.endswith(".acf"):
                    values = _acf_values(os.path.join(steamapps, file_name))
                    if values.get("installdir"):
                        manifests[os.path.normcase(values["installdir"])] = values
            entries = os.listdir(music)
        except OSError as e:
            log.warning("Не удалось прочитать папку саундтреков %s: %s", music, e)
            continue
        for entry in entries:
            folder = os.path.join(music, entry)
            key = os.path.normcase(os.path.normpath(folder))
            if key in seen or not os.path.isdir(folder):
                continue
            seen.add(key)
            manifest = manifests.get(os.path.normcase(entry), {})
            flags = manifest.get("stateflags", "")
            if flags.isdigit() and not int(flags) & STATE_FULLY_INSTALLED:
                continue  # Steam ещё качает альбом
            tracks = folder_tracks(folder)
            if not tracks:
                continue  # папка пустая
            appid = manifest.get("appid", "")
            albums.append({"appid": int(appid) if appid.isdigit() else None,
                           "name": manifest.get("name") or entry, "folder": folder, "tracks": tracks,
                           "owner": manifest.get("lastowner", "")})
    albums.sort(key=lambda a: natural_key(a["name"]))
    if log_result:
        log.info("Саундтреки Steam: %d%s", len(albums),
                 "".join(f"\n  {a['name']} ({a['appid'] or 'без appid'}): {len(a['tracks'])} треков" for a in albums))
    return albums


def store_items(appids):
    """Сведения магазина о приложениях: {appid: {"type", "name", "parent", "header", "assets"}}.
    Чего нет в магазине — нет и тут. "assets" — адреса картинок {"cover", "hero", "logo"}, какие есть."""
    ids = sorted(set(appids))
    items = {}
    for start in range(0, len(ids), STORE_ITEMS_BATCH):
        query = {"ids": [{"appid": appid} for appid in ids[start:start + STORE_ITEMS_BATCH]],
                 "context": {"language": "russian", "country_code": "US"},
                 "data_request": {"include_assets": True}}
        data = fetch(STEAM_STORE_ITEMS_URL, params={"input_json": json.dumps(query, separators=(",", ":"))}).json()
        for item in (data.get("response") or {}).get("store_items") or []:
            appid = item.get("appid") or item.get("id")
            if not appid or item.get("success") != 1:
                continue
            assets = item.get("assets") or {}
            urls = {}
            if assets.get("asset_url_format"):
                for kind, names in STORE_ASSET_NAMES.items():
                    name = next((assets[n] for n in names if assets.get(n)), None)
                    if name:
                        urls[kind] = STEAM_ASSETS_URL + assets["asset_url_format"].replace("${FILENAME}", name)
            items[appid] = {"type": item.get("type"), "name": item.get("name") or "",
                            "parent": (item.get("related_items") or {}).get("parent_appid"),
                            "header": urls.get("header", ""), "assets": urls}
    return items


def owned_games(appids):
    """Игры среди приложений аккаунта — без дополнений, саундтреков, демо и программ: [{"appid", "name"}].
    Для импорта без ключа: что есть на аккаунте, известно после входа в магазин во встроенном браузере."""
    games = [{"appid": appid, "name": clean_name(item["name"])} for appid, item in store_items(appids).items()
             if item["type"] in (None, STORE_TYPE_GAME) and clean_name(item["name"])]
    return sorted(games, key=lambda g: natural_key(g["name"]))


# Какие картинки магазина нам нужны и как они называются в ответе GetItems (сначала крупные)
STORE_ASSET_NAMES = {
    "header": ("header",),
    "cover": ("library_capsule_2x", "library_capsule"),
    "hero": ("library_hero_2x", "library_hero"),
    "logo": ("library_logo_2x", "library_logo"),
}
_assets_cache = {}  # appid → адреса картинок: за время работы программы они не меняются
_assets_lock = threading.Lock()


def steam_assets(appid, _depth=0):
    """Официальные картинки Steam для игры: {"cover", "hero", "logo"} — какие нашлись.

    У игр последних лет картинки лежат по адресам с хэшем, и старые адреса вида
    steam/apps/<appid>/library_hero.jpg для них не работают. Настоящие адреса отдаёт магазин
    (IStoreBrowseService/GetItems, ключ не нужен). У демоверсии своих картинок часто нет —
    тогда недостающие берём у основной игры (parent_appid).
    """
    with _assets_lock:
        if appid in _assets_cache:
            return _assets_cache[appid]
    item = store_items([appid]).get(appid) or {}
    urls = dict(item.get("assets") or {})
    parent = item.get("parent")
    if parent and parent != appid and _depth == 0 and not all(k in urls for k in ("cover", "hero", "logo")):
        for kind, url in steam_assets(parent, _depth=1).items():
            urls.setdefault(kind, url)
    with _assets_lock:
        _assets_cache[appid] = urls
    return urls


def _steam_asset(appid, kind):
    """Байты картинки kind из магазина Steam по настоящему адресу или None."""
    try:
        url = steam_assets(appid).get(kind)
        return fetch(url).content if url else None
    except (requests.RequestException, ValueError) as e:
        log.info("Магазин Steam не отдал %s для %s: %s", kind, appid, e)
        return None


def _load_soundtrack_cache():
    """steam_soundtracks.json: {"albums": {appid: сведения о саундтреке}, "not_music": [appid, ...],
    "owned": [appid купленных саундтреков], "synced": когда последний раз сверялись со Steam}."""
    with _soundtracks_lock:
        try:
            with open(SOUNDTRACKS_FILE, encoding="utf-8") as f:
                cache = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            cache = {}
    if not isinstance(cache, dict):
        cache = {}
    if "albums" not in cache:  # в первых сборках 2.2 в файле лежали только альбомы
        cache = {"albums": {k: v for k, v in cache.items() if isinstance(v, dict)}}
    cache.setdefault("not_music", [])
    cache.setdefault("owned", [])
    return cache


def _save_soundtrack_cache(cache):
    with _soundtracks_lock:
        try:
            save_json(SOUNDTRACKS_FILE, cache)
        except OSError:
            log.exception("Не удалось сохранить кэш саундтреков")


def _describe_music(appids, cache):
    """Спрашивает магазин о приложениях, про которые ещё ничего не знаем, и запоминает саундтреки среди них.

    Тип приложения не меняется, поэтому каждое приложение спрашиваем один раз. Нет связи — исключение requests.
    """
    albums, not_music, now = cache["albums"], set(cache["not_music"]), time.time()
    wanted = [appid for appid in appids
              if appid not in not_music and (str(appid) not in albums or (
                  albums[str(appid)].get("failed") and now - albums[str(appid)].get("fetched", 0) > SOUNDTRACKS_RETRY))]
    if not wanted:
        return
    items = store_items(wanted)
    parents = {}
    for appid in wanted:
        item = items.get(appid)
        if not item:
            continue  # магазин не знает приложение (сняли с продажи) — спросим при следующей синхронизации
        if item["type"] != STORE_TYPE_MUSIC:
            not_music.add(appid)
            continue
        albums[str(appid)] = {"name": item["name"], "game": item["parent"], "game_name": "",
                              "header": item["header"], "fetched": now}
        if item["parent"]:
            parents.setdefault(item["parent"], []).append(str(appid))
    if parents:
        try:
            names = store_items(parents)
        except (requests.RequestException, ValueError):
            names = {}
        for parent, keys in parents.items():
            for key in keys:
                albums[key]["game_name"] = (names.get(parent) or {}).get("name", "")
    cache["not_music"] = sorted(not_music)


def _store_image(appid, url, download=True):
    """Шапка страницы альбома в магазине — когда другой картинки нет."""
    path = os.path.join(SOUNDTRACK_IMAGES_DIR, f"{appid}.jpg")
    if os.path.exists(path):
        return path
    if not (download and url):
        return None
    try:
        content = fetch(url).content
        os.makedirs(SOUNDTRACK_IMAGES_DIR, exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
    except (requests.RequestException, OSError) as e:
        log.warning("Не удалось скачать картинку саундтрека %s: %s", appid, e)
        return None
    return path


def _steam_cover(appid):
    """Обложка альбома из кэша клиента Steam — та, что видна у саундтрека в библиотеке Steam."""
    steam_dir = find_steam_dir()
    if not (steam_dir and appid):
        return None
    library_cache = os.path.join(steam_dir, "appcache", "librarycache")
    paths = []
    for root, _, names in os.walk(os.path.join(library_cache, str(appid))):  # новый клиент: папка на приложение
        paths += [os.path.join(root, n) for n in names if n.lower().endswith(IMAGE_EXTENSIONS)]
    for folder in (library_cache, os.path.join(steam_dir, "music", "_database", "covers")):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        paths += [os.path.join(folder, n) for n in names  # старый клиент: <appid>_library_600x900.jpg
                  if n.lower().endswith(IMAGE_EXTENSIONS) and re.split(r"[_.]", n)[0] == str(appid)]
    best, best_score = None, None
    for path in paths:
        try:
            with Image.open(path) as image:
                width, height = image.size
        except (OSError, ValueError):
            continue
        ratio = width / height
        if not COVER_RATIO[0] <= ratio <= COVER_RATIO[1] or min(width, height) < 150:
            continue  # шапка, логотип или значок
        score = (abs(math.log(ratio)), -width * height)  # самая квадратная, из равных — самая крупная
        if best_score is None or score < best_score:
            best, best_score = path, score
    return best


def _syncsafe(data):
    return (data[0] << 21) | (data[1] << 14) | (data[2] << 7) | data[3]


def _id3_picture(body, major):
    """(тип картинки, байты) из кадра APIC (PIC в ID3v2.2). Тип 3 — обложка альбома."""
    encoding = body[0]
    if major == 2:
        kind, rest = body[4], body[5:]  # 3 буквы формата вместо MIME
    else:
        end = body.index(b"\x00", 1)
        kind, rest = body[end + 1], body[end + 2:]
    if encoding in (1, 2):  # UTF-16: описание кончается двумя нулями
        i = 0
        while i + 1 < len(rest) and rest[i:i + 2] != b"\x00\x00":
            i += 2
        return kind, rest[i + 2:]
    return kind, rest[rest.index(b"\x00") + 1:]


def _embedded_art(path):
    """Обложка, вшитая в трек: кадр APIC в MP3 (ID3v2) или блок PICTURE во FLAC. None — её нет."""
    best = None
    try:
        with open(path, "rb") as f:
            head = f.read(10)
            if head[:3] == b"ID3" and len(head) == 10:
                major, flags = head[3], head[5]
                data = f.read(_syncsafe(head[6:10]))
                if flags & 0x80 and major < 4:
                    data = data.replace(b"\xff\x00", b"\xff")  # снимаем «рассинхронизацию» ID3
                pos = 0
                if flags & 0x40:  # расширенный заголовок
                    pos = 4 + struct.unpack(">I", data[:4])[0] if major == 3 else _syncsafe(data[:4])
                id_size, header_size = (3, 6) if major == 2 else (4, 10)
                while pos + header_size <= len(data):
                    frame_id = data[pos:pos + id_size]
                    if not frame_id.strip(b"\x00"):
                        break  # дальше — пустое место в теге
                    if major == 2:
                        size = int.from_bytes(data[pos + 3:pos + 6], "big")
                    elif major == 4:
                        size = _syncsafe(data[pos + 4:pos + 8])
                    else:
                        size = struct.unpack(">I", data[pos + 4:pos + 8])[0]
                    body = data[pos + header_size:pos + header_size + size]
                    if major == 4 and body:
                        frame_flags = data[pos + 9]
                        if frame_flags & 0x01:
                            body = body[4:]
                        if frame_flags & 0x02:
                            body = body.replace(b"\xff\x00", b"\xff")
                    pos += header_size + size
                    if frame_id in (b"APIC", b"PIC") and body:
                        kind, image = _id3_picture(body, major)
                        if best is None or kind == 3:
                            best = image
                        if kind == 3:
                            break
            elif head[:4] == b"fLaC":
                f.seek(4)
                while True:
                    block = f.read(4)
                    if len(block) < 4:
                        break
                    last, kind, size = block[0] & 0x80, block[0] & 0x7F, int.from_bytes(block[1:4], "big")
                    if kind != 6:
                        f.seek(size, 1)
                    else:
                        data = f.read(size)
                        picture_type = int.from_bytes(data[0:4], "big")
                        p = 8 + int.from_bytes(data[4:8], "big")  # MIME
                        p += 4 + int.from_bytes(data[p:p + 4], "big") + 16  # описание, размеры и цвета
                        image = data[p + 4:p + 4 + int.from_bytes(data[p:p + 4], "big")]
                        if best is None or picture_type == 3:
                            best = image
                        if picture_type == 3:
                            break
                    if last:
                        break
    except (OSError, ValueError, IndexError, struct.error):
        return best
    return best or None


def _embedded_image(album):
    """Обложка из первых треков альбома — сохраняется в cache\\soundtrack, чтобы не читать треки каждый раз."""
    key = album["appid"] or hashlib.md5(os.path.normcase(album["folder"]).encode("utf-8")).hexdigest()[:12]
    path = os.path.join(SOUNDTRACK_IMAGES_DIR, f"{key}_cover.jpg")
    if os.path.exists(path):
        return path
    for track in album["tracks"][:3]:
        data = _embedded_art(track)
        if not data:
            continue
        try:
            image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
            image.thumbnail((600, 600), Image.Resampling.LANCZOS)
            os.makedirs(SOUNDTRACK_IMAGES_DIR, exist_ok=True)
            image.save(path, quality=92)
            return path
        except (OSError, ValueError, Image.DecompressionBombError) as e:
            log.warning("Не удалось прочитать обложку из %s: %s", track, e)
    return None


def blurred_cover(path, size=160, radius=14):
    """Сильно размытая уменьшенная обложка для подложки плеера: (ширина, высота, байты RGB) или None.

    Картинка маленькая — растянутая на всё окно, она остаётся гладкой, а размывается быстро.
    """
    from PIL import ImageFilter
    try:
        with Image.open(path) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((size, size), Image.Resampling.LANCZOS)
            # Края размытия подтягивают чёрный фон — сначала расширяем картинку её же краями
            pad = radius * 2
            image = _pad_edges(image, pad)
            image = image.filter(ImageFilter.GaussianBlur(radius))
            image = image.crop((pad, pad, image.width - pad, image.height - pad))
            return image.width, image.height, image.tobytes("raw", "RGB")
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        log.warning("Не удалось размыть обложку %s: %s", path, e)
        return None


def _pad_edges(image, pad):
    """Расширяет картинку на pad точек, повторяя крайние ряды (чтобы края размытия не темнели)."""
    width, height = image.size
    canvas = Image.new("RGB", (width + pad * 2, height + pad * 2))
    canvas.paste(image.resize((width + pad * 2, height + pad * 2)), (0, 0))  # грубо заполняем всё
    canvas.paste(image, (pad, pad))
    return canvas


def _album_image(album, header_url):
    """Картинка альбома: обложка из его папки, из кэша клиента Steam или из самих треков,
    а если её нигде нет — шапка страницы альбома в магазине."""
    images = []
    for root, _, names in os.walk(album["folder"]):
        images += [os.path.join(root, n) for n in names if n.lower().endswith(IMAGE_EXTENSIONS)]
    if images:
        named = [p for p in images if any(word in os.path.basename(p).lower() for word in COVER_WORDS)]

        def size(path):
            try:
                return os.path.getsize(path)
            except OSError:
                return 0

        return max(named or images, key=size)  # самая крупная — обычно и есть обложка
    return (_steam_cover(album["appid"]) or _embedded_image(album)
            or (_store_image(album["appid"], header_url) if album["appid"] else None))


def soundtrack_details(albums):
    """Дополняет скачанные альбомы полями "game" (appid игры), "game_name" и "image" (путь к картинке).

    Ответы магазина хранятся в steam_soundtracks.json — к какой игре относится альбом, со временем не меняется.
    Вызывается в фоновом потоке.
    """
    cache = _load_soundtrack_cache()
    ids = [album["appid"] for album in albums if album["appid"]]
    before = json.dumps(cache, sort_keys=True)
    try:
        _describe_music(ids, cache)
    except (requests.RequestException, ValueError) as e:
        log.warning("Магазин Steam не ответил про саундтреки: %s", e)
        for appid in ids:
            info = cache["albums"].setdefault(str(appid), {"failed": True})
            if info.get("failed"):
                info["fetched"] = time.time()
    for album in albums:
        info = (cache["albums"].get(str(album["appid"])) or {}) if album["appid"] else {}
        album["game"] = info.get("game")
        album["game_name"] = info.get("game_name") or ""
        album["image"] = _album_image(album, info.get("header"))
    if json.dumps(cache, sort_keys=True) != before:
        _save_soundtrack_cache(cache)
    return albums


def _owned_items(cache, download):
    items = []
    for appid in cache["owned"]:
        info = cache["albums"].get(str(appid)) or {}
        if info.get("failed"):
            continue
        items.append({"appid": appid, "name": info.get("name") or str(appid), "game": info.get("game"),
                      "game_name": info.get("game_name") or "",
                      "image": _steam_cover(appid) or _store_image(appid, info.get("header"), download)})
    items.sort(key=lambda item: natural_key(item["name"]))
    return items


def owned_soundtracks(owned_appids):
    """Какие из купленных в Steam приложений — саундтреки: [{"appid", "name", "game", "game_name", "image"}, ...].

    owned_appids — всё купленное (игры, DLC, саундтреки). Тип каждого приложения запоминается, так что
    следующая синхронизация спрашивает магазин только о новых покупках. Вызывается в фоновом потоке.
    """
    cache = _load_soundtrack_cache()
    owned = sorted({appid for appid in owned_appids if isinstance(appid, int) and 0 < appid < SHORTCUT_APPID_MIN})
    _describe_music(owned, cache)
    cache["owned"] = [appid for appid in owned
                      if str(appid) in cache["albums"] and not cache["albums"][str(appid)].get("failed")]
    cache["owned_apps"] = owned  # всё, что есть на аккаунте: по нему поиск игр отмечает уже купленные
    cache["synced"] = time.time()
    _save_soundtrack_cache(cache)
    log.info("Куплено в Steam: %d, из них саундтреков: %d", len(owned), len(cache["owned"]))
    return _owned_items(cache, download=True)


def cached_owned_soundtracks():
    """Купленные саундтреки с прошлой синхронизации — без запросов в сеть."""
    return _owned_items(_load_soundtrack_cache(), download=False)


def soundtracks_synced():
    return bool(_load_soundtrack_cache().get("synced"))


def forget_owned_soundtracks():
    """Выход из магазина: список покупок был того, кто вошёл, — забываем его (сведения об альбомах остаются)."""
    cache = _load_soundtrack_cache()
    cache["owned"] = []
    cache["owned_apps"] = []
    cache.pop("synced", None)
    _save_soundtrack_cache(cache)


def owned_apps():
    """appid всего, что есть на аккаунте Steam, — с прошлой синхронизации покупок (вход в магазин
    во встроенном браузере). Пусто — синхронизации ещё не было."""
    return set(_load_soundtrack_cache().get("owned_apps") or [])


# --- Удаление скачанного саундтрека -------------------------------------------
# Скачанный саундтрек — обычное приложение Steam: папка в steamapps\music и appmanifest_<appid>.acf рядом
# с играми. Удалить его можно через сам Steam (steam://uninstall — Steam спросит и уберёт всё сам) или без Steam:
# программа кладёт папку и appmanifest в Корзину Windows, откуда их можно вернуть. Без Steam — только когда он
# закрыт: запущенный Steam держит сведения об альбоме в памяти и может начать качать его заново.
def soundtrack_paths(album):
    """Что удалить вместе с альбомом: [папка альбома, appmanifest (если есть)]. Только папки прямо внутри
    <библиотека>\\steamapps\\music — всё остальное программа не трогает (OSError)."""
    folder = os.path.normpath(album["folder"])
    music = os.path.dirname(folder)
    steamapps = os.path.dirname(music)
    if (os.path.basename(music).lower() != "music" or os.path.basename(steamapps).lower() != "steamapps"
            or not os.path.isdir(folder)):
        raise OSError(f"это не папка саундтрека Steam: {folder}")
    paths = [folder]
    manifest = os.path.join(steamapps, f"appmanifest_{album['appid']}.acf") if album.get("appid") else ""
    if manifest and os.path.isfile(manifest):
        paths.append(manifest)
    return paths


def folder_size(folder):
    total = 0
    for root, _, names in os.walk(folder):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _to_recycle_bin(paths):
    """Файлы и папки — в Корзину Windows (SHFileOperation с «можно отменить»), без окон Windows."""
    import ctypes
    from ctypes import wintypes

    class FileOp(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                    ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]

    fo_delete, allow_undo, no_confirmation, silent, no_error_ui = 3, 0x40, 0x10, 0x4, 0x400
    names = ctypes.create_unicode_buffer("\0".join(paths) + "\0\0")  # список путей кончается двумя нулями
    op = FileOp(None, fo_delete, ctypes.cast(names, ctypes.c_void_p), None,
                allow_undo | no_confirmation | silent | no_error_ui, False, None, None)
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if result or op.fAnyOperationsAborted:
        raise OSError(f"Windows не переместила файлы в Корзину (код {result}). Возможно, трек сейчас открыт")


def remove_soundtrack(album):
    """Удалить скачанный альбом без Steam — в Корзину. Возвращает, сколько файлов и папок убрано."""
    if sys.platform != "win32":
        raise OSError("удаление в Корзину работает только в Windows")
    paths = soundtrack_paths(album)
    _to_recycle_bin(paths)
    log.info("Саундтрек «%s» (%s) удалён в Корзину: %s", album["name"], album.get("appid") or "без appid",
             ", ".join(paths))
    return len(paths)


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .steam import (
    find_steam_dir, steam_library_dirs
)  # noqa: E402
from .steam_library import (
    SHORTCUT_APPID_MIN
)  # noqa: E402
