"""Заметки и Скриншоты: файлы заметок.

Часть пакета core (раньше — один файл core.py)."""

import hashlib
import json
import os
import re
import secrets
import time

from ._base import (
    BASE_DIR, OWN_KINDS, clean_name, log, save_json
)

# --- Заметки и Скриншоты ------------------------------------------------------
# У каждой игры — своя заметка: общий текст об игре и записи по сессиям, у каждой своя дата. Хранятся только
# на этом ПК, в папке notes рядом с программой (в репозиторий она не попадает), по файлу на игру — сбой при записи
# заденет не больше одной заметки. Текст — Markdown: его легко перенести в обзор или статью. У записи есть
# список картинок — снимки экрана из портов и дисковых игр (папка screenshots, см. ниже).
NOTES_DIR = os.path.join(BASE_DIR, "notes")
NOTES_VERSION = 1
NOTE_KINDS = OWN_KINDS
_NOTE_ID_RE = re.compile(r"[0-9a-f]{1,32}")
_NOTE_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
MONTHS_GENITIVE = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
                   "октября", "ноября", "декабря")


def note_keys(game):
    """Имя файла заметки игры (без .json) и прежнее имя, откуда её перенести, или None. Порт и дисковая игра —
    по своему номеру в списке (переименование заметку не теряет), игра Steam — по номеру в Steam, а пока его нет —
    по названию. Связали игру со Steam — заметка, записанная под названием, переезжает под номер."""
    by_name = "name-" + hashlib.sha1(clean_name(game["name"]).casefold().encode("utf-8")).hexdigest()[:16]
    if is_port(game):
        port_id, kind = str(game.get("id") or ""), game.get("kind")
        if _NOTE_ID_RE.fullmatch(port_id) and kind in NOTE_KINDS:
            return f"{kind}-{port_id}", None
        return by_name, None
    appid = game.get("appid")
    if isinstance(appid, int) and appid > 0:
        return f"steam-{appid}", by_name
    return by_name, None


def _note_path(key):
    return os.path.join(NOTES_DIR, key + ".json")


def empty_note(game):
    return {"version": NOTES_VERSION, "game": game["name"], "text": "", "sessions": [], "updated": 0}


def new_session():
    """Новая запись по сессии — с сегодняшней датой."""
    return {"id": secrets.token_hex(6), "date": time.strftime("%Y-%m-%d"), "created": int(time.time()),
            "text": "", "images": []}


def _clean_note(data, game):
    note = empty_note(game)
    if not isinstance(data, dict):
        return note
    note["text"] = str(data.get("text") or "")
    updated = data.get("updated")
    note["updated"] = updated if isinstance(updated, int) else 0
    for item in data.get("sessions") or []:
        if not isinstance(item, dict):
            continue
        date = str(item.get("date") or "")
        created = item.get("created")
        # Снимок удалили из папки screenshots сами, без программы, — в заметке его больше нет: без заглушки.
        # Сколько таких — в note["missing"], load_note перезапишет заметку уже без них
        images = [p for p in item.get("images") or [] if isinstance(p, str)]
        kept = [p for p in images if _screenshot_exists(p)]
        note["missing"] = note.get("missing", 0) + len(images) - len(kept)
        note["sessions"].append({
            "id": str(item.get("id") or secrets.token_hex(6))[:32],
            "date": date if _NOTE_DATE_RE.fullmatch(date) else time.strftime("%Y-%m-%d"),
            "created": created if isinstance(created, int) else 0,
            "text": str(item.get("text") or ""),
            "images": kept,
        })
    return note


def _screenshot_exists(image):
    """Файл снимка из заметки на месте: PNG внутри папки screenshots (см. screenshot_file) и есть на диске."""
    path = screenshot_file(image)
    return bool(path) and os.path.isfile(path)


def _read_note(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _drop_missing_screenshots(game, note):
    """Снимки, удалённые из папки screenshots без программы, уже убраны из note — перезаписать файл заметки без них,
    чтобы программа больше не искала эти файлы. В журнал — только сколько их было."""
    missing = note.pop("missing", 0)
    if not missing:
        return note
    log.info("Заметка «%s»: снимков нет в папке screenshots — убраны из заметки: %d", game["name"], missing)
    try:
        save_note(game, note)
    except OSError as e:
        log.warning("Заметку «%s» не перезаписать без удалённых снимков: %s", game["name"], e)
    # Запись, где были только эти снимки, без текста, тоже пустая — save_note её не сохранил, убираем и здесь
    note["sessions"] = [s for s in note["sessions"] if s["text"].strip() or s["images"]]
    return note


def load_note(game):
    """Заметка игры: {"text", "sessions": [{"id", "date", "created", "text", "images"}], …}. Нет её — пустая.
    Файл повреждён — он откладывается в сторону (…json.<время>.broken), заметка начинается заново, а в ответе
    "broken" — имя отложенного файла, чтобы сказать об этом пользователю."""
    key, old = note_keys(game)
    path = _note_path(key)
    if old and not os.path.exists(path) and os.path.exists(_note_path(old)):
        try:
            os.replace(_note_path(old), path)
            log.info("Заметка «%s» перенесена: игра связана со Steam", game["name"])
        except OSError as e:
            log.warning("Заметку «%s» не перенести под номер Steam: %s", game["name"], e)
            path = _note_path(old)
    try:
        note = _clean_note(_read_note(path), game)
    except FileNotFoundError:
        return empty_note(game)
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
        broken = f"{path}.{int(time.time())}.broken"
        try:
            os.replace(path, broken)
        except OSError:
            broken = path
        log.warning("Заметка «%s» повреждена (%s) — файл отложен как %s", game["name"], e, os.path.basename(broken))
        return dict(empty_note(game), broken=os.path.basename(broken))
    return _drop_missing_screenshots(game, note)


def save_note(game, note):
    """Сохранить заметку. Пустые записи не сохраняются; совсем пустая заметка — файл удаляется."""
    key, _ = note_keys(game)
    path = _note_path(key)
    sessions = [dict(s) for s in note.get("sessions") or [] if s.get("text", "").strip() or s.get("images")]
    if not note.get("text", "").strip() and not sessions:
        if os.path.exists(path):
            os.remove(path)
        return
    os.makedirs(NOTES_DIR, exist_ok=True)
    save_json(path, {"version": NOTES_VERSION, "game": game["name"], "text": note.get("text", ""),
                     "sessions": sessions, "updated": int(time.time())})


def note_count(game):
    """Сколько в заметке игры непустых частей: общий текст и записи. Только читает — повреждённый файл не трогает."""
    key, old = note_keys(game)
    for path in (_note_path(key), _note_path(old) if old else None):
        if path and os.path.exists(path):
            try:
                note = _clean_note(_read_note(path), game)
            except (json.JSONDecodeError, UnicodeDecodeError, OSError):
                return 0
            return bool(note["text"].strip()) + sum(bool(s["text"].strip() or s["images"]) for s in note["sessions"])
    return 0


def russian_date(date):
    """«2026-11-03» → «3 ноября 2026»."""
    try:
        year, month, day = (int(part) for part in date.split("-"))
        return f"{day} {MONTHS_GENITIVE[month - 1]} {year}"
    except (ValueError, IndexError, AttributeError):
        return str(date)


def note_markdown(game, note):
    """Заметка целиком одним текстом Markdown — для экспорта в .md: общий текст, потом записи, новые сверху."""
    parts = [f"# {game['name']}"]
    if note.get("text", "").strip():
        parts.append("## Об игре\n\n" + note["text"].strip())
    sessions = [s for s in note.get("sessions") or [] if s.get("text", "").strip() or s.get("images")]
    if sessions:
        parts.append("## Записи по сессиям")
        for session in sorted(sessions, key=lambda s: (s["date"], s["created"]), reverse=True):
            part = f"### {russian_date(session['date'])}"
            if session.get("text", "").strip():
                part += "\n\n" + session["text"].strip()
            # Снимки — ссылками на файлы в папке screenshots: .md откроется с картинками в любом редакторе
            shots = [screenshot_file(image) for image in session.get("images") or []]
            shots = [path for path in shots if path and os.path.exists(path)]
            if shots:
                import pathlib
                part += "\n\n" + "\n".join(f"![Снимок {i}]({pathlib.Path(path).as_uri()})"
                                           for i, path in enumerate(shots, 1))
            parts.append(part)
    return "\n\n".join(parts) + "\n"


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .ports import (
    is_port
)  # noqa: E402
from .screenshots import (
    screenshot_file
)  # noqa: E402
