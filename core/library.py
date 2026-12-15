"""Список игр Steam (games.json).

Часть пакета core (раньше — один файл core.py)."""

import json
import os

from ._base import (
    COVERS_DIR, GAMES_FILE, IMAGE_EXTENSIONS, LEGACY_EXCEL_FILE, clean_name, log, save_json
)

# --- Список игр -------------------------------------------------------------
def read_legacy_excel():
    """Читает названия из старого SteamGames.xlsx (столбец «Игры»)."""
    from openpyxl import load_workbook

    workbook = load_workbook(LEGACY_EXCEL_FILE, read_only=True)
    rows = workbook.active.iter_rows(values_only=True)
    header = next(rows, ())
    column = header.index("Игры") if "Игры" in header else 0
    names = [row[column] for row in rows if len(row) > column and row[column]]
    workbook.close()
    return names


class GameLibrary:
    """Список игр в games.json: [{"name": "...", "appid": 123 или null}, ...]"""

    def __init__(self, path=GAMES_FILE):
        self.path = path
        self.games = []

    def load(self):
        """Загружает список. Возвращает сообщение для пользователя или None."""
        if not os.path.exists(self.path):
            return self._migrate_from_excel()
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            # Не перезаписываем повреждённый файл — откладываем его в сторону
            broken_path = self.path + ".broken"
            os.replace(self.path, broken_path)
            self.games = []
            return (f"Файл games.json повреждён ({e}). Он сохранён как "
                    f"{os.path.basename(broken_path)}, список начат заново.")
        self.games = [g for g in data if isinstance(g, dict) and g.get("name")]
        if self._fix_escaped_names() + self._drop_placeholders():
            try:
                self.save()
            except OSError:
                log.exception("Не удалось сохранить исправленный список игр")
        return None

    def _drop_placeholders(self):
        """До 2.8.2 синхронизация брала из семейной группы служебные приложения Steam без своего названия —
        «ValveTestApp<номер>» (старые сборки, мультиплеерные части игр). В клиенте Steam их не видно, теперь
        они в список не попадают (core.family_games_from_apps), а уже попавшие убираются здесь — один раз, вместе
        с их обложками. Свои игры с обычными названиями это не задевает."""
        placeholders = [g for g in self.games if PLACEHOLDER_NAME.match(g["name"])]
        for game in placeholders:
            self.games.remove(game)
            try:
                delete_cover(game["name"])
            except OSError as e:
                log.warning("Не удалось удалить обложку «%s»: %s", game["name"], e)
        if placeholders:
            log.info("Из списка игр убраны служебные приложения Steam без названия: %d (%s)", len(placeholders),
                     ", ".join(str(g.get("appid") or g["name"]) for g in placeholders))
        return len(placeholders)

    def _fix_escaped_names(self):
        """До 2.2 названия попадали в список с HTML-кодами: «&apos;» вместо апострофа. Чиним их вместе
        с файлами обложек. Если такая игра уже есть с правильным названием — оставляем одну."""
        fixed_count = 0
        for game in list(self.games):
            old, new = game["name"], clean_name(game["name"])
            if new == old:
                continue
            fixed_count += 1
            twin = self.find(new)
            if twin and twin is not game:
                if game.get("appid") and not twin.get("appid"):
                    twin["appid"] = game["appid"]
                self.games.remove(game)
            else:
                game["name"] = new
            for ext in IMAGE_EXTENSIONS:  # обложка лежит под старым названием
                old_path, new_path = (os.path.join(COVERS_DIR, base + ext) for base in (old, new))
                try:
                    if os.path.exists(old_path):
                        if os.path.exists(new_path) or find_cover(new):
                            os.remove(old_path)
                        else:
                            os.replace(old_path, new_path)
                except OSError as e:
                    log.warning("Не удалось переименовать обложку «%s»: %s", old, e)
            log.info("Название исправлено: «%s» → «%s»", old, new)
        return fixed_count

    def _migrate_from_excel(self):
        if not os.path.exists(LEGACY_EXCEL_FILE):
            return None
        try:
            names = read_legacy_excel()
        except ImportError:
            return "Найден SteamGames.xlsx. Для переноса выполните pip install openpyxl и перезапустите программу."
        for name in names:
            self.add(name)
        self.save()
        return f"Из SteamGames.xlsx перенесено игр: {len(self.games)}."

    def save(self):
        save_json(self.path, self.games)

    def find(self, name):
        key = name.casefold()
        for game in self.games:
            if game["name"].casefold() == key:
                return game
        return None

    def add(self, name, appid=None):
        """Возвращает "added", "updated" (дописан appid) или None (пропущено)."""
        name = clean_name(name)
        if not name:
            return None
        existing = self.find(name)
        if existing:
            if appid and not existing.get("appid"):
                existing["appid"] = appid
                return "updated"
            return None
        self.games.append({"name": name, "appid": appid})
        return "added"

    def remove(self, game):
        self.games.remove(game)

    def clear(self):
        self.games.clear()


# Имена из других частей core — в конце модуля: функции берут их только при вызове, а так части
# могут ссылаться друг на друга
from .covers import (
    delete_cover, find_cover
)  # noqa: E402
from .steam_library import PLACEHOLDER_NAME  # noqa: E402
