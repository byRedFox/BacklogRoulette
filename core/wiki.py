"""Описание дисковой игры из Википедии.

Часть пакета core (раньше — один файл core.py)."""

import math
import re
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
import requests

from ._base import (
    REQUEST_TIMEOUT, ServiceBusy, log
)

# --- Описание дисковой игры из Википедии ---------------------------------------
# Если игры нет в магазине Steam (или её не связали с ним), описание берётся из Википедии: начало статьи об игре,
# обычным текстом — без разметки, картинок и ссылок. Сначала русская Википедия, потом английская (её текст
# переводится, как описания с GitHub). Только чтение открытого API по HTTPS, без входа. Статья подходит, только
# если её название похоже на название игры и в начале сказано, что это игра, — иначе лучше без описания,
# чем с описанием одноимённого фильма.
WIKI_API_URL = "https://{lang}.wikipedia.org/w/api.php"
WIKI_HEADERS = {"User-Agent": "BacklogRoulette (https://github.com/byRedFox/BacklogRoulette)"}
WIKI_QUERY = {"ru": "{name} компьютерная игра", "en": "{name} video game"}
WIKI_GAME_RE = {
    "ru": re.compile(r"видеоигр|компьютерн\w*\s+(\w+\s+)?игр|игр\w*\s+в\s+жанре|—\s+[^.]{0,80}\bигра\b", re.IGNORECASE),
    "en": re.compile(r"video ?game|computer game|\bis an? [^.]{0,100}\bgame\b", re.IGNORECASE),
}
WIKI_TEXT_MAX = 2500
WIKI_ROMAN = {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"}


def _wiki_words(text):
    return {w for w in re.split(r"[^0-9a-zа-яё]+", (text or "").casefold()) if w}


def _wiki_numbers(words):
    """Номера частей среди слов: числа до 30 и римские I–X. Годы (1993, 2005) и «007» (это имя, не номер
    части: «James Bond 007: Blood Stone») номером не считаются."""
    return {w for w in words if (w.isdigit() and not w.startswith("0") and int(w) <= 30) or w in WIKI_ROMAN}


def _wiki_title_fits(name_words, title):
    """Статья про эту игру, а не про соседнюю часть: почти все слова названия есть в названии статьи, номер части
    тот же («Silent Hill 4» — не «Silent Hill», «Battle for Middle-earth I» — не «…II»), а год в скобках
    («The Punisher (игра, 2005)») совпадает, если он есть в названии игры."""
    main = re.sub(r"\([^)]*\)", " ", title)  # «(игра, 1993)», «(video game)» — пояснение, не название
    title_words, main_words = _wiki_words(title), _wiki_words(main)
    if len(name_words & title_words) < max(1, math.ceil(len(name_words) * 0.75)):
        return False
    if _wiki_numbers(name_words) - title_words - {"1", "i"} or _wiki_numbers(main_words) - name_words:
        return False  # у первой части номера в названии статьи обычно нет: «Battle for Middle-earth I»
    years = {w for w in name_words if re.fullmatch(r"(19|20)\d\d", w)}
    return not years or bool(years & title_words)


def fetch_wiki_summary(name):
    """Начало статьи об игре в Википедии: {"title", "text", "url", "lang"} или None — статьи об игре нет.
    Википедия не ответила — ServiceBusy. Вызывается в фоновом потоке."""
    words = _wiki_words(name)
    if not words:
        return None
    for lang in ("ru", "en"):
        params = {"action": "query", "format": "json", "formatversion": 2, "redirects": 1,
                  "generator": "search", "gsrsearch": WIKI_QUERY[lang].format(name=name), "gsrlimit": 5,
                  "gsrnamespace": 0, "prop": "extracts|info|pageprops", "exintro": 1, "explaintext": 1,
                  "exlimit": 5, "inprop": "url", "ppprop": "disambiguation"}
        try:
            response = requests.get(WIKI_API_URL.format(lang=lang), params=params, headers=WIKI_HEADERS,
                                    timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
            pages = ((response.json() or {}).get("query") or {}).get("pages") or []
        except (requests.RequestException, ValueError, AttributeError) as e:
            raise ServiceBusy(f"Википедия не ответила: {str(e).split('?', 1)[0][:160]}") from None
        for page in sorted((p for p in pages if isinstance(p, dict)), key=lambda p: p.get("index") or 99):
            title, text = str(page.get("title") or ""), str(page.get("extract") or "").strip()
            if not text or "disambiguation" in (page.get("pageprops") or {}):
                continue
            if not _wiki_title_fits(words, title) or not WIKI_GAME_RE[lang].search(text[:600]):
                continue
            if len(text) > WIKI_TEXT_MAX:  # обрезаем по концу предложения
                cut = text.rfind(". ", 0, WIKI_TEXT_MAX)
                text = text[:cut + 1] if cut > 0 else text[:WIKI_TEXT_MAX] + "…"
            url = str(page.get("fullurl") or "")
            if not url.startswith(f"https://{lang}.wikipedia.org/"):
                url = f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
            log.info("Википедия (%s): «%s» → статья «%s»", lang, name, title)
            return {"title": title, "text": re.sub(r"\n{3,}", "\n\n", text), "url": url, "lang": lang}
    log.info("Википедия: статьи об игре «%s» не нашлось", name)
    return None
