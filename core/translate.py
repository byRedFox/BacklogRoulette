"""Перевод: Google и модуль на этом ПК.

Часть пакета core (раньше — один файл core.py)."""

import hashlib
import hmac
import json
import os
import re
import threading
import time
import requests

from ._base import (
    CACHE_DIR, REQUEST_TIMEOUT, fetch, load_settings, log, save_json
)

def _is_russian(text):
    cyrillic = sum(1 for c in text if "а" <= c.lower() <= "я" or c in "ёЁ")
    latin = sum(1 for c in text if c.isascii() and c.isalpha())
    return cyrillic >= latin


def translate_to_russian(text):
    """Перевод на русский как выбрано в «Настройках»: Google, а если он не ответил — модулем на этом ПК
    (или только модулем). None — не получилось, текст остаётся на языке оригинала."""
    mode = translate_mode()
    if mode == "off":
        return None
    if mode == "auto":
        started = time.monotonic()
        translated = _google_translate(text)
        if translated:
            log.info("Переведено Google: %d знаков за %.1f с", len(text), time.monotonic() - started)
            return translated
    return local_translate(text)


TRANSLATE_MODES = ("auto", "local", "off")


def translate_mode():
    mode = load_settings().get("translate_mode", "auto")
    return mode if mode in TRANSLATE_MODES else "auto"


def translation_enabled():
    """Переводить ли вообще: выключено в «Настройках» или «только на ПК» без скачанного модуля — нет."""
    mode = translate_mode()
    return mode == "auto" or (mode == "local" and local_model_info() is not None and local_engine_available())


# Бесплатные адреса Google Translate без ключа: официального бесплатного API у переводчиков нет, а этими
# пользуются многие программы. Google время от времени отказывает («слишком много запросов») — тогда
# повторяем через полторы секунды, потом пробуем второй адрес, а если молчат оба — пару минут не ждём
# Google вовсе и сразу переводим модулем на ПК.
TRANSLATE_BACKUP_URL = "https://clients5.google.com/translate_a/t"
TRANSLATE_RETRY_PAUSE = 1.5
GOOGLE_REST = 120  # секунд
_google_rest_until = 0.0
_google_first = None  # адрес Google, который ответил последним (None — основной)


def _gtx(text):
    data = fetch(TRANSLATE_URL, params={"client": "gtx", "sl": "auto", "tl": "ru", "dt": "t", "q": text}).json()
    return "".join(part[0] for part in data[0] if part and part[0]).strip()


def _google_backup(text):
    data = fetch(TRANSLATE_BACKUP_URL, params={"client": "dict-chrome-ex", "sl": "auto", "tl": "ru", "q": text}).json()
    while isinstance(data, list) and data and isinstance(data[0], list):
        data = data[0]  # [["перевод", "en"]] → ["перевод", "en"]
    return data[0].strip() if isinstance(data, list) and data and isinstance(data[0], str) else ""


def _google_translate(text):
    global _google_rest_until, _google_first
    if time.monotonic() < _google_rest_until:
        return None
    # Первым — адрес, который ответил в прошлый раз: если основной адрес Google сейчас отказывает,
    # каждое описание не ждёт его дважды
    first, second = (_google_backup, _gtx) if _google_first is _google_backup else (_gtx, _google_backup)
    errors = []
    for method, pause in ((first, 0), (first, TRANSLATE_RETRY_PAUSE), (second, 0)):
        time.sleep(pause)
        try:
            translated = method(text)
            if translated:
                if method is not _google_first:
                    log.info("Google Переводчик: отвечает %s адрес%s", "запасной" if method is _google_backup
                             else "основной", f" (до этого: {'; '.join(errors)})" if errors else "")
                    _google_first = method
                return translated
            errors.append("пустой ответ")
        except (requests.RequestException, ValueError, TypeError, IndexError, AttributeError) as e:
            errors.append(str(e).split("?", 1)[0][:160])  # в адресе ошибки — весь текст описания, в лог он не нужен
    local = local_model_info() is not None
    if local:  # есть чем подменить Google — пару минут его не ждём; нет — пусть пробует при каждом описании
        _google_rest_until = time.monotonic() + GOOGLE_REST
    log.warning("Google Переводчик не ответил (%s)%s", "; ".join(errors),
                " — перевожу модулем на этом ПК" if local else "")
    return None


# --- Перевод на этом ПК ---------------------------------------------------------
# Модель перевода с английского на русский из открытого проекта Argos Translate (лицензии MIT / CC0),
# движок — CTranslate2 от OpenNMT. Всё считается на этом ПК: текст описаний никуда не отправляется.
# Модель скачивается один раз по кнопке в «Настройках» — только с адреса, зашитого здесь, только по HTTPS,
# с проверкой размера и состава архива. Из архива берутся только файлы модели — это данные, не программы.
LOCAL_MODEL_URL = "https://argos-net.com/v1/translate-en_ru-1_9.argosmodel"
# Контрольная сумма SHA-256 файла модели — снята с файла, скачанного автором 30.10.2026 (187 МБ). Файл с другой
# суммой (подменённый, битый или выложенный заново) программа не поставит. Сменится модель — сменить и сумму
LOCAL_MODEL_SHA256 = "591d743ae103752b88ffc38785c50421320f4eff93c8967e0d3d2e14d4e27811"
LOCAL_MODEL_DIR = os.path.join(CACHE_DIR, "translate", "en_ru")
LOCAL_MODEL_MAX_BYTES = 600 * 1024 * 1024  # больше — значит, это не та модель
LOCAL_MODEL_MAX_FILES = 300
LOCAL_SENTENCE_RE = re.compile(r"(?<=[.!?…])\s+(?=[\"«“(\[A-ZА-ЯЁ0-9])")
_local_engine = {}  # загруженная модель: {"translator", "tokenizer", "prefix"}
_local_lock = threading.Lock()


def local_engine_available():
    """Есть ли в программе движок перевода (библиотеки ctranslate2 и sentencepiece). Сами библиотеки
    при этом не загружаются — это долго, а нужно только при первом переводе."""
    import importlib.util
    try:
        return all(importlib.util.find_spec(name) is not None for name in ("ctranslate2", "sentencepiece"))
    except (ImportError, ValueError):
        return False


def local_model_info():
    """Модуль перевода скачан: {"size": байт на диске, "sha256", "installed": когда}. None — не скачан."""
    if not os.path.exists(os.path.join(LOCAL_MODEL_DIR, "model", "model.bin")):
        return None
    try:
        with open(os.path.join(LOCAL_MODEL_DIR, "source.json"), encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, json.JSONDecodeError):
        info = {}
    return {"size": folder_size(LOCAL_MODEL_DIR), "sha256": info.get("sha256", ""),
            "installed": info.get("installed", 0)}


def _model_members(archive):
    """Какие файлы взять из архива модели: {путь внутри папки модуля: запись архива}. Странный архив — ValueError."""
    members = archive.infolist()
    if len(members) > LOCAL_MODEL_MAX_FILES or sum(m.file_size for m in members) > LOCAL_MODEL_MAX_BYTES * 2:
        raise ValueError("архив модели больше ожидаемого")
    wanted = {}
    for member in members:
        name = member.filename.replace("\\", "/")
        parts = [p for p in name.split("/") if p]
        if name.startswith("/") or ":" in name or ".." in parts:
            raise ValueError("в архиве модели странные пути — не распаковываю")
        if member.is_dir() or len(parts) < 2:
            continue
        inner = parts[1:]  # всё лежит в папке вида translate-en_ru-1_9/
        if len(inner) == 2 and inner[0] == "model" and re.fullmatch(r"[\w.-]+", inner[1]):
            wanted["model/" + inner[1]] = member
        elif len(inner) == 1 and inner[0] in ("sentencepiece.model", "metadata.json"):
            wanted[inner[0]] = member
    if "model/model.bin" not in wanted or "sentencepiece.model" not in wanted:
        raise ValueError("в архиве нет модели перевода — формат не тот")
    return wanted


def download_local_model(progress=None):
    """Скачать и поставить модуль перевода. progress(текст, проценты) — по ходу дела. Вызывается в фоновом потоке.
    Возвращает {"size", "sha256", "sample"} — sample: пробный перевод, которым проверено, что модуль работает."""
    import shutil
    import zipfile

    os.makedirs(os.path.dirname(LOCAL_MODEL_DIR), exist_ok=True)
    archive_path = LOCAL_MODEL_DIR + ".download"
    staging = LOCAL_MODEL_DIR + ".new"
    digest, done = hashlib.sha256(), 0
    try:
        with requests.get(LOCAL_MODEL_URL, timeout=REQUEST_TIMEOUT * 3, stream=True) as response:
            response.raise_for_status()
            if not response.url.startswith("https://"):
                raise ValueError("модель пришла не по защищённому адресу — не ставлю")
            total = int(response.headers.get("Content-Length") or 0)
            if total > LOCAL_MODEL_MAX_BYTES:
                raise ValueError("файл модели больше ожидаемого — не ставлю")
            with open(archive_path, "wb") as f:
                for chunk in response.iter_content(512 * 1024):
                    done += len(chunk)
                    if done > LOCAL_MODEL_MAX_BYTES:
                        raise ValueError("файл модели больше ожидаемого — не ставлю")
                    digest.update(chunk)
                    f.write(chunk)
                    if progress:
                        mb = f"{done / 2 ** 20:.0f}" + (f" из {total / 2 ** 20:.0f}" if total else "")
                        progress(f"Скачиваю модуль перевода… {mb} МБ", done * 90 // total if total else -1)
        sha256 = digest.hexdigest()
        if LOCAL_MODEL_SHA256 and not hmac.compare_digest(sha256, LOCAL_MODEL_SHA256):
            raise ValueError("контрольная сумма файла не совпала: он подменён или повреждён — модуль не поставлен")
        if progress:
            progress("Распаковываю модуль перевода…", 92)
        shutil.rmtree(staging, ignore_errors=True)
        with zipfile.ZipFile(archive_path) as archive:
            for inner, member in _model_members(archive).items():
                target = os.path.join(staging, *inner.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with archive.open(member) as source, open(target, "wb") as out:
                    shutil.copyfileobj(source, out, 1024 * 1024)
        save_json(os.path.join(staging, "source.json"),
                  {"url": LOCAL_MODEL_URL, "sha256": sha256, "bytes": done, "installed": time.time()})
        _unload_local_engine()
        shutil.rmtree(LOCAL_MODEL_DIR, ignore_errors=True)
        os.replace(staging, LOCAL_MODEL_DIR)
    finally:
        if os.path.exists(archive_path):
            os.remove(archive_path)
        shutil.rmtree(staging, ignore_errors=True)
    log.info("Модуль перевода скачан: %s, %.0f МБ, SHA-256 %s%s", LOCAL_MODEL_URL, done / 2 ** 20, sha256,
             " — совпала с зашитой в программу" if LOCAL_MODEL_SHA256
             else " (сумма ещё не зашита в программу — пришлите эту строку автору)")
    if progress:
        progress("Проверяю перевод…", 96)
    sample = local_translate("The adventure begins. Explore the world and save your friends.")
    if not sample or not _is_russian(sample):
        raise ValueError("модуль скачан, но перевести пробную фразу не смог — подробности в логе")
    log.info("Модуль перевода работает: «%s»", sample)
    return {"size": folder_size(LOCAL_MODEL_DIR), "sha256": sha256, "sample": sample}


def remove_local_model():
    import shutil

    _unload_local_engine()
    shutil.rmtree(LOCAL_MODEL_DIR)
    log.info("Модуль перевода удалён")


def _unload_local_engine():
    with _local_lock:
        translator = _local_engine.pop("translator", None)
        _local_engine.clear()
    if translator is not None:
        try:
            translator.unload_model()  # иначе Windows не даст удалить файл модели
        except (AttributeError, RuntimeError):
            pass


def _load_local_engine():
    with _local_lock:
        if _local_engine:
            return _local_engine
        import ctranslate2
        import sentencepiece

        started = time.monotonic()
        threads = max(1, min(4, (os.cpu_count() or 2) - 1))
        translator = ctranslate2.Translator(os.path.join(LOCAL_MODEL_DIR, "model"), device="cpu",
                                            inter_threads=1, intra_threads=threads)
        tokenizer = sentencepiece.SentencePieceProcessor(
            model_file=os.path.join(LOCAL_MODEL_DIR, "sentencepiece.model"))
        try:
            with open(os.path.join(LOCAL_MODEL_DIR, "metadata.json"), encoding="utf-8") as f:
                prefix = (json.load(f) or {}).get("target_prefix") or ""
        except (OSError, json.JSONDecodeError, AttributeError):
            prefix = ""
        _local_engine.update(translator=translator, tokenizer=tokenizer, prefix=prefix)
        log.info("Модуль перевода загружен за %.1f с (потоков: %d)", time.monotonic() - started, threads)
        return _local_engine


def local_translate(text):
    """Перевод с английского на русский модулем на этом ПК. None — модуль не скачан или не справился."""
    if not text.strip() or local_model_info() is None or not local_engine_available():
        return None
    started = time.monotonic()
    try:
        engine = _load_local_engine()
        translator, tokenizer, prefix = engine["translator"], engine["tokenizer"], engine["prefix"]
        lines = []
        for paragraph in text.split("\n"):
            sentences = [s for s in LOCAL_SENTENCE_RE.split(paragraph.strip()) if s.strip()]
            if not sentences:
                lines.append("")
                continue
            batch = [tokenizer.encode(sentence, out_type=str) for sentence in sentences]
            results = translator.translate_batch(
                batch, beam_size=2, max_batch_size=16, replace_unknowns=True, length_penalty=0.2,
                max_decoding_length=300, target_prefix=[[prefix]] * len(batch) if prefix else None)
            words = []
            for result in results:
                tokens = list(result.hypotheses[0])
                if prefix and tokens and tokens[0] == prefix:
                    tokens = tokens[1:]
                words.append(tokenizer.decode(tokens))
            lines.append(" ".join(words))
    except Exception as e:  # noqa: BLE001 — движок на C++ бросает разное; без перевода программа работает
        log.warning("Модуль перевода не справился: %s", e)
        return None
    translated = "\n".join(lines).strip()
    log.info("Переведено на этом ПК: %d знаков за %.1f с", len(text), time.monotonic() - started)
    return translated or None


TRANSLATE_CHUNK = 1500  # символов за один запрос: длинный адрес переводчик не принимает


def translate_long(text):
    """Перевод длинного текста по абзацам, кусками. None — хотя бы один кусок не перевёлся."""
    chunks, current = [], ""
    for paragraph in text.split("\n"):
        while len(paragraph) > TRANSLATE_CHUNK:  # огромный абзац — режем по длине
            chunks.append(paragraph[:TRANSLATE_CHUNK])
            paragraph = paragraph[TRANSLATE_CHUNK:]
        if current and len(current) + len(paragraph) + 1 > TRANSLATE_CHUNK:
            chunks.append(current)
            current = paragraph
        else:
            current = f"{current}\n{paragraph}" if current else paragraph
    if current:
        chunks.append(current)
    parts = []
    for chunk in chunks:
        if not chunk.strip():
            parts.append(chunk)
            continue
        translated = translate_to_russian(chunk)
        if translated is None:
            return None
        parts.append(translated)
    return "\n".join(parts)


def _to_russian(text):
    """(текст, переведён ли). Русский текст и неудачный перевод возвращаются как есть."""
    if not text or _is_russian(text):
        return text, False
    translated = translate_long(text)
    return (translated, True) if translated else (text, False)


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .details import (
    TRANSLATE_URL
)  # noqa: E402
from .soundtracks import (
    folder_size
)  # noqa: E402
