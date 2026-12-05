"""Обложки: поиск, скачивание, проверка «собрана из шапки», выбор вручную.

Часть пакета core (раньше — один файл core.py)."""

import io
import json
import os
import threading
import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from ._base import (
    BASE_DIR, COVERS_DIR, COVER_SIZE, IMAGE_EXTENSIONS, NOT_FOUND_FILE, STEAMGRIDDB_API_URL, STEAM_COVER_URL,
    clean_name, fetch, log, mask_secrets, save_json
)

# --- Обложки ----------------------------------------------------------------
def find_cover(name):
    base = clean_name(name)
    for ext in IMAGE_EXTENSIONS:
        path = os.path.join(COVERS_DIR, base + ext)
        if os.path.exists(path):
            return path
    return None


def clear_covers():
    """Удаляет все скачанные и свои обложки. Возвращает, сколько файлов удалено."""
    removed = 0
    if os.path.isdir(COVERS_DIR):
        for file_name in os.listdir(COVERS_DIR):
            if os.path.splitext(file_name)[1].lower() in IMAGE_EXTENSIONS:
                os.remove(os.path.join(COVERS_DIR, file_name))
                removed += 1
    save_not_found(set())
    forget_cover_checks(keep_custom=False)
    return removed


NOT_FOUND_VERSION = 2  # 2: ищем и по настоящим адресам картинок Steam — прежний список ненайденных забываем


def load_not_found():
    try:
        with open(NOT_FOUND_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("version") == NOT_FOUND_VERSION:
            return set(data.get("names") or [])
    except (FileNotFoundError, json.JSONDecodeError, TypeError):
        pass
    return set()


def save_not_found(names):
    save_json(NOT_FOUND_FILE, {"version": NOT_FOUND_VERSION, "names": sorted(names)})


def delete_cover(name):
    base = clean_name(name)
    for ext in IMAGE_EXTENSIONS:
        path = os.path.join(COVERS_DIR, base + ext)
        if os.path.exists(path):
            os.remove(path)


def save_cover_bytes(name, content):
    image = Image.open(io.BytesIO(content)).convert("RGB")
    image = image.resize(COVER_SIZE, Image.Resampling.LANCZOS)
    os.makedirs(COVERS_DIR, exist_ok=True)
    delete_cover(name)  # иначе старая .png найдётся раньше новой .jpg
    path = os.path.join(COVERS_DIR, clean_name(name) + ".jpg")
    image.save(path, quality=92)
    return path


def download_from_steamgriddb(game, api_key):
    """Вертикальная обложка игры из SteamGridDB (байты) или None. Игру ищем по номеру в Steam, иначе по названию."""
    headers = {"Authorization": f"Bearer {api_key}"}
    game_id = _griddb_game_id(game, api_key)
    if not game_id:
        return None

    grids_url = f"{STEAMGRIDDB_API_URL}/grids/game/{game_id}"
    # Сначала просим вертикальные обложки 600x900, затем любые
    grids = fetch(grids_url, headers=headers, params={"dimensions": "600x900"}).json().get("data", [])
    if not grids:
        grids = fetch(grids_url, headers=headers).json().get("data", [])
    if not grids:
        return None
    return fetch(grids[0]["url"]).content


def cover_detail(image):
    """Сколько мелких деталей в верхней четверти, в середине и в нижней четверти обложки: (верх, середина, низ)."""
    edges = image.convert("L").resize((60, 90)).filter(ImageFilter.FIND_EDGES)

    def detail(top, bottom):
        values = list(edges.crop((2, top, 58, bottom)).getdata())  # у самых краёв FIND_EDGES даёт ложные линии
        return sum(values) / len(values)

    return detail(2, 22), detail(36, 54), detail(68, 88)


# Пороги для looks_generated. Steam собирает обложку тремя способами:
# 1) шапка по центру, сверху и снизу размытое продолжение — верх и низ гладкие, середина детальная
#    (Final Fantasy IV: верх 0.1, середина 48.8, низ 0.0);
# 2) шапка вверху, ниже — её размытое продолжение: верх детальный, середина уже наполовину размыта, низ совсем
#    гладкий (Back to the Future Ep 2–5: верх ≈20, середина ≈15, низ ≈1.5; Beyond Good & Evil: 13.7 / 5.9 / 1.2;
#    F.E.A.R.: 13.7 / 18.4 / 1.3; Singularity: 6.0 / 7.9 / 1.1; Murdered: Soul Suspect: 6.8 / 7.6 / 1.3).
#    У настоящих обложек с тёмным низом середина детальнее верха в разы (Borderlands 4: 5.6 / 73.0 / 0.3,
#    Watch_Dogs: 6.8 / 27.7 / 1.6) — их второе правило не трогает;
# 3) шапка внизу, выше — гладкая заливка: верх пустой, середина и низ детальные, низ заметно спокойнее середины
#    (Alone in the Dark: 0.0 / 36.5 / 7.1; Dino Crisis: 0.4 / 44.3 / 14.1).
GENERATED_EDGE_MAX = 5  # способ 1: верх и низ — размытое продолжение шапки, деталей почти нет
GENERATED_MIDDLE_MIN = 3.5
GENERATED_RATIO = 3  # середина хотя бы втрое детальнее верха и низа
GENERATED_TOP_BOTTOM_MAX = 2.5  # способ 2: низ гладкий…
GENERATED_TOP_MIN = 5  # …верх детальный…
GENERATED_TOP_MIDDLE = 1.4  # …и середина детальнее верха не больше чем на 40 %
GENERATED_EMPTY_TOP = 1  # способ 3: верх почти пустой…
GENERATED_BOTTOM_RATIO = 3  # …а середина хотя бы втрое детальнее низа


def looks_generated(image):
    """Обложку собрал сам Steam из горизонтальной шапки игры: шапка по центру, вверху или внизу, а остальное —
    её размытое продолжение или заливка. Так Steam делает обложки старым играм, у которых настоящей вертикальной
    нет. Узнаём их по гладкой (без мелких деталей) верхней и нижней четверти при обычной середине, по гладкому
    низу при детальном верхе — или по пустому верху при детальной середине."""
    top, middle, bottom = cover_detail(image)
    edge = max(top, bottom)
    if edge < GENERATED_EDGE_MAX and middle >= max(GENERATED_MIDDLE_MIN, edge * GENERATED_RATIO):
        return True
    if bottom < GENERATED_TOP_BOTTOM_MAX and top >= GENERATED_TOP_MIN and middle <= top * GENERATED_TOP_MIDDLE:
        return True
    return (top < GENERATED_EMPTY_TOP and middle >= GENERATED_MIDDLE_MIN
            and middle >= bottom * GENERATED_BOTTOM_RATIO)


def _content_generated(content):
    try:
        with Image.open(io.BytesIO(content)) as image:
            return looks_generated(image)
    except (OSError, ValueError):
        return False


def download_cover(game, steamgriddb_key):
    """Возвращает (путь к обложке или None, список ошибок)."""
    errors = []

    # 1. Официальная обложка Steam — не требует ключа, нужен только appid. Сначала по старому адресу,
    # а у новых игр (и демоверсий) — по настоящему адресу из магазина
    steam_content = None
    if game.get("appid"):
        try:
            steam_content = fetch(STEAM_COVER_URL.format(appid=game["appid"])).content
        except requests.RequestException as e:
            errors.append(f"Steam: {e}")
            steam_content = _steam_asset(game["appid"], "cover")
    # Обложку собрал Steam из шапки — с ключом сначала ищем настоящую в SteamGridDB
    if steam_content and not (steamgriddb_key and _content_generated(steam_content)):
        try:
            return save_cover_bytes(game["name"], steam_content), errors
        except OSError as e:
            errors.append(f"Steam: {e}")
            steam_content = None

    # 2. SteamGridDB
    if not steamgriddb_key:
        errors.append("SteamGridDB: не задан API-ключ")
        return None, errors
    try:
        content = download_from_steamgriddb(game, steamgriddb_key)
        if content:
            return save_cover_bytes(game["name"], content), errors
        errors.append("SteamGridDB: игра не найдена")
    except (requests.RequestException, OSError, ValueError, KeyError) as e:
        errors.append(f"SteamGridDB: {mask_secrets(e)}")
    if steam_content:  # в SteamGridDB ничего — остаётся обложка, собранная Steam
        try:
            return save_cover_bytes(game["name"], steam_content), errors
        except OSError as e:
            errors.append(f"Steam: {e}")
    return None, errors


# Обложки, скачанные раньше: какие уже проверены на «собрана Steam из шапки» и какие выбраны вручную
# (их программа не заменяет никогда). После смены ключа SteamGridDB проверка начинается заново.
COVER_CHECKS_FILE = os.path.join(BASE_DIR, "covers_checked.json")
COVER_CHECKS_VERSION = 4  # 4: мягче пороги и шапка внизу — все проверяются заново (выбранные вручную — нет)
_cover_checks_lock = threading.Lock()


def _load_cover_checks():
    try:
        with open(COVER_CHECKS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            fresh = data.get("version") == COVER_CHECKS_VERSION
            return {"checked": set(data.get("checked") or []) if fresh else set(),
                    "custom": set(data.get("custom") or [])}
    except (FileNotFoundError, json.JSONDecodeError, TypeError):
        pass
    return {"checked": set(), "custom": set()}


def _save_cover_checks(checks):
    save_json(COVER_CHECKS_FILE, {"version": COVER_CHECKS_VERSION, "checked": sorted(checks["checked"]),
                                  "custom": sorted(checks["custom"])})


def mark_custom_cover(name):
    """Обложку выбрали вручную — её программа больше не трогает."""
    with _cover_checks_lock:
        checks = _load_cover_checks()
        checks["custom"].add(clean_name(name))
        _save_cover_checks(checks)


def forget_cover_checks(keep_custom=True):
    """Ключ SteamGridDB сменился — собранные Steam обложки проверяем заново (выбранные вручную — нет)."""
    with _cover_checks_lock:
        checks = _load_cover_checks()
        _save_cover_checks({"checked": set(), "custom": checks["custom"] if keep_custom else set()})


def upgrade_generated_covers(games, api_key, on_replaced=None):
    """Уже скачанные обложки, которые Steam собрал из шапки, — заменить настоящими из SteamGridDB.

    Каждая обложка проверяется один раз (список — в covers_checked.json). on_replaced(название) — обложка
    заменена. Вызывается в фоновом потоке. Возвращает, сколько заменено.
    """
    if not api_key:
        return 0
    with _cover_checks_lock:
        checks = _load_cover_checks()
    found, missing, replaced, failed, checked = 0, [], 0, 0, 0
    near = []  # не прошли проверку, но ближе всех к порогу — в лог, чтобы было видно, как работает проверка
    try:
        for game in games:
            name = clean_name(game["name"])
            if name in checks["checked"] or name in checks["custom"]:
                continue
            path = find_cover(name)
            if not path:
                continue
            checks["checked"].add(name)
            checked += 1
            try:
                with Image.open(path) as image:
                    top, middle, bottom = cover_detail(image)
                    generated = looks_generated(image)
            except (OSError, ValueError):
                continue
            if not generated:
                near.append((middle / max(top, bottom, 0.5), name, top, middle, bottom))
                continue
            found += 1
            try:
                content = download_from_steamgriddb(game, api_key)
            except (requests.RequestException, ValueError, KeyError) as e:
                log.warning("Обложка «%s» из SteamGridDB не скачалась: %s", name, mask_secrets(e))
                checks["checked"].discard(name)  # нет связи — попробуем при следующем запуске
                failed += 1
                continue
            if not content:
                missing.append(name)
                continue
            save_cover_bytes(name, content)
            replaced += 1
            log.info("Обложка «%s» была собрана Steam из шапки (верх %.1f, середина %.1f, низ %.1f) — "
                     "заменена из SteamGridDB", name, top, middle, bottom)
            if on_replaced:
                on_replaced(game["name"])
    finally:
        with _cover_checks_lock:
            custom = _load_cover_checks()["custom"]  # пока мы работали, обложку могли выбрать вручную
            _save_cover_checks({"checked": checks["checked"], "custom": custom | checks["custom"]})
    if checked:
        near.sort(reverse=True)
        log.info("Обложки, собранные Steam из шапки игры: проверено %d, похожих %d, заменено из SteamGridDB %d, "
                 "не скачалось %d, в SteamGridDB нет: %s. Ближе всех к порогу, но не заменены: %s", checked, found,
                 replaced, failed, (", ".join(missing[:30]) + (" …" if len(missing) > 30 else "")) or "—",
                 "; ".join(f"«{n}» (верх {t:.1f}, середина {m:.1f}, низ {b:.1f})" for _, n, t, m, b in near[:8])
                 or "—")
    return replaced


GRIDDB_RETRY_PAUSE = 3  # секунд: SteamGridDB порой минуту отвечает пустыми страницами, потом снова работает


def cover_from_griddb(game, api_key):
    """Заменить обложку игры вертикальной из SteamGridDB — по просьбе пользователя. Каждое нажатие — следующий
    вариант 600×900 (next_griddb_art). {"path", "index", "count"} или None — там нет. Такую обложку программа
    потом не трогает, как и выбранную вручную. Сайт не ответил и со второго раза — ServiceBusy."""
    name = clean_name(game["name"])
    old = find_cover(name)
    if old:
        # Цифры проверки «собрана Steam из шапки» для старой обложки — по ним подстраивается порог
        try:
            with Image.open(old) as image:
                top, middle, bottom = cover_detail(image)
                generated = looks_generated(image)
            log.info("Обложка «%s» до замены: верх %.1f, середина %.1f, низ %.1f — %s", name, top, middle, bottom,
                     "похожа на собранную Steam" if generated else "проверка не сочла её собранной Steam")
        except (OSError, ValueError):
            pass
    return next_griddb_art(game, "cover", api_key)


def cover_snapshot(game):
    """Обложка игры как есть — чтобы окно «Обложка из SteamGridDB» по «Отмене» вернуло всё как было: сам файл,
    отметку «выбрана вручную» и какой вариант SteamGridDB был показан. Файл обложки — до 300×450, это десятки КБ."""
    name = clean_name(game["name"])
    path = find_cover(name)
    content = None
    if path:
        try:
            with open(path, "rb") as f:
                content = f.read()
        except OSError as e:
            log.warning("Обложку «%s» не прочитать (вернуть её по «Отмене» не выйдет): %s", name, e)
            path = None
    with _cover_checks_lock:
        custom = name in _load_cover_checks()["custom"]
    key = _variant_key(game, "cover")
    with _griddb_variants_lock:
        variant = _load_griddb_variants().get(key)
    return {"name": name, "ext": os.path.splitext(path)[1] if path else "", "content": content, "custom": custom,
            "key": key, "variant": variant}


def restore_cover(snapshot):
    """Вернуть обложку из cover_snapshot. Не записалась — OSError."""
    name = snapshot["name"]
    delete_cover(name)
    if snapshot["content"] is not None and snapshot["ext"] in IMAGE_EXTENSIONS:
        os.makedirs(COVERS_DIR, exist_ok=True)
        path = os.path.join(COVERS_DIR, name + snapshot["ext"])
        tmp_path = path + ".tmp"
        with open(tmp_path, "wb") as f:
            f.write(snapshot["content"])
        os.replace(tmp_path, path)
    with _cover_checks_lock:
        checks = _load_cover_checks()
        if snapshot["custom"]:
            checks["custom"].add(name)
        else:
            checks["custom"].discard(name)
        _save_cover_checks(checks)
    with _griddb_variants_lock:
        data = _load_griddb_variants()
        if snapshot["variant"] is None:
            data.pop(snapshot["key"], None)
        else:
            data[snapshot["key"]] = snapshot["variant"]
        try:
            save_json(GRIDDB_VARIANTS_FILE, data)
        except OSError:
            log.exception("Не удалось вернуть запомненный вариант обложки SteamGridDB")
    log.info("Обложка «%s»: выбор из SteamGridDB отменён — %s", name,
             "возвращена прежняя" if snapshot["content"] is not None else "прежней не было, убрана")


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .artwork import (
    GRIDDB_VARIANTS_FILE, _griddb_game_id, _griddb_variants_lock, _load_griddb_variants, _variant_key,
    next_griddb_art
)  # noqa: E402
from .soundtracks import (
    _steam_asset
)  # noqa: E402
