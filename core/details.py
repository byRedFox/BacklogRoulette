"""Карточка игры Steam: описание, отзывы, достижения, скриншоты.

Часть пакета core (раньше — один файл core.py)."""

import hashlib
import html
import io
import json
import os
import random
import re
import threading
import time
import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from ._base import (
    BASE_DIR, CACHE_DIR, DETAILS_CACHE_FILE, DETAILS_CACHE_TTL, STEAM_APP_DETAILS_URL,
    STEAM_GLOBAL_ACHIEVEMENTS_URL, STEAM_PLAYER_ACHIEVEMENTS_URL, STEAM_SCHEMA_URL, fetch, log, mask_secrets,
    save_json
)

# --- Карточка игры ----------------------------------------------------------
MAX_SCREENSHOTS = 10
MAX_MOVIES = 2
DETAILS_VERSION = 4  # 4: трейлеры HLS раньше маленьких mp4; старые записи перезапрашиваются
TRANSLATE_URL = "https://translate.googleapis.com/translate_a/single"
_details_lock = threading.Lock()  # кэш карточек читают и пишут фоновые потоки


def _strip_html(text):
    """HTML из магазина Steam в обычный текст с абзацами и пунктами списков."""
    text = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>|<h\d[^>]*>", "\n", text or "", flags=re.IGNORECASE)
    text = re.sub(r"<li[^>]*>", "• ", text, flags=re.IGNORECASE)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = [line.strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _movie_sources(movie):
    """Адреса трейлера по порядку попыток — от лучшего качества к худшему.

    С 2025 года Steam у новых трейлеров отдаёт только потоки HLS/DASH (до 1080p), обычных mp4 в ответе нет.
    HLS открывает проигрыватель FFmpeg. Если его нет, остаются старые mp4 на CDN Steam — у новых
    трейлеров там обычно только маленькая версия.
    """
    sources = []
    for key in ("mp4", "webm"):
        if (movie.get(key) or {}).get("max"):
            sources.append(movie[key]["max"])
    if movie.get("hls_h264"):
        sources.append(movie["hls_h264"])
    base = f"https://cdn.akamai.steamstatic.com/steam/apps/{movie['id']}" if movie.get("id") else None
    if base:
        sources.append(f"{base}/movie_max.mp4")
    for key in ("mp4", "webm"):
        if (movie.get(key) or {}).get("480"):
            sources.append(movie[key]["480"])
    if base:
        sources.append(f"{base}/movie480.mp4")
    return list(dict.fromkeys(sources))  # без повторов, порядок сохраняется


REVIEW_EXCERPTS = 3
REVIEW_MAX_CHARS = 450
# 22 октября 2026 Steam отключил старый адрес store.steampowered.com/appreviews (теперь он ведёт
# на главную магазина). Новый метод Web API работает без ключа, параметры передаются в input_json.
STEAM_REVIEWS_API_URL = "https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/"
REVIEWS_FILTER_HELPFUL = 0  # самые полезные
REVIEWS_PURCHASE_ALL = 1  # и купившие в Steam, и получившие игру иначе
STEAMSPY_URL = "https://steamspy.com/api.php"


def _reviews_json(appid, **params):
    """Страница отзывов из нового метода Steam. Ответ лежит внутри "response"."""
    query = {"appid": int(appid), "purchase_type": REVIEWS_PURCHASE_ALL, "display_language": "russian", **params}
    response = fetch(STEAM_REVIEWS_API_URL, params={"input_json": json.dumps(query)})
    data = response.json().get("response")
    if not isinstance(data, dict):
        raise ValueError("Steam прислал отзывы в непонятном виде")
    return data


def _steamspy_summary(appid):
    """Запасной источник: число положительных и отрицательных отзывов Steam по данным SteamSpy."""
    data = fetch(STEAMSPY_URL, params={"request": "appdetails", "appid": appid}).json()
    positive, negative = int(data.get("positive") or 0), int(data.get("negative") or 0)
    if not positive + negative:
        return None
    total = positive + negative
    return {"review_score_desc": score_description(positive, total), "total_positive": positive,
            "total_reviews": total}


def score_description(positive, total):
    """Подпись оценки по правилам Steam: «Очень положительные», «Смешанные» и т. д."""
    if not total:
        return ""
    share = positive / total * 100
    if share >= 80:
        if share >= 95 and total >= 500:
            return "Крайне положительные"
        return "Очень положительные" if total >= 50 else "Положительные"
    if share >= 70:
        return "В основном положительные"
    if share >= 40:
        return "Смешанные"
    if share >= 20:
        return "В основном отрицательные"
    if total >= 500:
        return "Крайне отрицательные"
    return "Очень отрицательные" if total >= 50 else "Отрицательные"


def fetch_reviews(appid):
    """Отзывы игроков из Steam: общая оценка и пара самых полезных отзывов на русском.

    Нет русских — берём английские и переводим. None — Steam не ответил.
    """
    try:
        # Общая оценка по всем языкам приходит в query_summary вместе с первой страницей отзывов
        summary = _reviews_json(appid, languages=["all"], num_per_page=1).get("query_summary") or {}
    except (requests.RequestException, ValueError) as e:
        log.warning("Не удалось загрузить оценку Steam для %s: %s — спрашиваем SteamSpy", appid, e)
        try:
            summary = _steamspy_summary(appid)
        except (requests.RequestException, ValueError) as e:
            log.warning("SteamSpy тоже не ответил для %s: %s", appid, e)
            summary = None
        if not summary:
            return None
        # Тексты отзывов SteamSpy не отдаёт, а Steam только что отказал — не мучаем его второй раз
        return {"version": REVIEWS_VERSION, "score": summary["review_score_desc"],
                "positive": summary["total_positive"], "total": summary["total_reviews"],
                "excerpts": [], "fetched": time.time()}

    excerpts = []
    try:
        for language in ("russian", "english"):
            data = _reviews_json(appid, languages=[language], filter=REVIEWS_FILTER_HELPFUL, day_range=365,
                                 num_per_page=REVIEW_EXCERPTS * 3)
            for review in data.get("reviews") or []:
                if len(excerpts) >= REVIEW_EXCERPTS:
                    break
                text = re.sub(r"\[/?[a-z0-9*=]+\]", "", review.get("review", ""))  # разметка BBCode
                text = re.sub(r"\s+", " ", text).strip()
                if len(text) < 40:
                    continue  # «10/10», «топ» и подобное нам не интересно
                if len(text) > REVIEW_MAX_CHARS:
                    text = text[:REVIEW_MAX_CHARS].rsplit(" ", 1)[0] + "…"
                translated = False
                if language != "russian":
                    russian = translate_to_russian(text)
                    if russian:
                        text, translated = russian, True
                hours = (review.get("author") or {}).get("playtime_forever", 0) / 60
                excerpts.append({"text": text, "up": bool(review.get("voted_up")),
                                 "hours": round(hours, 1), "translated": translated})
            if excerpts:
                break
    except (requests.RequestException, ValueError) as e:
        log.warning("Не удалось загрузить тексты отзывов Steam для %s: %s", appid, e)  # оценку всё равно покажем
    positive, total = summary.get("total_positive", 0), summary.get("total_reviews", 0)
    return {
        "version": REVIEWS_VERSION,
        "score": summary.get("review_score_desc") or score_description(positive, total),
        "positive": positive,
        "total": total,
        "excerpts": excerpts,
        "fetched": time.time(),
    }


REVIEWS_CACHE_FILE = os.path.join(BASE_DIR, "steam_reviews.json")
REVIEWS_CACHE_TTL = 24 * 3600  # отзывы меняются часто — обновляем раз в сутки
REVIEWS_VERSION = 2  # 2: новый метод Steam; записи, собранные через SteamSpy без цитат, перезапрашиваются
_reviews_lock = threading.Lock()


def get_reviews(appid):
    """Отзывы из кэша steam_reviews.json, а если их нет или они старше суток — из Steam."""
    key = str(appid)
    with _reviews_lock:
        try:
            with open(REVIEWS_CACHE_FILE, encoding="utf-8") as f:
                cache = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            cache = {}
    cached = cache.get(key) if isinstance(cache, dict) else None
    if (cached and cached.get("version") == REVIEWS_VERSION
            and time.time() - cached.get("fetched", 0) < REVIEWS_CACHE_TTL):
        return cached
    reviews = fetch_reviews(appid)
    if reviews is None:
        return cached  # Steam не ответил — покажем старые, если были
    with _reviews_lock:
        try:
            with open(REVIEWS_CACHE_FILE, encoding="utf-8") as f:
                cache = json.load(f)
            if not isinstance(cache, dict):
                cache = {}
        except (FileNotFoundError, json.JSONDecodeError):
            cache = {}
        cache[key] = reviews
        try:
            save_json(REVIEWS_CACHE_FILE, cache)
        except OSError:
            log.exception("Не удалось сохранить кэш отзывов")
    return reviews


def fetch_game_details(appid):
    """Карточка игры со страницы магазина Steam на русском. None — магазин эту игру не отдаёт."""
    info = {}
    # Часть игр недоступна в магазине вашего региона — тогда спрашиваем американский
    for region in ({}, {"cc": "us"}):
        data = fetch(STEAM_APP_DETAILS_URL, params={"appids": appid, "l": "russian", **region}).json()
        info = (data or {}).get(str(appid)) or {}
        if info.get("success"):
            break
    if not info.get("success"):
        return None

    d = info.get("data") or {}
    release = d.get("release_date") or {}
    movies = []
    for movie in d.get("movies") or []:
        sources = _movie_sources(movie)
        if sources:
            movies.append({"name": movie.get("name", ""), "thumb": movie.get("thumbnail"), "sources": sources})

    # Русского описания у игры нет — Steam присылает английское. Переводит его translate_details отдельно,
    # уже после показа страницы: переводчик бывает медленным, и страница не должна его ждать.
    # Названия, разработчиков и жанры оставляем как в Steam.
    description = _strip_html(d.get("short_description"))
    about = _strip_html(d.get("about_the_game") or d.get("detailed_description"))
    if about == description or len(about) <= len(description) + 40:
        about = ""  # полное описание ничего не добавляет к краткому
    return {
        "version": DETAILS_VERSION,
        "appid": appid,
        "name": d.get("name", ""),
        "description": description,
        "about": about,
        "translated": False,
        "metacritic_url": (d.get("metacritic") or {}).get("url"),
        "achievements_total": (d.get("achievements") or {}).get("total", 0),
        # Есть ли у игры коллекционные карточки — отметка магазина (категория 29). У старых карточек в кэше
        # ключа нет — тогда «не знаем», и кнопка «Карточки» видна
        "trading_cards": any(c.get("id") == 29 for c in d.get("categories") or [] if isinstance(c, dict)),
        "genres": [g["description"] for g in d.get("genres") or [] if g.get("description")],
        "developers": d.get("developers") or [],
        "release_date": release.get("date", ""),
        "coming_soon": bool(release.get("coming_soon")),
        "metacritic": (d.get("metacritic") or {}).get("score"),
        "header": d.get("header_image"),
        "screenshots": [{"thumb": s.get("path_thumbnail"), "full": s["path_full"]}
                        for s in (d.get("screenshots") or [])[:MAX_SCREENSHOTS] if s.get("path_full")],
        "movies": movies[:MAX_MOVIES],
        # У демоверсии — appid полной игры: если у демо нет своих скриншотов, показываем её
        "fullgame": int((d.get("fullgame") or {}).get("appid") or 0) or None,
        "fetched": time.time(),
    }


def _load_details_cache():
    try:
        with open(DETAILS_CACHE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


UNTRANSLATED_TTL = 3600  # переводчик отказал (часто «слишком много запросов») — пробуем снова через час


def _details_ttl(details):
    """Сколько хранить карточку: две недели, но час — если описание осталось непереведённым."""
    if needs_translation(details):
        return UNTRANSLATED_TTL
    return DETAILS_CACHE_TTL


def needs_translation(details):
    """Есть ли в карточке описание не на русском — тогда его переводит translate_details."""
    return any(text and not _is_russian(text) for text in (details.get("description"), details.get("about")))


def translate_details(details):
    """Описание карточки на русском: карточка с переводом (она же сохраняется в кэш) или None —
    переводить нечего или переводчик не ответил (тогда остаётся оригинал, попробуем при следующем открытии)."""
    if not needs_translation(details):
        return None
    result, changed = dict(details), False
    for key in ("description", "about"):
        text, translated = _to_russian(details.get(key) or "")
        if translated:
            result[key], changed = text, True
    if not changed:
        return None
    result["translated"] = True
    with _details_lock:
        cache = _load_details_cache()
        # В кэш — только перевод: скриншоты полной игры у демо (media_from) туда не попадают
        entry = dict(cache.get(str(details["appid"])) or details)
        entry.pop("media_from", None)
        entry.update(description=result["description"], about=result["about"], translated=True)
        cache[str(details["appid"])] = entry
        try:
            save_json(DETAILS_CACHE_FILE, cache)
        except OSError:
            log.exception("Не удалось сохранить кэш карточек игр")
    return result


def get_game_details(appid, _parent=True):
    """Карточка из кэша steam_details.json, а если её нет или она старше двух недель — из магазина."""
    key = str(appid)
    with _details_lock:
        cached = _load_details_cache().get(key)
    # До 2.3 у карточек не было "fullgame" — карточку без скриншотов (обычно демо) перезапрашиваем
    stale = cached and "fullgame" not in cached and not cached.get("screenshots")
    if (cached and not stale and cached.get("version") == DETAILS_VERSION
            and time.time() - cached.get("fetched", 0) < _details_ttl(cached)):
        return _with_parent_media(cached) if _parent else cached
    try:
        details = fetch_game_details(appid)
    except (requests.RequestException, ValueError):
        if cached:  # нет сети — показываем старую карточку
            log.warning("Не удалось обновить карточку %s, показываю сохранённую", appid)
            return cached
        raise
    if details:
        with _details_lock:
            cache = _load_details_cache()
            cache[key] = details
            try:
                save_json(DETAILS_CACHE_FILE, cache)
            except OSError:
                log.exception("Не удалось сохранить кэш карточек игр")
    return _with_parent_media(details) if details and _parent else details


def _with_parent_media(details):
    """У демоверсии нет своих скриншотов и трейлеров — берём их у полной игры. В кэш это не пишется."""
    parent = details.get("fullgame")
    if details.get("screenshots") or not parent or parent == details.get("appid"):
        return details
    try:
        full = get_game_details(parent, _parent=False)
    except (requests.RequestException, ValueError) as e:
        log.info("Скриншоты полной игры %s для демо %s не загрузились: %s", parent, details.get("appid"), e)
        return details
    if not full or not full.get("screenshots"):
        return details
    log.info("У демо %s нет своих скриншотов — показываю скриншоты полной игры %s", details.get("appid"), parent)
    return dict(details, screenshots=full["screenshots"], movies=details.get("movies") or full.get("movies") or [],
                media_from=full.get("name") or "")


def get_achievements(appid, api_key, steam_id):
    """Достижения игры: названия и описания на русском, доля игроков, получено ли у вас.

    Нужен ключ Steam Web API. Свой прогресс берётся из Web API, а если он отказал — со страницы профиля;
    не вышло и там — "unlocked" = None, а в "progress_note" — почему.
    Возвращает None, если у игры нет достижений.
    """
    if not api_key:
        return {"error": "Достижения Steam отдаёт только с ключом Steam Web API.", "no_key": True}
    schema = fetch(STEAM_SCHEMA_URL, params={"key": api_key, "appid": appid, "l": "russian"}).json()
    items = ((schema.get("game") or {}).get("availableGameStats") or {}).get("achievements") or []
    if not items:
        return None

    percents = {}
    try:
        data = fetch(STEAM_GLOBAL_ACHIEVEMENTS_URL, params={"gameid": appid}).json()
        for a in (data.get("achievementpercentages") or {}).get("achievements") or []:
            percents[a["name"]] = float(a.get("percent") or 0)
    except (requests.RequestException, ValueError, KeyError) as e:
        log.warning("Нет статистики достижений для %s: %s", appid, e)

    mine, progress_note, private = None, "", False
    if steam_id:
        mine, progress_note, private = _player_achievements(appid, api_key, steam_id)
    else:
        progress_note = "Чтобы видеть свой прогресс, укажите SteamID64 в настройках."

    result = []
    for a in items:
        api_name = a.get("name", "")
        unlocked_at = mine.get(api_name.casefold()) if mine is not None else None
        result.append({
            "name": a.get("displayName") or api_name,
            "description": a.get("description", ""),
            "hidden": bool(a.get("hidden")),
            "icon": a.get("icon"),
            "icon_gray": a.get("icongray") or a.get("icon"),
            "percent": percents.get(api_name),
            "unlocked": unlocked_at is not None,
            "unlocked_at": unlocked_at or 0,
        })
    # Сначала полученные (свежие выше), потом остальные — от самых частых к редким
    result.sort(key=lambda a: (not a["unlocked"], -a["unlocked_at"], -(a["percent"] or 0)))
    unlocked = sum(a["unlocked"] for a in result) if mine is not None else None
    return {"items": result, "unlocked": unlocked, "progress_note": progress_note, "private": private}


def _player_achievements(appid, api_key, steam_id):
    """Полученные достижения: ({api-имя в нижнем регистре: время получения}, "", False) или
    (None, почему не узнали, закрыт ли профиль).

    Web API отказывает (403) в играх не с этого аккаунта — например, из семейной библиотеки, — хотя
    достижения в них ваши и видны на странице профиля. Тогда берём их оттуда: страница отдаёт XML
    без ключа, если игровая информация профиля открыта. Причину отказа Steam пишет только в теле ответа.
    """
    reason = ""
    try:
        data = fetch(STEAM_PLAYER_ACHIEVEMENTS_URL,
                     params={"key": api_key, "steamid": steam_id, "appid": appid, "l": "english"}).json()
        stats = data.get("playerstats") or {}
        if stats.get("success"):
            return {a["apiname"].casefold(): a.get("unlocktime", 0) for a in stats.get("achievements") or []
                    if a.get("achieved") and a.get("apiname")}, "", False
        reason = stats.get("error") or "Steam не прислал прогресс"
    except requests.HTTPError as e:
        try:
            reason = (e.response.json().get("playerstats") or {}).get("error") or ""
        except ValueError:
            pass
        reason = f"{e.response.status_code}" + (f" — {reason}" if reason else "")
    except (requests.RequestException, ValueError) as e:
        reason = mask_secrets(e)

    mine = _profile_achievements(appid, steam_id)
    private = "not public" in reason.casefold()
    # Web API сказал «профиль закрыт», а страница профиля вернула пустой список — это не «ничего не получено»,
    # а тоже закрытый профиль: не показываем ложное «0 из N»
    if mine is not None and not (private and not mine):
        log.info("Прогресс достижений для %s: Web API отказал (%s), взял со страницы профиля — получено %d",
                 appid, reason, len(mine))
        return mine, "", False
    log.info("Прогресс достижений для %s недоступен: Web API — %s, страница профиля тоже не отдала", appid, reason)
    if private:
        return None, ("Steam не отдаёт ваш прогресс: в настройках приватности профиля закрыта "
                      "«Игровая информация». Откройте её — и прогресс появится."), True
    return None, ("Steam не отдаёт ваш прогресс в этой игре — обычно так бывает с играми из семейной "
                  "библиотеки или не с этого аккаунта."), False


STEAM_PROFILE_ACHIEVEMENTS_URL = "https://steamcommunity.com/profiles/{steam_id}/stats/{appid}/achievements/"


def _profile_achievements(appid, steam_id):
    """Полученные достижения со страницы профиля Steam (XML). None — страница их не отдала."""
    try:
        response = fetch(STEAM_PROFILE_ACHIEVEMENTS_URL.format(steam_id=steam_id, appid=appid),
                         params={"xml": 1, "l": "english"})
    except requests.RequestException as e:
        log.info("Страница достижений профиля для %s не открылась: %s", appid, e)
        return None
    text = response.text
    if "<achievements>" not in text:
        return None  # закрытый профиль, нет игры или Steam прислал HTML вместо XML
    mine = {}
    for block in re.findall(r'<achievement closed="1">(.*?)</achievement>', text, re.DOTALL):
        name = re.search(r"<apiname>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</apiname>", block, re.DOTALL)
        when = re.search(r"<unlockTimestamp>(\d+)</unlockTimestamp>", block)
        if name:
            mine[html.unescape(name.group(1)).strip().casefold()] = int(when.group(1)) if when else 0
    return mine


SHOTS_CACHE_LIMIT = 800  # скриншоты и превью трейлеров на диске — не больше стольких файлов (~150–250 МБ)
_shots_lock = threading.Lock()


def _shot_cache_path(url):
    return os.path.join(CACHE_DIR, "shots", hashlib.sha256(url.encode("utf-8")).hexdigest()[:40] + ".img")


def _prune_shots(folder):
    """Старые скриншоты из кэша — прочь, когда их больше SHOTS_CACHE_LIMIT. Только файлы *.img в cache/shots."""
    with _shots_lock:
        try:
            files = [e for e in os.scandir(folder) if e.is_file() and e.name.endswith(".img")]
        except OSError:
            return
        if len(files) <= SHOTS_CACHE_LIMIT:
            return
        files.sort(key=lambda e: e.stat().st_mtime)
        for entry in files[:len(files) - SHOTS_CACHE_LIMIT * 9 // 10]:
            try:
                os.remove(entry.path)
            except OSError:
                pass


SHOT_MAX_WIDTH = 1920  # шире экрана скриншот не нужен даже во весь экран


def _shrink_shot(data):
    """Огромный скриншот (у магазина Microsoft бывают 4K PNG по нескольку МБ) — до 1920 px в JPG, здесь, в фоне.
    Иначе его распаковка в главном потоке подвешивала страницу игры. Обычные картинки не трогаем."""
    if not data or len(data) < 1_500_000:
        return data
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width <= SHOT_MAX_WIDTH:
                return data
            image = image.convert("RGB")
            image.thumbnail((SHOT_MAX_WIDTH, SHOT_MAX_WIDTH * 4), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            image.save(out, "JPEG", quality=90, optimize=True)
            return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return data


def fetch_image(url):
    """Картинка для карточки (скриншот, превью трейлера). None — не скачалась.
    Скачанное хранится в cache/shots: снова открыли ту же игру — картинки с диска, без скачивания (раньше каждый
    раз качались заново, и страница подтормаживала, пока шла загрузка)."""
    path = _shot_cache_path(url)
    try:
        with open(path, "rb") as f:
            data = f.read()
        if data:
            try:
                os.utime(path)  # смотрели недавно — из кэша уйдёт последним
            except OSError:
                pass
            return data
    except OSError:
        pass
    try:
        data = fetch(url).content
    except requests.RequestException as e:
        log.warning("Не удалось скачать картинку %s: %s", url, e)
        return None
    data = _shrink_shot(data)
    if data:
        folder = os.path.dirname(path)
        try:
            os.makedirs(folder, exist_ok=True)
            temp = f"{path}.{threading.get_ident()}.tmp"
            with open(temp, "wb") as f:
                f.write(data)
            os.replace(temp, path)
        except OSError as e:
            log.info("Скриншот не сохранился в кэш: %s", e)
        else:
            if random.random() < 0.05:  # проверять размер кэша не на каждой картинке
                _prune_shots(folder)
    return data


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .translate import (
    _is_russian, _to_russian, translate_to_russian
)  # noqa: E402
