"""Вкладка «Игры XBOX».

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout
from qfluentwidgets import CheckBox, FluentIcon as FIF, LineEdit, MessageBoxBase, PushButton, SubtitleLabel
import core

from .ports import NativePortsPage

# --- Вкладка «Игры XBOX» ------------------------------------------------------------
class XboxEditDialog(MessageBoxBase):
    """Игра XBOX: название и отметка Game Pass. Пока пишете название, ниже — игры из магазина Steam (живой поиск,
    без ключа и входа): выбрали строку — игра сразу связана со Steam, оттуда описание, скриншоты и трейлер.
    Игры в Steam нет — просто оставьте своё название."""

    def __init__(self, parent, game, title, adding=False):
        super().__init__(parent)
        self.result_game = None
        self.appid = None  # игра Steam, выбранная в этом окне
        self.viewLayout.addWidget(SubtitleLabel(title, self))
        self.name_edit = LineEdit(self)
        self.name_edit.setText(game.get("name") or "")
        self.name_edit.setPlaceholderText("Начните писать название, например Halo Infinite")
        self.name_edit.textEdited.connect(self._on_edited)
        self.viewLayout.addWidget(self.name_edit)
        self.suggestions = LiveSuggestions(self, self.name_edit, core.store_suggestions, parent,
                                           lambda item: f"{item['name']}   ·   Steam")
        self.suggestions.picked.connect(self._on_picked)
        self.viewLayout.addWidget(self.suggestions)
        self.linked = plain_label("", self, caption=True)
        self.viewLayout.addWidget(self.linked)
        # Магазин Microsoft: ссылка на игру с xbox.com — описание и скриншоты оттуда, название остаётся вашим
        self.ms_id = game.get("ms_id") or None
        self.ms_edit = LineEdit(self)
        self.ms_edit.setPlaceholderText("Ссылка на игру с xbox.com — описание и скриншоты будут оттуда")
        self.ms_edit.setClearButtonEnabled(True)
        if self.ms_id:
            self.ms_edit.setText(f"https://www.xbox.com/ru-RU/games/store/-/{self.ms_id}")
        self.ms_edit.textChanged.connect(self._on_ms_text)
        self.ms_find = PushButton("Найти", self, FIF.SEARCH)
        self.ms_find.setToolTip("Поиск по названию в магазине Microsoft (знает не все игры — надёжнее ссылка)")
        self.ms_find.clicked.connect(self._find_ms)
        ms_row = QHBoxLayout()
        ms_row.addWidget(self.ms_edit, 1)
        ms_row.addWidget(self.ms_find)
        self.viewLayout.addLayout(ms_row)
        self.ms_label = plain_label("", self, caption=True)
        self.viewLayout.addWidget(self.ms_label)
        self._on_ms_text(self.ms_edit.text())
        self.game_pass_box = CheckBox("Game Pass — игра из подписки", self)
        self.game_pass_box.setChecked(bool(game.get("game_pass")))
        self.game_pass_box.setToolTip("На обложке появится зелёная рамка «GAME PASS»")
        self.viewLayout.addWidget(self.game_pass_box)
        # Куплена — по ней кнопка магазина Microsoft: «Установить на Xbox» или «Купить в Microsoft Store»
        self.owned_box = CheckBox("Куплена — есть на моём аккаунте Xbox", self)
        self.owned_box.setChecked(bool(game.get("owned")))
        self.owned_box.setToolTip("На странице игры будет «Установить на Xbox», без галочки — «Купить в Microsoft "
                                  "Store» (если игра связана с магазином Microsoft). Сама программа покупки не "
                                  "проверяет")
        self.viewLayout.addWidget(self.owned_box)
        self.viewLayout.addWidget(plain_label(
            "Игры XBOX на ПК не запускаются: список — для рулетки, коллекций, заметок и отметки «Пройдена». "
            "Обложки, фоны и логотипы — из SteamGridDB по вашему названию. Описание и скриншоты — из магазина "
            "Microsoft по ссылке, из Steam (выберите игру в подсказках) или из Википедии. Связать со Steam можно "
            "и потом, на странице игры, — оформление останется прежним.", self, caption=True))
        self.status = plain_label("", self, caption=True)
        self.status.setTextColor(*WARNING_TEXT)
        self.status.hide()
        self.viewLayout.addWidget(self.status)
        self.widget.setMinimumWidth(560)
        self.widget.setMaximumWidth(560)
        self.yesButton.setText("Добавить" if adding else "Сохранить")
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._save)
        self.cancelButton.setText("Отмена")
        self._linked_before = bool(game.get("appid"))
        self._show_linked()
        QTimer.singleShot(0, self.name_edit.setFocus)

    def _on_ms_text(self, text):
        text = text.strip()
        self.ms_id = core.msstore_id_from_text(text) if text else None
        if self.ms_id:
            self.ms_label.setText(f"Магазин Microsoft: игра {self.ms_id} — описание и скриншоты будут оттуда, "
                                  "название — ваше.")
        elif text:
            self.ms_label.setText("В ссылке нет номера игры — откройте игру на xbox.com и скопируйте адрес страницы.")
        else:
            self.ms_label.setText("Игры нет в Steam или там другое издание — вставьте ссылку на неё с xbox.com.")

    def _find_ms(self):
        dialog = MsStoreDialog(self.window(), core.title_name(self.name_edit.text()) or self.ms_edit.text())
        if dialog.exec() and dialog.chosen:
            self.ms_edit.setText(f"https://www.xbox.com/ru-RU/games/store/-/{dialog.chosen['id']}")

    def _show_linked(self, name=""):
        if self.appid:
            text = f"Связана со Steam: «{name}» — описание, скриншоты и трейлер будут оттуда."
        elif self._linked_before:
            text = "Уже связана со Steam. Выберите игру в подсказках, чтобы связать с другой."
        else:
            text = "Выберите игру в подсказках — будут описание, скриншоты и трейлер из Steam."
        self.linked.setText(text)

    def _on_picked(self, item):
        self.name_edit.setText(item["name"])
        self.appid = int(item["appid"])
        self.suggestions.clear_found()
        self._show_linked(item["name"])
        self.status.hide()

    def _on_edited(self, _text):
        if self.appid:  # название поменяли после выбора — выбор больше не про эту игру
            self.appid = None
            self._show_linked()

    def _save(self):
        name = core.title_name(self.name_edit.text())
        if not name:
            self.status.setText("Впишите название игры.")
            self.status.show()
            return
        if self.ms_edit.text().strip() and not self.ms_id:
            self.status.setText("Ссылка на магазин Microsoft без номера игры — поправьте её или очистите поле.")
            self.status.show()
            return
        self.result_game = {"name": name, "game_pass": self.game_pass_box.isChecked(), "appid": self.appid,
                            "ms_id": self.ms_id, "owned": self.owned_box.isChecked()}
        self.accept()


class XboxGamesPage(NativePortsPage):
    """Вкладка «Игры XBOX»: игры, купленные на консоли, — добавляются вручную, синхронизироваться не с чем.
    Отметка Game Pass — зелёная рамка «GAME PASS» на обложке. Страница игры — как у дисковых, только без
    «Играть»: описание, скриншоты и трейлер из Steam (если игра есть и там), заметки, обложки из SteamGridDB.
    Свой список — xbox.json, к играм Steam он не привязан."""

    OBJECT_NAME = "xboxGamesPage"
    LIBRARY = "xbox"
    ROOT_SETTING = "xbox_root"  # папки у игр XBOX нет — кнопка «Найти новые» не появляется
    GITHUB = False
    KIND = "xbox"
    LAUNCH = False
    T = {
        "title": "Игры XBOX",
        "empty_title": "Игры, купленные на Xbox",
        "empty_text": "Добавьте игры с консоли по названию — их можно крутить в рулетке вместе с остальными, "
                      "собирать в коллекции, вести заметки и отмечать пройденными. Игры из подписки — с отметкой "
                      "Game Pass: на обложке будет зелёная рамка. Описание и скриншоты — из магазина Microsoft (по "
                      "ссылке с xbox.com) или из Steam; трейлер и отзывы — из Steam; обложки — из SteamGridDB.",
        "root_button": "",
        "add_button": "Добавить игру",
        "add_title": "Добавить игру XBOX",
        "count": "Игр: {n}",
        "none": "Игр пока нет",
        "added": "Добавлено игр: {n}",
        "already": "Эта игра уже в списке",
        "no_folder": "",
        "no_folder_text": "",
        "root_missing": "",
        "root_missing_text": "",
        "saved": "Игра сохранена",
        "removed": "Убрано игр: {n}",
        "remove_confirm": "{names} — игр: {n}. На консоли с ними ничего не случится.",
        "remove_tip": "Убрать из списка программы — на консоли игра останется",
        "edit_tip": "Название, отметка Game Pass, ссылка на магазин Microsoft и игра в Steam",
        "not_launched": "",
        "back": "К играм XBOX",
        "steam_hint": "Программа найдёт игру в магазине Steam (многие игры Xbox есть и там) и возьмёт оттуда "
                      "трейлер, оценки и отзывы, а если игра не связана с магазином Microsoft — ещё описание и "
                      "скриншоты. Ключ и вход для поиска не нужны.",
        "steam_linked": "Описание, скриншоты, трейлер и отзывы — оттуда.",
    }

    def __init__(self, window):
        super().__init__(window)
        self.root_button.hide()
        self.add_button.setIcon(FIF.ADD)

    def refresh(self):
        super().refresh()
        self.root_button.hide()  # игры XBOX — только по названию, папки у них нет
        self.rescan_button.hide()
        self.buttons.invalidate()

    def add_root(self):
        self.add_one()

    def find_new(self):
        self.add_one()

    def add_one(self):
        dialog = XboxEditDialog(self.win, {}, self.T["add_title"], adding=True)
        core.log.info("Открыто окно «%s»", self.T["add_title"])
        accepted = dialog.exec()
        result = dialog.result_game
        dialog.deleteLater()
        if not accepted or not result:
            return
        key = core.clean_name(result["name"]).casefold()
        if any(core.clean_name(g["name"]).casefold() == key for g in self.lib.ports):
            notify("info", self.win, self.T["already"], f"«{result['name']}»")
            return
        extra = {"appid": result["appid"]} if result["appid"] else {}
        if result.get("ms_id"):
            extra.update(ms_id=result["ms_id"], ms_query=result["name"])
        extra["owned"] = bool(result.get("owned"))
        port = self.lib.add(result["name"], "", "", game_pass=result["game_pass"], **extra)
        if not self.save():
            self.lib.remove(port)
            return
        core.log.info("%s: добавлена «%s»%s%s%s%s", self.T["title"], port["name"],
                      " (Game Pass)" if port["game_pass"] else "", ", куплена" if port["owned"] else ", не куплена",
                      f", магазин Microsoft {port['ms_id']}" if port.get("ms_id") else "",
                      f", связана со Steam ({port['appid']})" if port.get("appid") else "")
        self.win.portsChanged.emit()
        notify("success", self.win, "Игра добавлена", f"«{port['name']}». Обложка скачивается." + (
            " Описание и скриншоты — из магазина Microsoft." if port.get("ms_id") else
            " Описание, скриншоты и трейлер — из Steam." if port.get("appid") else ""), 4000)

    def edit(self, port):
        if not port:
            return
        dialog = XboxEditDialog(self.win, port, f"«{port['name']}»")
        accepted = dialog.exec()
        result = dialog.result_game
        dialog.deleteLater()
        if not accepted or not result or not any(p is port for p in self.lib.ports):
            return
        name = self.lib.unique_name(result["name"], skip=port)
        if name != port["name"]:
            self._move_cover(port["name"], name, port)
            port["name"] = name
        port["game_pass"] = result["game_pass"]
        owned_changed = result["owned"] != bool(port.get("owned"))
        if owned_changed:
            port["owned"] = result["owned"]
        if result.get("ms_id") != port.get("ms_id"):
            if result.get("ms_id"):
                port.update(ms_id=result["ms_id"], ms_query=port["name"])
            else:  # ссылку стёрли — магазин Microsoft больше не спрашиваем, пока не найдут снова
                port.pop("ms_id", None)
                port["ms_query"] = port["name"]
        relinked = bool(result["appid"]) and result["appid"] != port.get("appid")
        if relinked:
            port["appid"] = result["appid"]
        if not self.save():
            return
        core.log.info("%s: «%s» изменена%s%s", self.T["title"], port["name"],
                      f", связана со Steam ({port['appid']})" if relinked else "",
                      (", куплена" if port["owned"] else ", не куплена") if owned_changed else "")
        if relinked and not port.get("ms_id"):
            self.win.covers.forget(port["name"])  # с номером в Steam найдутся и картинки Steam
        self.win.portsChanged.emit()
        if self.page.port is port:
            self.page.show_port(port, keep_origin=True)
        notify("success", self.win, self.T["saved"], f"«{port['name']}»")

    def toggle_game_pass(self, port):
        if not port:
            return
        port["game_pass"] = not port.get("game_pass")
        if not self.save():
            port["game_pass"] = not port["game_pass"]
            return
        core.log.info("«%s»: Game Pass %s", port["name"], "отмечен" if port["game_pass"] else "снят")
        self.win.portsChanged.emit()


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import notify
    from .dialogs import WARNING_TEXT
    from .port_widgets import MsStoreDialog, plain_label
    from .suggestions import LiveSuggestions
