"""Фон и логотип страницы игры, живые фоны, варианты SteamGridDB, оформление XBOX «комбо».

Часть пакета core (раньше — один файл core.py)."""

import io
import json
import os
import re
import threading
import time
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from ._base import (
    CACHE_DIR, REQUEST_TIMEOUT, STEAMGRIDDB_API_URL, STEAM_HERO_URL, STEAM_LOGO_URL, ServiceBusy, clean_name,
    fetch, log, mask_secrets, read_text, save_json, write_text
)

# --- Фон и логотип для страницы игры -------------------------------------------
# Сначала официальные картинки Steam, затем SteamGridDB (разделы Heroes и Logos).
# Скачанное хранится в cache/hero и cache/logo; файл «.none» рядом значит «нигде нет, не искать снова».
HERO_WIDTH = 1920
LOGO_SIZE = (800, 320)
ART_KINDS = ("hero", "logo")
# Отметка «картинки нет» помнит, по каким правилам искали. До 2.3 настоящие адреса картинок Steam
# не спрашивались, и у новых игр фон с логотипом считались ненайденными — такие отметки ищем заново.
MISS_VERSION = "2"


def _known_missing(marker):
    return os.path.exists(marker) and read_text(marker) == MISS_VERSION


def _art_path(game, kind):
    key = str(game["appid"]) if game.get("appid") else "name_" + clean_name(game["name"])
    return os.path.join(CACHE_DIR, kind, key + (".png" if kind == "logo" else ".jpg"))


def _trimmed_logo(path):
    """Логотип без прозрачных полей вокруг: у одних картинок поля огромные, у других их нет,
    и из-за этого логотипы выглядели то крупными, то мелкими. Обрезанная копия — рядом, «_t.png»."""
    trimmed = path[:-4] + "_t.png"
    if os.path.exists(trimmed):
        return trimmed
    try:
        image = Image.open(path).convert("RGBA")
        # Почти прозрачные пиксели (тени, сглаживание) за границу не считаем
        bbox = image.getchannel("A").point(lambda a: 255 if a > 12 else 0).getbbox()
        if bbox:
            image = image.crop(bbox)
        image.save(trimmed)
        return trimmed
    except OSError as e:
        log.warning("Не удалось обрезать логотип %s: %s", path, e)
        return path


def _griddb_game_id(game, api_key):
    headers = {"Authorization": f"Bearer {api_key}"}
    if game.get("appid"):
        try:
            data = fetch(f"{STEAMGRIDDB_API_URL}/games/steam/{game['appid']}", headers=headers).json()
            if data.get("data"):
                return data["data"]["id"]
        except requests.RequestException:
            pass  # по appid не нашлось — ищем по названию
    search_url = f"{STEAMGRIDDB_API_URL}/search/autocomplete/{quote(game['name'], safe='')}"
    found = [item for item in fetch(search_url, headers=headers).json().get("data", []) if item.get("id")]
    # Первой поиск порой ставит не ту игру с похожим названием (другую часть, версию для другой приставки) —
    # если среди найденных есть игра ровно с этим названием (без учёта знаков и регистра), берём её
    wanted = _plain_title(game["name"])
    exact = next((item for item in found if _plain_title(item.get("name") or "") == wanted), None)
    return (exact or found[0])["id"] if found else None


def _plain_title(name):
    """Название без знаков препинания и регистра: «James Bond 007: Blood Stone» = «James Bond 007 - Blood Stone»."""
    return re.sub(r"[^0-9a-zа-яё]+", "", (name or "").casefold())


def _download_art(game, kind, api_key):
    """Байты фона или логотипа: из Steam (по старому адресу, затем по настоящему из магазина),
    иначе из SteamGridDB. None — нигде нет."""
    if game.get("appid"):
        url = (STEAM_HERO_URL if kind == "hero" else STEAM_LOGO_URL).format(appid=game["appid"])
        try:
            return fetch(url).content
        except requests.RequestException:
            pass  # у новых игр Steam хранит картинки по другим адресам — спрашиваем их у магазина
        content = _steam_asset(game["appid"], kind)
        if content:
            return content
    if not api_key:
        return None
    game_id = _griddb_game_id(game, api_key)
    if not game_id:
        return None
    section = "heroes" if kind == "hero" else "logos"
    headers = {"Authorization": f"Bearer {api_key}"}
    items = fetch(f"{STEAMGRIDDB_API_URL}/{section}/game/{game_id}", headers=headers).json().get("data", [])
    return fetch(items[0]["url"]).content if items else None


def _blurred_cover_hero(game):
    """Запасной фон: середина обложки, размытая и чуть затемнённая."""
    cover = find_cover(game["name"])
    if not cover:
        return None
    path = _art_path(game, "hero")[:-4] + "_blur.jpg"
    # Уже размывали эту обложку — берём готовый файл: раньше размытие (уменьшение + Гаусс) делалось
    # при каждом открытии страницы игры без своего фона
    try:
        if os.path.getmtime(path) >= os.path.getmtime(cover):
            return path
    except OSError:
        pass
    image = Image.open(cover).convert("RGB")
    width = HERO_WIDTH // 2
    height = round(width * 620 / 1920)  # пропорции фонов Steam
    image = image.resize((width, round(image.height * width / image.width)), Image.Resampling.LANCZOS)
    top = max(0, (image.height - height) // 2)
    image = image.crop((0, top, width, top + height)).filter(ImageFilter.GaussianBlur(22))
    image = ImageEnhance.Brightness(image).enhance(0.8)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    image.save(path, quality=88)
    return path


def get_artwork(game, kind, api_key=""):
    """Путь к фону (kind="hero") или логотипу ("logo") для страницы игры. None — картинки нет.

    Вызывается в фоновом потоке: может скачивать из интернета.
    """
    path = _art_path(game, kind)
    if os.path.exists(path):
        return _trimmed_logo(path) if kind == "logo" else path
    missing = path + ".none"
    image = None
    if not _known_missing(missing):
        try:
            content = _download_art(game, kind, api_key)
            if content:
                image = Image.open(io.BytesIO(content))
                image.load()
            else:
                os.makedirs(os.path.dirname(missing), exist_ok=True)
                write_text(missing, MISS_VERSION)
        except (requests.RequestException, OSError, ValueError, KeyError) as e:
            log.warning("Не удалось получить %s для «%s»: %s", kind, game["name"], mask_secrets(e))

    if image is not None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if kind == "hero":
            image = image.convert("RGB")
            if image.width > HERO_WIDTH:
                image = image.resize((HERO_WIDTH, round(image.height * HERO_WIDTH / image.width)),
                                     Image.Resampling.LANCZOS)
            image.save(path, quality=90)
        else:
            image = image.convert("RGBA")
            image.thumbnail(LOGO_SIZE, Image.Resampling.LANCZOS)
            image.save(path)
            return _trimmed_logo(path)
        return path
    if kind == "hero":
        return _blurred_cover_hero(game)
    return None


def _animated_path(game, index=None):
    """Выбранный живой фон игры (index None) или просмотренный вариант номер index — пока его не выбрали."""
    base = _art_path(game, "hero")[:-4] + "_anim"
    return base + (".webp" if index is None else f"_{index}.webp")


def _animated_list_path(game):
    return _animated_path(game)[:-5] + ".json"


ANIMATED_MAX = 30  # больше вариантов живого фона не показываем


def _load_animated_list(game):
    """{"urls": [адреса вариантов], "chosen": номер выбранного или None} или None — список ещё не спрашивали."""
    try:
        with open(_animated_list_path(game), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("urls"), list):
            chosen = data.get("chosen")
            return {"urls": [u for u in data["urls"] if isinstance(u, str)],
                    "chosen": chosen if isinstance(chosen, int) else None}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return None


def _save_animated_list(game, data):
    os.makedirs(os.path.dirname(_animated_list_path(game)), exist_ok=True)
    save_json(_animated_list_path(game), data)


def discard_animated_variants(game):
    """Удалить просмотренные, но не выбранные варианты живого фона. Возвращает, сколько байт освободилось."""
    base = os.path.basename(_animated_path(game))[:-5] + "_"
    folder = os.path.dirname(_animated_path(game))
    freed = 0
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    for name in names:
        if name.startswith(base) and (name.endswith(".webp") or name.endswith(".webp.tmp")):
            path = os.path.join(folder, name)
            try:
                size = os.path.getsize(path)
                os.remove(path)
                freed += size
            except OSError:
                pass  # файл ещё открыт — удалится в следующий раз
    return freed


def find_animated_hero(game, api_key):
    """Есть ли у игры живые фоны в SteamGridDB (анимированный WebP): {"path": выбранный и скачанный файл
    или None, "urls": адреса всех вариантов, "chosen": номер выбранного или None} или None — ключа нет или
    живого фона у игры нет.

    Сами файлы здесь не качаются — только по кнопке на странице игры (download_animated_hero): живые фоны
    весят до 50 МБ. Список вариантов запоминается рядом с фонами («_anim.json»), «.none» — живого фона нет
    (забывается после смены ключа SteamGridDB, как и для обычных фонов). Просмотренные, но не выбранные
    варианты, оставшиеся с прошлого раза, здесь же удаляются.
    """
    if not api_key:
        return None
    discard_animated_variants(game)
    path = _animated_path(game)
    kept = path if os.path.exists(path) else None
    data = _load_animated_list(game)
    if data and data["urls"]:
        return {"path": kept, "urls": data["urls"], "chosen": data["chosen"] if kept else None}
    url_file, missing = path + ".url", path + ".none"
    if os.path.exists(missing) and not kept:
        return None
    try:
        game_id = _griddb_game_id(game, api_key)
        items = []
        if game_id:
            # Qt проигрывает анимированный WebP; анимированный PNG он показал бы неподвижной картинкой
            items = fetch(f"{STEAMGRIDDB_API_URL}/heroes/game/{game_id}",
                          headers={"Authorization": f"Bearer {api_key}"},
                          params={"types": "animated", "mimes": "image/webp"}).json().get("data", [])
        urls = list(dict.fromkeys(item["url"] for item in items if item.get("url")))[:ANIMATED_MAX]
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError) as e:
        log.warning("Не удалось узнать про живой фон для «%s»: %s", game["name"], mask_secrets(e))
        return {"path": kept, "urls": [], "chosen": None} if kept else None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not urls:
        if not kept:
            write_text(missing, "")
            return None
        return {"path": kept, "urls": [], "chosen": None}
    chosen = None
    if kept:  # до 2.3 скачивался только первый вариант, его адрес лежал в «.url»
        old = read_text(url_file)
        chosen = urls.index(old) if old in urls else 0
    _save_animated_list(game, {"urls": urls, "chosen": chosen})
    for stale in (url_file, missing):
        if os.path.exists(stale):
            os.remove(stale)
    log.info("Живой фон для «%s»: вариантов в SteamGridDB — %d", game["name"], len(urls))
    return {"path": kept, "urls": urls, "chosen": chosen}


def download_animated_hero(game, index, url, progress=None, cancelled=None):
    """Скачать вариант живого фона номер index. Первый скачанный сразу становится выбранным, остальные лежат
    отдельными файлами, пока пользователь не выберет (keep_animated_hero) или не уйдёт со страницы игры.
    progress(проценты или -1, если сервер не сказал размер) — по ходу загрузки, cancelled() → True — бросить
    (открыли другую игру). Путь к файлу или None, если загрузку бросили."""
    data = _load_animated_list(game) or {"urls": [url], "chosen": None}
    kept = _animated_path(game)
    if os.path.exists(kept) and data["chosen"] == index:
        return kept
    first = not os.path.exists(kept)
    path = kept if first else _animated_path(game, index)
    if os.path.exists(path):
        return path
    tmp_path = path + ".tmp"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with requests.get(url, timeout=REQUEST_TIMEOUT, stream=True) as response:
        response.raise_for_status()
        total, done = int(response.headers.get("Content-Length") or 0), 0
        with open(tmp_path, "wb") as f:
            for chunk in response.iter_content(256 * 1024):
                if cancelled and cancelled():
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(min(99, done * 100 // total) if total else -1)
    if cancelled and cancelled():
        os.remove(tmp_path)
        return None
    os.replace(tmp_path, path)
    if first:
        data["chosen"] = index
        _save_animated_list(game, data)
    log.info("Живой фон для «%s», вариант %d: %d КБ%s", game["name"], index + 1, done // 1024,
             " — выбран" if first else "")
    return path


def keep_animated_hero(game, index):
    """Оставить вариант живого фона номер index, остальные просмотренные удалить.
    Возвращает {"path": выбранный файл, "freed": сколько байт освободилось}."""
    data = _load_animated_list(game) or {"urls": [], "chosen": None}
    kept = _animated_path(game)
    variant = _animated_path(game, index)
    freed = 0
    if data["chosen"] != index and os.path.exists(variant):
        if os.path.exists(kept):
            freed += os.path.getsize(kept)
        os.replace(variant, kept)
        data["chosen"] = index
        _save_animated_list(game, data)
    freed += discard_animated_variants(game)
    log.info("Живой фон для «%s»: оставлен вариант %d, освобождено %d КБ", game["name"], index + 1, freed // 1024)
    return {"path": kept, "freed": freed}


def make_backdrop(hero_path):
    """Подложка для всей страницы игры: фон, сильно размытый и затемнённый. Маленькая — её растянут."""
    path = os.path.splitext(hero_path)[0] + "_backdrop.jpg"
    if os.path.exists(path):
        return path
    image = Image.open(hero_path).convert("RGB")
    image = image.resize((480, max(1, round(image.height * 480 / image.width))), Image.Resampling.LANCZOS)
    image = image.filter(ImageFilter.GaussianBlur(18))
    image = ImageEnhance.Brightness(image).enhance(0.75)
    image.save(path, quality=85)
    return path


# Своя картинка фона рулетки. Программа делает из неё копию — уменьшенную и размытую, как матовое стекло, —
# и дальше берёт только копию: сам файл пользователя не трогается, путь к нему нигде не хранится.
ROULETTE_BACKDROP_FILE = os.path.join(CACHE_DIR, "backdrop", "roulette.jpg")
ROULETTE_BACKDROP_WIDTH = 1280  # больше не нужно: картинка размыта и растягивается на окно
ROULETTE_BACKDROP_BLUR = 14


def save_roulette_backdrop(source):
    """Сделать фон рулетки из картинки source. Возвращает путь к готовой копии. Не картинка — ValueError."""
    try:
        with Image.open(source) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")  # фото с телефона — правильной стороной вверх
    except (OSError, Image.DecompressionBombError) as e:
        raise ValueError(f"это не картинка или она повреждена ({e})") from None
    if image.width > ROULETTE_BACKDROP_WIDTH:
        image = image.resize((ROULETTE_BACKDROP_WIDTH, max(1, round(image.height * ROULETTE_BACKDROP_WIDTH /
                                                                    image.width))), Image.Resampling.LANCZOS)
    image = image.filter(ImageFilter.GaussianBlur(ROULETTE_BACKDROP_BLUR))
    os.makedirs(os.path.dirname(ROULETTE_BACKDROP_FILE), exist_ok=True)
    tmp_path = ROULETTE_BACKDROP_FILE + ".tmp"
    image.save(tmp_path, "JPEG", quality=90)
    os.replace(tmp_path, ROULETTE_BACKDROP_FILE)
    log.info("Фон рулетки: своя картинка, %d×%d", image.width, image.height)
    return ROULETTE_BACKDROP_FILE


def roulette_backdrop():
    """Путь к своей картинке фона рулетки или None — её нет."""
    return ROULETTE_BACKDROP_FILE if os.path.exists(ROULETTE_BACKDROP_FILE) else None


# --- Другой вариант картинки из SteamGridDB --------------------------------------
# Окно «Обложка из SteamGridDB» (из меню) и кнопки «Фон» и «Логотип» в шапке страницы игры листают варианты
# из SteamGridDB стрелками, по кругу. Обложки — только 600×900, как остальные на барабане
# (нет таких — любые вертикальные). Список вариантов и какой сейчас показан — в cache/griddb_variants.json.
GRIDDB_VARIANTS_FILE = os.path.join(CACHE_DIR, "griddb_variants.json")
GRIDDB_VARIANTS_TTL = 7 * 24 * 3600  # за неделю на сайт выкладывают новые картинки — список спрашиваем заново
GRIDDB_VARIANTS_MAX = 50
GRIDDB_SECTIONS = {"cover": "grids", "hero": "heroes", "logo": "logos"}
GRIDDB_KIND_NAMES = {"cover": "Обложка", "hero": "Фон", "logo": "Логотип"}
_griddb_variants_lock = threading.Lock()


def _variant_key(game, kind):
    return kind + ":" + (str(game["appid"]) if game.get("appid") else "name_" + clean_name(game["name"]).casefold())


def _load_griddb_variants():
    try:
        with open(GRIDDB_VARIANTS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _griddb_variant_urls(game, kind, api_key):
    """Адреса всех картинок kind игры в SteamGridDB: сначала те, что выше оценены на сайте."""
    game_id = _griddb_game_id(game, api_key)
    if not game_id:
        return []
    headers = {"Authorization": f"Bearer {api_key}"}
    url = f"{STEAMGRIDDB_API_URL}/{GRIDDB_SECTIONS[kind]}/game/{game_id}"
    params = {"types": "static"}  # живые фоны — отдельной кнопкой в шапке
    if kind == "cover":
        items = fetch(url, headers=headers, params=dict(params, dimensions="600x900")).json().get("data", [])
        if not items:
            items = [item for item in fetch(url, headers=headers, params=params).json().get("data", [])
                     if (item.get("height") or 0) > (item.get("width") or 0)]
    else:
        items = fetch(url, headers=headers, params=params).json().get("data", [])
    return list(dict.fromkeys(item["url"] for item in items if item.get("url")))[:GRIDDB_VARIANTS_MAX]


def _current_art(game, kind):
    """Путь к картинке kind, которая сейчас у игры, или None."""
    if kind == "cover":
        return find_cover(game["name"])
    path = _art_path(game, kind)
    return path if os.path.exists(path) else None


def _same_picture(image, path):
    """Та же картинка, что в файле path (с точностью до сжатия и размера)."""
    from PIL import ImageChops

    try:
        with Image.open(path) as current:
            small = [im.convert("L").resize((32, 32)) for im in (image, current)]
    except (OSError, ValueError):
        return False
    return sum(ImageChops.difference(*small).getdata()) / 1024 < 8


def _save_art_variant(game, kind, image, content):
    """Сохранить вариант на место картинки kind игры. Возвращает путь, который показывать."""
    if kind == "cover":
        path = save_cover_bytes(game["name"], content)
        mark_custom_cover(game["name"])  # выбранную вручную обложку программа сама не заменит
        return path
    path = _art_path(game, kind)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    stale = [path + ".none", path[:-4] + ("_backdrop.jpg" if kind == "hero" else "_t.png")]
    for old in stale:  # подложка и обрезанный логотип собраны из прошлой картинки
        if os.path.exists(old):
            os.remove(old)
    if kind == "hero":
        image = image.convert("RGB")
        if image.width > HERO_WIDTH:
            image = image.resize((HERO_WIDTH, round(image.height * HERO_WIDTH / image.width)),
                                 Image.Resampling.LANCZOS)
        image.save(path, quality=90)
        return path
    image = image.convert("RGBA")
    image.thumbnail(LOGO_SIZE, Image.Resampling.LANCZOS)
    image.save(path)
    return _trimmed_logo(path)


def next_griddb_art(game, kind, api_key, step=1):
    """Следующий (step=1) или предыдущий (step=-1) вариант обложки, фона или логотипа (kind: "cover" | "hero" |
    "logo") из SteamGridDB, по кругу. Сохраняется на место прежней картинки. Возвращает {"path", "index",
    "count"} или None — вариантов нет. SteamGridDB не ответил и со второго раза — ServiceBusy. В фоновом потоке."""
    step = -1 if step < 0 else 1
    key = _variant_key(game, kind)
    with _griddb_variants_lock:
        entry = _load_griddb_variants().get(key) or {}
    urls = entry.get("urls") if time.time() - (entry.get("fetched") or 0) < GRIDDB_VARIANTS_TTL else None
    error = None
    for attempt in range(2):
        if attempt:
            time.sleep(GRIDDB_RETRY_PAUSE)
        try:
            if not urls:
                urls = _griddb_variant_urls(game, kind, api_key)
            error = None
            break
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            error = e
    if error is not None:
        log.warning("%s «%s»: SteamGridDB не ответил и со второго раза: %s", GRIDDB_KIND_NAMES[kind], game["name"],
                    mask_secrets(error))
        raise ServiceBusy("SteamGridDB сейчас не отвечает. Так бывает минуту-другую — попробуйте чуть позже.")
    if not urls:
        log.info("%s «%s»: в SteamGridDB вариантов нет", GRIDDB_KIND_NAMES[kind], game["name"])
        return None
    current = _current_art(game, kind)
    # Ещё не листали — сейчас стоит первый вариант (или картинка не из SteamGridDB): вперёд — первый, назад — последний
    start = -1 if step > 0 else 0
    index = entry.get("index", start) if entry.get("urls") == urls else start
    image = content = None
    for _ in range(min(len(urls), 4)):  # тот же вариант, что уже стоит, пропускаем
        index = (index + step) % len(urls)
        try:
            content = fetch(urls[index]).content
            image = Image.open(io.BytesIO(content))
            image.load()
        except (requests.RequestException, OSError, ValueError) as e:
            log.warning("%s «%s», вариант %d не скачался: %s", GRIDDB_KIND_NAMES[kind], game["name"], index + 1, e)
            image = None
            continue
        if not (current and len(urls) > 1 and _same_picture(image, current)):
            break
    if image is None:
        raise ServiceBusy("Картинка из SteamGridDB не скачалась — попробуйте ещё раз.")
    with _griddb_variants_lock:
        data = _load_griddb_variants()
        data[key] = {"urls": urls, "index": index, "fetched": entry.get("fetched") if entry.get("urls") == urls
                     else time.time()}
        try:
            os.makedirs(os.path.dirname(GRIDDB_VARIANTS_FILE), exist_ok=True)
            save_json(GRIDDB_VARIANTS_FILE, data)
        except OSError:
            log.exception("Не удалось запомнить варианты картинок SteamGridDB")
    path = _save_art_variant(game, kind, image, content)
    log.info("%s «%s» из SteamGridDB: вариант %d из %d", GRIDDB_KIND_NAMES[kind], game["name"], index + 1, len(urls))
    return {"path": path, "index": index, "count": len(urls)}


def clear_artwork_misses():
    """Забыть, для каких игр не нашлось фона и логотипа, — после смены ключа SteamGridDB."""
    for kind in ART_KINDS:
        folder = os.path.join(CACHE_DIR, kind)
        if os.path.isdir(folder):
            for file_name in os.listdir(folder):
                if file_name.endswith(".none"):
                    os.remove(os.path.join(folder, file_name))


# --- Игра XBOX «комбо»: магазин Microsoft + Steam ---
# Игру XBOX, найденную в магазине Microsoft (ms_id), можно ещё связать со Steam (appid) — ради трейлера, отзывов и
# обзоров. Например, «The Evil Within Digital Bundle» есть только в магазине Xbox, а в Steam — «The Evil Within».
# Оформление (обложка, фон, логотип) у такой игры — по её собственному названию, как при добавлении: номер Steam
# для картинок не берём, иначе SteamGridDB подставил бы оформление другой игры
def art_identity(game):
    """Игра для поиска картинок: у игры XBOX из магазина Microsoft — без номера Steam.
    Кроме игр, которые сначала связали со Steam, а потом с магазином (art_steam): их оформление уже выбрано по
    номеру Steam — после связи с магазином фон и логотип остаются прежними."""
    if (isinstance(game, dict) and game.get("ms_id") and game.get("appid")  # ms_id бывает только у игр XBOX
            and not game.get("art_steam")):
        return {k: v for k, v in game.items() if k != "appid"}
    return game


_get_artwork_any = get_artwork
_griddb_game_id_any = _griddb_game_id


def get_artwork(game, *args, **kwargs):  # noqa: F811 — та же функция, но с art_identity
    return _get_artwork_any(art_identity(game), *args, **kwargs)


def _griddb_game_id(game, *args, **kwargs):  # noqa: F811
    return _griddb_game_id_any(art_identity(game), *args, **kwargs)


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .covers import (
    GRIDDB_RETRY_PAUSE, find_cover, mark_custom_cover, save_cover_bytes
)  # noqa: E402
from .soundtracks import (
    _steam_asset
)  # noqa: E402
