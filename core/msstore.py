"""Магазин Microsoft для «Игр XBOX» и кэш карточек магазина.

Часть пакета core (раньше — один файл core.py)."""

import json
import os
import re
import threading
import time

from ._base import (
    CACHE_DIR, fetch, log
)

# --- Магазин Microsoft: описание, скриншоты и трейлеры для «Игр XBOX» ---
# Открытый каталог, из которого берёт данные сам магазин Xbox/Microsoft: без ключа и без входа, только чтение
# по HTTPS. Адрес не официальный API — Microsoft может его поменять; тогда у игры просто не будет описания.
# Регион — США (каталог там полный), язык — сначала русский, нет перевода — английский
MS_CATALOG = "https://displaycatalog.mp.microsoft.com/v7.0"
MS_MARKET = "US"
MS_LANGUAGES = "ru-RU,en-US"
MS_ID_RE = re.compile(r"[0-9A-Z]{12}")
MS_IMAGE_HOSTS = ("store-images.s-microsoft.com",)
# Ссылка на игру в магазине: xbox.com/…/games/store/<имя>/9NG557284KT1 или microsoft.com/…/p/<имя>/9NG557284KT1
MS_LINK_RE = re.compile(r"^https?://(?:www\.)?(?:xbox\.com|microsoft\.com|apps\.microsoft\.com)/\S*?/([0-9a-zA-Z]{12})"
                        r"(?:[/?#]\S*)?$")


def msstore_id_from_text(text):
    """Номер игры магазина из вставленной ссылки xbox.com/microsoft.com или самого номера, иначе None."""
    text = str(text or "").strip()
    if MS_ID_RE.fullmatch(text.upper()) and re.search(r"\d", text) and re.search(r"[A-Za-z]", text):
        return text.upper()
    match = MS_LINK_RE.match(text)
    return match.group(1).upper() if match else None


def _ms_https(uri):
    """Адрес картинки или видео каталога — только https; «//store-images…» — с https:."""
    uri = str(uri or "").strip()
    if uri.startswith("//"):
        uri = "https:" + uri
    return uri if uri.startswith("https://") else ""


def msstore_search(term):
    """Игры магазина Microsoft по названию: [{"id", "name", "icon"}] — только игры (без дополнений и валюты).
    Поиск магазина знает не все игры (часто — только старые), поэтому можно вставить и ссылку на игру с xbox.com:
    тогда — ровно эта игра."""
    term = str(term or "").strip()
    product_id = msstore_id_from_text(term)
    if product_id:
        details = msstore_details(product_id)
        log.info("Магазин Microsoft: по ссылке номер %s — %s", product_id,
                 f"«{details['name']}»" if details else "в каталоге не нашлось")
        return [{"id": product_id, "name": (details or {}).get("name") or product_id, "icon": ""}] if details else []
    if term.lower().startswith(("http://", "https://")):
        log.info("Магазин Microsoft: в ссылке не нашёлся номер игры (12 букв и цифр в конце адреса)")
        return []
    if len(term) < 2:
        return []
    data = fetch(f"{MS_CATALOG}/productFamilies/autosuggest", params={
        "market": MS_MARKET, "languages": MS_LANGUAGES, "query": term[:100], "productFamilyNames": "Games",
        "topProducts": 25}).json()
    found, seen = [], set()
    for group in (data or {}).get("Results") or []:
        for product in group.get("Products") or []:
            pid = str(product.get("ProductId") or "")
            if product.get("Type") != "Game" or not MS_ID_RE.fullmatch(pid) or pid in seen:
                continue
            seen.add(pid)
            icon = _ms_https(product.get("Icon"))
            found.append({"id": pid, "name": str(product.get("Title") or pid),
                          "icon": icon + "?w=96&h=96&mode=scale&q=90" if icon else ""})
    return found


def msstore_match(name):
    """Игра магазина Microsoft с тем же названием (без ™, ®, регистра и знаков) или None — тогда не угадываем."""
    def plain(text):
        return " ".join(re.sub(r"[^\w]+", " ", re.sub(r"[™®©]", "", str(text))).casefold().split())
    want = plain(name)
    found = msstore_search(name)
    for game in found:
        if plain(game["name"]) == want:
            return game
    log.info("Магазин Microsoft «%s»: найдено %d, с тем же названием — нет", name, len(found))
    return None


def msstore_details(product_id):
    """Карточка игры из магазина Microsoft — в том же виде, что карточка Steam для страницы игры:
    {"name", "description", "about", "genres", "release_date", "developers", "publishers", "screenshots",
    "movies", "url", "source": "msstore"} или None — такой игры в каталоге нет."""
    if not MS_ID_RE.fullmatch(str(product_id or "")):
        return None
    data = fetch(f"{MS_CATALOG}/products", params={
        "bigIds": product_id, "market": MS_MARKET, "languages": MS_LANGUAGES, "MS-CV": "DGU1mcuYo0WMMp+F.1"}).json()
    products = (data or {}).get("Products") or []
    if not products:
        log.info("Магазин Microsoft: карточки %s нет в каталоге (ответ без Products, поля: %s)", product_id,
                 ", ".join(sorted(map(str, data or {})))[:120] if isinstance(data, dict) else type(data).__name__)
        return None
    product = products[0]
    texts = product.get("LocalizedProperties") or []
    text = next((t for t in texts if str(t.get("Language") or "").lower().startswith("ru")), texts[0] if texts else {})
    screenshots, poster = [], ""
    for image in text.get("Images") or []:
        uri = _ms_https(image.get("Uri"))
        if not uri or not uri.split("/")[2] in MS_IMAGE_HOSTS:
            continue
        if image.get("ImagePurpose") == "Screenshot":
            screenshots.append({"thumb": uri + "?w=600&h=338&mode=scale&q=90",
                                "full": uri + "?w=1920&h=1080&mode=scale&q=90"})
        elif image.get("ImagePurpose") in ("SuperHeroArt", "TitledHeroArt") and not poster:
            poster = uri + "?w=1280&mode=scale&q=90"
    # Трейлеры магазина Microsoft не берём: видеосервер отвечает программе «403 — доступ запрещён» (и в браузере
    # тоже), а старые ролики — не в том виде, что понимает проигрыватель. Для игр XBOX — описание и скриншоты
    movies = []
    release = ""
    market = (product.get("MarketProperties") or [{}])[0] or {}
    stamp = str(market.get("OriginalReleaseDate") or "")
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", stamp)
    if match and match.group(1) > "1971":
        release = f"{match.group(3)}.{match.group(2)}.{match.group(1)}"
    properties = product.get("Properties") or {}
    genres = [str(g) for g in (properties.get("Categories") or [properties.get("Category")]) if g]
    description = str(text.get("ProductDescription") or text.get("ShortDescription") or "").strip()
    developer, publisher = str(text.get("DeveloperName") or "").strip(), str(text.get("PublisherName") or "").strip()
    log.info("Магазин Microsoft %s: язык %s, описание %d знаков, скриншотов %d", product_id,
             text.get("Language") or "?", len(description), len(screenshots))
    return {"name": str(text.get("ProductTitle") or ""), "description": description, "about": "",
            "genres": genres, "release_date": release, "developers": [developer or publisher] if developer or publisher
            else [], "publishers": [publisher] if publisher else [], "screenshots": screenshots, "movies": movies,
            "url": f"https://www.xbox.com/ru-RU/games/store/-/{product_id}", "source": "msstore"}


# --- Магазин Microsoft: карточка игры — один раз в сутки ---
# Раньше карточка (описание, скриншоты) запрашивалась у магазина при каждом открытии страницы игры XBOX: около
# секунды ожидания, и страница перестраивалась, когда ответ приходил. Теперь ответ хранится в памяти и в
# cache/msstore/<код>.json — только то, что магазин и так показывает всем, без данных аккаунта
MSSTORE_CACHE_DIR = os.path.join(CACHE_DIR, "msstore")
MSSTORE_CACHE_TTL = 24 * 3600
_msstore_memory = {}
_msstore_lock = threading.Lock()
_msstore_details_live = msstore_details


def _msstore_cache_path(product_id):
    product_id = str(product_id or "").upper()
    if not re.fullmatch(r"[0-9A-Z]{12}", product_id):  # только код товара — никаких путей из данных
        return None
    return os.path.join(MSSTORE_CACHE_DIR, product_id + ".json")


def msstore_details(product_id, *args, **kwargs):  # noqa: F811 — та же функция, но с запоминанием ответа
    path = _msstore_cache_path(product_id)
    if path is None or args or kwargs:
        return _msstore_details_live(product_id, *args, **kwargs)
    now = time.time()
    with _msstore_lock:
        cached = _msstore_memory.get(path)
    if cached and now - cached[0] < MSSTORE_CACHE_TTL:
        return json.loads(json.dumps(cached[1]))  # копия: страница может дописывать в карточку своё
    try:
        if now - os.path.getmtime(path) < MSSTORE_CACHE_TTL:
            with open(path, encoding="utf-8") as f:
                details = json.load(f)
            if isinstance(details, dict) and details:
                with _msstore_lock:
                    _msstore_memory[path] = (os.path.getmtime(path), details)
                return json.loads(json.dumps(details))
    except (OSError, ValueError):
        pass
    details = _msstore_details_live(product_id)
    if isinstance(details, dict) and details:
        try:
            os.makedirs(MSSTORE_CACHE_DIR, exist_ok=True)
            temp = f"{path}.{threading.get_ident()}.tmp"
            with open(temp, "w", encoding="utf-8") as f:
                json.dump(details, f, ensure_ascii=False)
            os.replace(temp, path)
        except (OSError, TypeError, ValueError) as e:
            log.info("Карточка магазина Microsoft не сохранилась в кэш: %s", e)
        with _msstore_lock:
            _msstore_memory[path] = (now, details)
    return details
