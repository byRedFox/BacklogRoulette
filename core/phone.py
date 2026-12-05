"""Экспорт для телефона (формат не менять: его читает Android-версия).

Часть пакета core (раньше — один файл core.py)."""

import json
import os
import time

from ._base import (
    GAMES_FILE, load_settings, log, save_json
)

# --- Экспорт для телефона -----------------------------------------------------------
# Один файл JSON для Backlog Roulette на Android: игры, порты и дисковые игры, коллекции, кто убран из рулетки
# и что она крутит, жанры, годы и оценки для фильтров. Без ключей, SteamID, путей к папкам и файлам запуска
# (в путях бывает имя пользователя Windows) — только названия, номера и ссылки на GitHub. Файлы программы
# только читаются: повреждённый не откладывается в сторону, а просто пропускается.
PHONE_EXPORT_FORMAT = "backlog-roulette-export"
PHONE_EXPORT_VERSION = 1
# Игр для эмуляторов и XBOX приложение на телефоне пока не знает — в файл они (и ссылки на них) не попадают
PHONE_KINDS = ("steam", "port", "disc")


def _phone_ref(ref):
    return CollectionLibrary._valid_ref(ref) and ref["kind"] in PHONE_KINDS


def _read_json_file(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def _plain_int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _export_port(port, kind):
    item = {"id": str(port["id"]), "name": str(port["name"]), "kind": kind,
            "appid": _plain_int(port.get("appid")), "added": _plain_int(port.get("added"))}
    if kind == "port":
        latest = port.get("latest") if isinstance(port.get("latest"), dict) else {}
        about = port.get("about") if isinstance(port.get("about"), dict) else {}
        item.update(repo=parse_github_repo(port.get("repo") or "") or "",
                    installed_tag=str(port.get("installed_tag") or ""),
                    latest={"tag": str(latest.get("tag") or ""), "url": str(latest.get("url") or ""),
                            "published": str(latest.get("published") or "")} if latest.get("tag") else None,
                    description=str(about.get("description") or "")[:500])
    return item


def phone_export(app_version=""):
    """Всё для телефона одним словарём (формат — в начале раздела)."""
    games = [{"name": str(g["name"]), "appid": _plain_int(g.get("appid"))}
             for g in _read_json_file(GAMES_FILE, []) if isinstance(g, dict) and g.get("name")]
    ports = [_export_port(p, kind) for path, kind in ((PORTS_FILE, "port"), (DISCS_FILE, "disc"))
             for p in _read_json_file(path, []) if isinstance(p, dict) and p.get("id") and p.get("name")]
    collections = []
    for item in _read_json_file(COLLECTIONS_FILE, {}).get("collections") or []:
        if isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("name"), str):
            collections.append({"id": item["id"], "name": item["name"][:COLLECTION_NAME_MAX],
                                "items": [r for r in item.get("items") or [] if _phone_ref(r)],
                                "created": _plain_int(item.get("created"))})
    removed = [r for r in _read_json_file(ROULETTE_FILE, {}).get("removed") or [] if _phone_ref(r)]
    settings = load_settings()
    pool = str(settings.get("roulette_pool") or "steam")
    if not pool.startswith("col:"):  # «все» и эмуляторы с XBOX телефон не знает — там крутится то, что он знает
        pool = "+".join(s for s in pool.split("+") if s in ("steam", "ports", "discs")) or "steam+ports+discs"
    meta, steam_meta = {}, load_steam_meta()
    for game in games:
        entry = steam_meta.get(str(game["appid"])) if game["appid"] else None
        if entry:
            meta[str(game["appid"])] = {"genres": list(entry.get("genres") or []), "year": meta_year(entry),
                                        "percent": entry.get("percent")}
    return {"format": PHONE_EXPORT_FORMAT, "version": PHONE_EXPORT_VERSION, "app": app_version,
            "exported": int(time.time()), "games": games, "ports": ports, "collections": collections,
            "roulette": {"removed": removed, "pool": pool,
                         "filters": settings.get("roulette_filters") or {}},
            "meta": meta}


def save_phone_export(path, app_version=""):
    """Записать файл для телефона. Возвращает {"games", "ports", "discs", "collections"} — сколько чего."""
    data = phone_export(app_version)
    save_json(path, data)
    counts = {"games": len(data["games"]), "ports": sum(p["kind"] == "port" for p in data["ports"]),
              "discs": sum(p["kind"] == "disc" for p in data["ports"]), "collections": len(data["collections"])}
    log.info("Экспорт для телефона: игр %d, портов %d, дисковых %d, коллекций %d — %s", counts["games"],
             counts["ports"], counts["discs"], counts["collections"], os.path.basename(path))
    return counts


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .game_collections import (
    COLLECTIONS_FILE, COLLECTION_NAME_MAX, CollectionLibrary, ROULETTE_FILE
)  # noqa: E402
from .ports import (
    DISCS_FILE, PORTS_FILE, parse_github_repo
)  # noqa: E402
from .steam_meta import (
    load_steam_meta, meta_year
)  # noqa: E402
