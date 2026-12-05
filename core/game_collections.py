"""Коллекции и список рулетки.

Часть пакета core (раньше — один файл core.py)."""

import json
import os
import time

from ._base import (
    BASE_DIR, OWN_KINDS, log, save_json
)

# --- Коллекции -------------------------------------------------------------------
# Свои подборки игр: из Steam, портов и дисковых вместе. Игра в коллекции — ссылка на неё (номер в Steam или
# название, у портов и дисковых — их номер в списке), а не копия: переименовали или обновили игру — в коллекции
# она та же. Убрали игру из списка — из коллекции она пропадает, а вернули — снова на месте.
COLLECTIONS_FILE = os.path.join(BASE_DIR, "collections.json")
COLLECTION_NAME_MAX = 60
COLLECTION_KINDS = ("steam", "port", "disc", "emu", "xbox")


def collection_ref(game):
    """Ссылка на игру для коллекции."""
    if is_port(game):
        kind = game.get("kind")
        return {"kind": kind if kind in OWN_KINDS else "port", "id": game["id"]}
    if game.get("appid"):
        return {"kind": "steam", "appid": int(game["appid"])}
    return {"kind": "steam", "name": game["name"]}


class CollectionLibrary:
    def __init__(self, path=COLLECTIONS_FILE):
        self.path = path
        self.collections = []

    @staticmethod
    def _valid_ref(ref):
        if not isinstance(ref, dict) or ref.get("kind") not in COLLECTION_KINDS:
            return False
        if ref["kind"] == "steam":
            return isinstance(ref.get("appid"), int) or isinstance(ref.get("name"), str)
        return isinstance(ref.get("id"), str)

    def load(self):
        """Прочитать коллекции. Файл испорчен — откладываем его в .broken и начинаем с пустого; текст для
        уведомления или None."""
        self.collections = []
        if not os.path.exists(self.path):
            return None
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            items = data.get("collections") if isinstance(data, dict) else None
            if not isinstance(items, list):
                raise ValueError("нет списка коллекций")
        except (OSError, ValueError) as e:
            log.warning("Коллекции не прочитались: %s", e)
            try:
                os.replace(self.path, self.path + ".broken")
            except OSError:
                pass
            return "Файл коллекций повреждён — он сохранён как collections.json.broken, коллекции начаты заново."
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("name"), str):
                continue
            refs = [ref for ref in item.get("items") or [] if self._valid_ref(ref)]
            self.collections.append({"id": item["id"], "name": item["name"][:COLLECTION_NAME_MAX], "items": refs,
                                     "created": int(item.get("created") or 0)})
        return None

    def save(self):
        save_json(self.path, {"version": 1, "collections": self.collections})

    def find(self, collection_id):
        return next((c for c in self.collections if c["id"] == collection_id), None)

    def name_taken(self, name, skip=None):
        key = name.strip().casefold()
        return any(c is not skip and c["name"].casefold() == key for c in self.collections)

    def create(self, name):
        collection_id = f"c{int(time.time() * 1000)}"
        while self.find(collection_id):
            collection_id += "x"
        collection = {"id": collection_id, "name": name.strip()[:COLLECTION_NAME_MAX], "items": [],
                      "created": int(time.time())}
        self.collections.append(collection)
        return collection

    def delete(self, collection):
        self.collections = [c for c in self.collections if c is not collection]

    @staticmethod
    def has(collection, ref):
        return ref in collection["items"]

    def add(self, collection, refs):
        """Добавить игры; сколько добавилось (уже бывшие в коллекции не дублируются)."""
        added = 0
        for ref in refs:
            if ref not in collection["items"]:
                collection["items"].append(ref)
                added += 1
        return added

    def remove(self, collection, refs):
        before = len(collection["items"])
        collection["items"] = [ref for ref in collection["items"] if ref not in refs]
        return before - len(collection["items"])


# --- Список рулетки --------------------------------------------------------------
# Рулетка крутит игры из их разделов (Steam, порты, дисковые), но список у неё свой: «Убрать из рулетки» убирает
# игру только из него. В своём разделе и в коллекциях игра остаётся, и крутить её можно в коллекции. Вернуть
# в рулетку нельзя. Хранятся ссылки, как в коллекциях: переименовали игру — она всё равно убрана.
ROULETTE_FILE = os.path.join(BASE_DIR, "roulette.json")


class RouletteList:
    def __init__(self, path=ROULETTE_FILE):
        self.path = path
        self.removed = []
        self._keys = set()

    @staticmethod
    def _key(ref):
        return ref["kind"], ref.get("appid"), ref.get("name"), ref.get("id")

    @staticmethod
    def _refs(game):
        """Ссылки, по которым игра может быть убрана. Игру Steam убрали, пока она была добавлена вручную, а потом
        связали с магазином (появился номер) — по названию она всё равно узнаётся."""
        ref = collection_ref(game)
        return [ref, {"kind": "steam", "name": game["name"]}] if ref["kind"] == "steam" and "appid" in ref else [ref]

    def load(self):
        """Прочитать список. Файл испорчен — откладываем его в .broken; текст для уведомления или None."""
        self.removed, self._keys = [], set()
        if not os.path.exists(self.path):
            return None
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            items = data.get("removed") if isinstance(data, dict) else None
            if not isinstance(items, list):
                raise ValueError("нет списка убранных игр")
        except (OSError, ValueError) as e:
            log.warning("Список рулетки не прочитался: %s", e)
            try:
                os.replace(self.path, self.path + ".broken")
            except OSError:
                pass
            return ("Файл списка рулетки повреждён — он сохранён как roulette.json.broken. Игры, убранные "
                    "из рулетки, снова в ней.")
        self.removed = [ref for ref in items if CollectionLibrary._valid_ref(ref)]
        self._keys = {self._key(ref) for ref in self.removed}
        return None

    def save(self):
        save_json(self.path, {"version": 1, "removed": self.removed})

    def has(self, game):
        return any(self._key(ref) in self._keys for ref in self._refs(game))

    def add(self, game):
        """Убрать игру из рулетки; False — уже убрана."""
        if self.has(game):
            return False
        ref = collection_ref(game)
        self.removed.append(ref)
        self._keys.add(self._key(ref))
        return True

    def undo(self, game):
        """Отменить add — если сохранить список не удалось."""
        ref = collection_ref(game)
        self.removed = [r for r in self.removed if r != ref]
        self._keys = {self._key(r) for r in self.removed}


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .ports import (
    is_port
)  # noqa: E402
