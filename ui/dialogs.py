"""Диалоги: добавление и импорт игр, мастер подключения к Steam, SteamGridDB.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import re
import time
from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QListWidgetItem, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, CheckBox, FluentIcon as FIF, IndeterminateProgressBar, ListWidget, MessageBoxBase,
    RadioButton, PasswordLineEdit, ProgressBar, PushButton, ScrollArea, SearchLineEdit, StrongBodyLabel,
    SubtitleLabel, TextEdit, TransparentPushButton, themeColor
)
import core

from ._base import QWebEngineView, Worker

# --- Диалоги ----------------------------------------------------------------
class CheckList(ScrollArea):
    """Прокручиваемый список флажков для выбора коллекций. У коллекции может быть своя подпись ("label")."""

    changed = Signal()  # отметили или сняли флажок

    def __init__(self, collections, checked_ids, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFixedHeight(150)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        self.boxes = []
        for collection in collections:
            box = CheckBox(collection.get("label") or f"{collection['name']} ({len(collection['apps'])})", inner)
            box.setChecked(collection["id"] in checked_ids)
            box.stateChanged.connect(lambda _state: self.changed.emit())
            layout.addWidget(box)
            self.boxes.append((collection, box))
        layout.addStretch(1)
        self.setWidget(inner)
        # Прозрачный фон у области прокрутки и её содержимого
        self.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background: transparent; border: none}")

    def checked(self):
        return [collection for collection, box in self.boxes if box.isChecked()]


class AddGamesDialog(MessageBoxBase):
    """Несколько игр списком — без поиска в Steam, только названия."""

    def __init__(self, parent):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel("Добавить игры списком", self))
        hint = CaptionLabel("Игры из списка добавятся без связи со Steam. Связать игру потом — правый клик по ней "
                            "на вкладке «Игры Steam» → «Найти в Steam».", self)
        hint.setWordWrap(True)
        self.viewLayout.addWidget(hint)
        self.edit = TextEdit(self)
        self.edit.setPlaceholderText("По одной игре в строке (или через «|»)")
        self.edit.setMinimumSize(420, 220)
        self.viewLayout.addWidget(self.edit)
        self.yesButton.setText("Добавить")
        self.cancelButton.setText("Отмена")

    def names(self):
        return re.split(r"[|\n]", self.edit.toPlainText())


class AddGameDialog(MessageBoxBase):
    """Добавить игру с поиском в магазине Steam. У найденной игры есть номер в Steam (appid), а с ним —
    описание, скриншоты, трейлеры, обложки и установка через Steam. Ключ и вход для поиска не нужны.

    С game — «Найти в Steam» для игры, добавленной вручную: найденный номер привязывается к ней.
    for_disc — то же для дисковой игры: из Steam берутся только описание, оценки и отзывы, запускается она
    по-прежнему своим файлом. Поэтому игры из списка «Игры Steam» здесь не помечаются как «уже в списке».
    """

    ICON = QSize(120, 45)  # картинки поиска Steam — 231×87
    SEARCH_DELAY = 500  # мс: ищем, когда перестали печатать

    def __init__(self, parent, game=None, term="", synced=False, for_disc=False, disc_hint=""):
        super().__init__(parent)
        self.win = parent
        self.game = game
        self.for_disc = for_disc
        self.choice = None  # {"appid", "name"} — выбранная игра
        self.plain_name = None  # «Без Steam» — название как ввели
        self.bulk = False  # «Списком…»
        self.want_owned = False  # «Показать, что есть на моём аккаунте» — войти в магазин и вернуться сюда
        self.results = []
        self._token = 0
        self._closed = False
        self._rows_by_image = {}
        self.owned = core.owned_apps()
        self.my_id = parent.my_steam_id()
        self.listed = set() if for_disc else {g["appid"] for g in parent.library.games if g.get("appid")}

        self.viewLayout.addWidget(SubtitleLabel(f"Найти в Steam: «{game['name']}»" if game else "Добавить игру", self))
        hint = CaptionLabel(disc_hint or (
                            "Программа найдёт игру в магазине Steam и возьмёт оттуда описание, оценки, отзывы и "
                            "картинки. Запускаться игра будет по-прежнему своим файлом из её папки. Ключ и вход "
                            "для поиска не нужны." if for_disc else
                            "Программа найдёт игру в магазине Steam — у неё будут описание, скриншоты, трейлеры, "
                            "обложки и кнопка «Установить». Для поиска не нужны ни ключ, ни вход."), self)
        hint.setWordWrap(True)
        self.viewLayout.addWidget(hint)
        if synced:  # вернулись сюда после «Показать, что есть на моём аккаунте» — итог прямо в этом окне
            if self.owned:
                note = CaptionLabel(f"✓ Вход в магазин Steam есть: игр и дополнений на аккаунте — {len(self.owned)}. "
                                    "У найденных игр ниже видно, какие уже ваши.", self)
                note.setTextColor(themeColor(), themeColor())
            else:
                note = CaptionLabel("Вход в магазин Steam не выполнен — без него Steam не говорит, что есть "
                                    "на аккаунте. Найти и добавить игру можно и так.", self)
                note.setTextColor(*WARNING_TEXT)
            note.setWordWrap(True)
            self.viewLayout.addWidget(note)
        self.search = SearchLineEdit(self)
        self.search.setPlaceholderText("Название, номер игры или ссылка на её страницу в магазине Steam")
        self.search.textChanged.connect(lambda _text: self.search_timer.start())
        if hasattr(self.search, "searchSignal"):  # Enter и кнопка поиска
            self.search.searchSignal.connect(lambda _text: self._search())
        else:
            self.search.returnPressed.connect(self._search)
        self.viewLayout.addWidget(self.search)
        self.status = CaptionLabel("", self)
        self.status.setWordWrap(True)
        self.viewLayout.addWidget(self.status)
        self.list = ListWidget(self)
        self.list.setIconSize(self.ICON)
        self.list.setMinimumHeight(300)
        self.list.currentRowChanged.connect(self._on_row)
        self.list.itemDoubleClicked.connect(lambda _item: self._choose())
        self.viewLayout.addWidget(self.list)
        if QWebEngineView and not for_disc:
            # Что есть на аккаунте, Steam без ключа показывает только тому, кто вошёл в магазин
            text = "Обновить, что есть на моём аккаунте" if self.owned else "Показать, что есть на моём аккаунте"
            owned_button = (TransparentPushButton if self.owned else PushButton)(text, self, FIF.PEOPLE)
            owned_button.setToolTip("Вход в магазин Steam во встроенном браузере (удобнее по QR-коду). "
                                    "Потом программа сама вернётся сюда, к этому поиску")
            owned_button.clicked.connect(self._want_owned)
            self.viewLayout.addWidget(owned_button, 0, Qt.AlignLeft)

        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(self.SEARCH_DELAY)
        self.search_timer.timeout.connect(self._search)
        self.loader = ImageLoader(self)
        self.loader.loaded.connect(self._on_image)

        self.widget.setMinimumWidth(600)
        self.yesButton.setText("Привязать" if game else "Добавить")
        self.yesButton.setEnabled(False)
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._choose)
        self.cancelButton.setText("Отмена")
        if not game:
            plain = PushButton("Без Steam", self.buttonGroup)
            plain.setToolTip("Добавить под тем названием, что введено, — для игр не из Steam")
            plain.clicked.connect(self._add_plain)
            bulk = TransparentPushButton("Списком…", self.buttonGroup)
            bulk.setToolTip("Несколько игр сразу, по названиям, без поиска в Steam")
            bulk.clicked.connect(self._add_bulk)
            self.buttonLayout.insertWidget(1, plain, 1, Qt.AlignVCenter)
            self.buttonLayout.insertWidget(2, bulk, 1, Qt.AlignVCenter)
        term = term or (game["name"] if game else "")
        if term:
            self.search.setText(term)
            self.search_timer.stop()
            QTimer.singleShot(0, self._search)
        self.search.setFocus()

    def _want_owned(self):
        self.want_owned = True
        self.accept()

    def _caption(self, appid):
        """Подпись под найденной игрой: есть ли она на аккаунте (после входа в магазин) и установлена ли на ПК."""
        if self.for_disc:  # дисковую игру через Steam не ставят и не покупают — важен только сам номер
            return f"Магазин Steam · номер {appid}"
        owner = core.installed_owner(appid)  # файлы Steam на диске — без ключа и без входа
        installed_mine = owner is not None and (not owner or not self.my_id or owner == self.my_id)
        installed_other = owner is not None and not installed_mine
        if appid in self.owned:
            return "✓ Есть на вашем аккаунте Steam" + (" · установлена на этом ПК" if installed_mine else "")
        if installed_mine:
            return "✓ Установлена на этом ПК"
        if installed_other:
            name = core.steam_account_names().get(owner)
            return f"Установлена на этом ПК другим аккаунтом Steam{f' — {name}' if name else ''}"
        if self.owned:
            return "Нет на вашем аккаунте Steam — установить можно будет после покупки"
        return f"Магазин Steam · номер {appid}"

    def _search(self):
        self.search_timer.stop()
        term = self.search.text().strip()
        self._token += 1
        token = self._token
        self.list.clear()
        self.results, self._rows_by_image = [], {}
        self.yesButton.setEnabled(False)
        if not term:
            self.status.setText("")
            return
        self.status.setText("Ищу в магазине Steam…")
        worker = Worker(core.search_store, term, parent=self.win)  # окно могут закрыть раньше, чем придёт ответ
        worker.finished.connect(lambda items: self._on_results(token, items))
        worker.failed.connect(lambda message: self._on_failed(token, message))
        worker.start()

    def _on_results(self, token, items):
        if self._closed or token != self._token:
            return
        self.results = items
        if not items:
            self.status.setText("В магазине Steam ничего не нашлось. Попробуйте название по-английски, номер игры "
                                "или ссылку на её страницу. " + ("Игры нет в Steam — описание возьмётся из Википедии."
                                                                if self.for_disc else "Игра не из Steam — «Без Steam»."))
            return
        self.status.setText("Выберите игру и нажмите «" + self.yesButton.text() + "» (или дважды щёлкните по ней).")
        for row, item in enumerate(items):
            listed = item["appid"] in self.listed and not (self.game and self.game.get("appid") == item["appid"])
            caption = "Уже в вашем списке" if listed else self._caption(item["appid"])
            entry = QListWidgetItem(f"{item['name']}\n{caption}")
            entry.setSizeHint(QSize(0, self.ICON.height() + 14))
            if listed:
                entry.setFlags(Qt.NoItemFlags)
            self.list.addItem(entry)
            if item["image"]:
                self._rows_by_image.setdefault(item["image"], []).append(row)
                self.loader.request(item["image"])
        first = next((i for i in range(self.list.count()) if self.list.item(i).flags() & Qt.ItemIsEnabled), -1)
        self.list.setCurrentRow(first)

    def _on_failed(self, token, message):
        if self._closed or token != self._token:
            return
        self.status.setText("Магазин Steam не ответил: " + message.split(": ", 1)[-1])

    def _on_image(self, url, content):
        if self._closed:
            return
        pixmap = QPixmap()
        if not content or not pixmap.loadFromData(content):
            return
        pixmap = pixmap.scaled(self.ICON, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        for row in self._rows_by_image.get(url, []):
            item = self.list.item(row)
            if item:
                item.setIcon(QIcon(pixmap))

    def _on_row(self, row):
        item = self.list.item(row) if row >= 0 else None
        self.yesButton.setEnabled(bool(item and item.flags() & Qt.ItemIsEnabled and row < len(self.results)))

    def _choose(self):
        row = self.list.currentRow()
        item = self.list.item(row) if row >= 0 else None
        if not item or not item.flags() & Qt.ItemIsEnabled or row >= len(self.results):
            return
        self.choice = {"appid": self.results[row]["appid"], "name": self.results[row]["name"]}
        self.accept()

    def _add_plain(self):
        name = core.clean_name(self.search.text())
        if not name:
            self.status.setText("Сначала введите название игры.")
            return
        self.plain_name = name
        self.accept()

    def _add_bulk(self):
        self.bulk = True
        self.accept()

    def done(self, code):
        self._closed = True  # опоздавшие ответы поиска и картинки больше не нужны
        self.search_timer.stop()
        super().done(code)


# Выбор в окне импорта, который запоминается для быстрой синхронизации
IMPORT_KEYS = ("import_include", "import_skip_hidden", "import_unplayed", "import_replace", "import_family",
               "import_unverified")


class ImportDialog(MessageBoxBase):
    """Импорт из Steam. Сверху — что нашлось: ваши игры и семейная группа (и проверил ли её Steam), ниже —
    откуда брать игры и что пропускать, внизу — сколько игр добавится; это число пересчитывается на лету.

    Считаются только игры Steam: дополнения, программы и сторонние игры, добавленные в коллекции вручную,
    пропускаются. want_login — нажали «Войти и проверить»: окно закрылось, чтобы войти в магазин Steam
    и открыть импорт заново, уже с проверенной семейной группой.
    """

    def __init__(self, parent, library, settings, listed):
        super().__init__(parent)
        self.library, self.settings, self.listed = library, settings, listed
        self.want_login = False
        games = library["games"]
        known = {game["appid"] for game in games}
        own = {game["appid"] for game in games if not game["family"]}
        family = sum(game["family"] and game.get("verified", True) for game in games)
        guessed = {game["appid"] for game in games if not game.get("verified", True)}
        collections = library["collections"] or []
        hidden = next((c for c in collections if c["id"] == "hidden"), None)
        self.hidden_apps = hidden["apps"] & known if hidden else set()
        visible = []
        for collection in collections:
            apps = collection["apps"] & known
            if collection["id"] == "hidden" or not apps:
                continue  # «Скрытые» — отдельным флажком ниже, пустые коллекции не показываем
            sure, unsure = len(apps - guessed), len(apps & guessed)
            label = f"{collection['name']} ({sure})" + (f" + {unsure} не проверено" if unsure else "")
            if collection["id"] in core.SPECIAL_COLLECTIONS:
                label += " — служебная коллекция Steam"
            visible.append({**collection, "apps": apps, "label": label})

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 14, 0)  # справа — место под полосу прокрутки
        layout.setSpacing(6)

        def heading(text):
            layout.addSpacing(8)
            layout.addWidget(StrongBodyLabel(text, body))

        def hint(text, warning=False, indent=True):
            label = CaptionLabel(text, body)
            label.setWordWrap(True)
            if indent:
                label.setContentsMargins(28, 0, 0, 4)  # под текстом флажка, а не под самим флажком
            if warning:
                label.setTextColor(*WARNING_TEXT)
            layout.addWidget(label)
            return label

        def option(text, checked, note, warning=False):
            box = CheckBox(text, body)
            box.setChecked(checked)
            box.stateChanged.connect(self._update)
            layout.addWidget(box)
            hint(note, warning)
            return box

        # Что нашлось
        layout.addWidget(StrongBodyLabel("Что нашлось в Steam", body))
        hidden_own = len(self.hidden_apps & own)
        layout.addWidget(BodyLabel(f"Мои игры: {len(own)}" + (f" (из них скрыты в Steam: {hidden_own})"
                                                               if hidden_own else ""), body))
        if library.get("family_checked"):
            layout.addWidget(BodyLabel(f"Семейная группа: {family} игр других участников — проверено Steam"
                                       if library.get("family_member")
                                       else "Семейная группа: вы в ней не состоите — проверено Steam", body))
        else:
            layout.addWidget(BodyLabel("Семейная группа: не проверена", body))
            reason = (f"Steam не ответил: {library['family_error']}. " if library.get("family_error") else
                      "Семейную группу Steam показывает только после входа в магазин Steam во встроенном браузере. ")
            if guessed:
                reason += (f"Без проверки в ваших коллекциях нашлось игр не с вашего аккаунта: {len(guessed)} — "
                           "семейные ли они и есть ли к ним доступ сейчас, не узнать.")
            hint(reason, warning=True, indent=False)
            if QWebEngineView:
                again = library.get("store_login")
                login = PushButton("Проверить ещё раз" if again else "Войти и проверить", body, FIF.PEOPLE)
                login.setToolTip("Спросить Steam ещё раз" if again else
                                 "Вход в магазин Steam во встроенном браузере (удобнее по QR-коду), потом это окно "
                                 "откроется снова — уже с играми семейной группы")
                login.clicked.connect(self._login)
                layout.addWidget(login, 0, Qt.AlignLeft)

        # Откуда брать игры
        heading("Откуда брать игры")
        self.all_radio = RadioButton("Все мои игры", body)
        layout.addWidget(self.all_radio)
        hint("Вся ваша библиотека Steam, как «Мои игры» в клиенте Steam"
             + (", и игры семейной группы, если они отмечены ниже." if family or guessed else "."))
        self.pick_radio = RadioButton("Только из коллекций", body)
        layout.addWidget(self.pick_radio)
        self.collection_list = None
        if visible:
            hint("Ваши папки в библиотеке Steam. В скобках — сколько в коллекции игр, которые можно добавить: "
                 "дополнения, программы и сторонние игры не считаются. Пустые коллекции не показаны.")
            self.collection_list = CheckList(visible, set(settings["import_include"]), body)
            self.collection_list.changed.connect(self._update)
            row = QHBoxLayout()
            row.setContentsMargins(24, 0, 0, 0)
            row.addWidget(self.collection_list)
            layout.addLayout(row)
        else:
            self.pick_radio.setEnabled(False)
            hint("Коллекций с играми не нашлось. " + (library.get("collections_hint") or ""))
        picked = bool(set(settings["import_include"]) & {c["id"] for c in visible})
        (self.pick_radio if picked else self.all_radio).setChecked(True)
        self.all_radio.toggled.connect(self._update)

        # Что добавить и что пропустить
        heading("Что добавить")
        self.family_box = self.unverified_box = self.skip_hidden = None
        if family:
            self.family_box = option(
                f"Игры семейной группы ({family})", settings["import_family"],
                "Игры других участников семьи, которые Steam разрешает вам запускать. Время в них Steam "
                "не сообщает — для «ещё не играл» они считаются неначатыми.")
        if guessed:
            self.unverified_box = option(
                f"Непроверенные игры из коллекций ({len(guessed)})", settings["import_unverified"],
                "Игры из ваших коллекций, которых нет среди ваших покупок. Steam без входа в магазин не говорит, "
                "доступны ли они вам, — поэтому по умолчанию они не добавляются. Лучше нажать «Войти и проверить».",
                warning=True)
        if self.hidden_apps:
            self.skip_hidden = option(
                f"Пропускать скрытые игры ({len(self.hidden_apps)})", settings["import_skip_hidden"],
                "Игры, которые вы скрыли в библиотеке Steam (служебная коллекция «Скрытые»).")
        self.unplayed = option("Только игры, в которые я ещё не играл", settings["import_unplayed"],
                               "По времени в игре, которое сообщает Steam.")
        self.replace = option("Заменить мой список: убрать игры Steam, которых нет в выборе",
                              settings["import_replace"], "Игры, добавленные вручную, останутся в любом случае.")
        heading("Фильтры рулетки")
        hint("После импорта программа в фоне соберёт из магазина Steam жанры, год выхода и отзывы новых игр — по ним "
             "рулетку можно фильтровать («Фильтры» рядом с кнопкой «Крутить»). Магазин отдаёт сведения не сразу, "
             "поэтому для большой библиотеки сбор займёт время: фильтры станут доступны позже, ход сбора виден "
             "на «Рулетке». Закроете программу раньше — сбор продолжится при следующем запуске.", indent=False)
        layout.addStretch(1)

        scroll = ScrollArea(self)
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background: transparent; border: none}")
        # Окно не выше главного: всё, что не влезло, прокручивается
        scroll.setFixedHeight(min(layout.totalHeightForWidth(self.WIDTH) + 8, max(260, parent.height() - 300)))

        self.viewLayout.addWidget(SubtitleLabel("Импорт из Steam", self))
        self.viewLayout.addWidget(scroll)
        self.counter = StrongBodyLabel("", self)
        self.counter.setTextColor(themeColor(), themeColor())
        self.viewLayout.addWidget(self.counter)

        self.widget.setMinimumWidth(self.WIDTH + 48)
        self.widget.setMaximumWidth(self.WIDTH + 48)
        self.yesButton.setText("Импортировать")
        self.cancelButton.setText("Отмена")
        self._update()

    WIDTH = 580

    def _login(self):
        self.want_login = True
        self.accept()

    def _update(self, *_):
        """Сколько игр добавится при этом выборе и сколько из них уже в списке."""
        if self.collection_list:
            self.collection_list.setEnabled(self.pick_radio.isChecked())
        choice = self.selection()
        if self.pick_radio.isChecked() and not choice["import_include"]:
            self.counter.setText("Отметьте хотя бы одну коллекцию")
            self.yesButton.setEnabled(False)
            return
        selected, _ = core.select_games(self.library, choice)
        ids = {game["appid"] for game in selected}
        new = len(ids - self.listed)
        text = f"Будет добавлено: {new} · уже в списке: {len(ids) - new}"
        gone = len(self.listed - ids) if choice["import_replace"] else 0
        if gone:
            text += f" · уберётся из списка: {gone}"
        self.counter.setText(text if ids else "Под этот выбор не подходит ни одна игра")
        self.yesButton.setEnabled(bool(ids))

    def selection(self):
        """Выбор пользователя в виде, который сохраняется для быстрой синхронизации. Чего в окне нет
        (например, семейных игр не нашлось), остаётся как было."""
        settings = self.settings

        def checked(box, key):
            return box.isChecked() if box else bool(settings[key])

        chosen = self.collection_list.checked() if self.collection_list and self.pick_radio.isChecked() else []
        return {
            "import_include": [c["id"] for c in chosen],
            "import_skip_hidden": checked(self.skip_hidden, "import_skip_hidden"),
            "import_unplayed": self.unplayed.isChecked(),
            "import_replace": self.replace.isChecked(),
            "import_family": checked(self.family_box, "import_family"),
            "import_unverified": checked(self.unverified_box, "import_unverified"),
        }


class SteamActionDialog(MessageBoxBase):
    """Окно «ждём Steam»: показывает, что программа не зависла, пока Steam откликается.

    Закрывается само: когда команда передана в Steam (для установки и магазина), когда игра
    появилась в реестре Steam как запущенная, или когда окно Steam перехватило фокус.
    """

    TITLES = {"run": "Запускаем игру", "install": "Готовим установку", "store": "Открываем магазин Steam"}
    TIMEOUT = 120  # секунд
    DELIVERED_CLOSE = 1.5  # через сколько секунд после передачи команды закрыть окно (установка, магазин)
    RUN_WAIT = 15  # сколько ждать, пока запущенная игра появится в реестре Steam

    def __init__(self, parent, game, action):
        super().__init__(parent)
        self.game, self.action = game, action
        self.appid = game.get("appid") if game else None
        self.started = time.monotonic()
        self.delivered_at = None  # когда команда ушла в Steam
        self.steam_was_running = core.steam_running()
        # Не «done»: так называется встроенный метод QDialog.done(), через который окно закрывается
        self.finished_waiting = False

        self.viewLayout.addWidget(SubtitleLabel(self.TITLES[action], self))
        if game:
            name = BodyLabel(f"«{game['name']}»", self)
            name.setWordWrap(True)
            self.viewLayout.addWidget(name)
        self.status = CaptionLabel("", self)
        self.status.setWordWrap(True)
        self.viewLayout.addWidget(self.status)
        # Пока ждём — бегущая полоса, когда готово — заполненная
        self.busy_bar = IndeterminateProgressBar(self)
        self.done_bar = ProgressBar(self)
        self.done_bar.setValue(100)
        self.done_bar.hide()
        self.viewLayout.addWidget(self.busy_bar)
        self.viewLayout.addWidget(self.done_bar)

        self.yesButton.hide()
        self.cancelButton.setText("Скрыть")
        self.widget.setMinimumWidth(420)
        self.set_status("Передаём команду в Steam…" if self.steam_was_running else
                        "Steam не запущен — запускаем его, обычно это 20–40 секунд.")

        QApplication.instance().applicationStateChanged.connect(self._on_app_state)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(300)

    def set_status(self, text):
        self.status.setText(text)

    def _elapsed(self):
        return time.monotonic() - self.started

    def delivered(self):
        """Команда передана Windows → Steam (сама ссылка открылась без ошибки)."""
        if self.delivered_at is None:
            self.delivered_at = time.monotonic()

    def _poll(self):
        if self.finished_waiting:
            return
        now = time.monotonic()
        if self.action == "run" and self.appid and core.running_app_id() == self.appid:
            self.finish("Игра запущена! Приятной игры 🎮")
            return
        if not self.steam_was_running and core.steam_running():
            self.steam_was_running = True
            self.set_status("Steam запустился, передаём команду…")
        if self.delivered_at is not None and self.steam_was_running:
            since = now - self.delivered_at
            if self.action != "run" and since > self.DELIVERED_CLOSE:
                self.finish("Команда передана в Steam.", delay=500)
            elif self.action == "run" and since > self.RUN_WAIT:
                self.finish("Steam получил команду запуска — продолжите в его окне.", delay=1000)
        if self._elapsed() > self.TIMEOUT and not self.finished_waiting:
            self.finish("Steam долго не отвечает. Проверьте окно Steam — команда могла дойти.", delay=4000)

    def _on_app_state(self, state):
        # Окно Steam вышло на передний план — значит, команда дошла
        if state != Qt.ApplicationActive and not self.finished_waiting:
            text = {"run": "Steam готовит запуск — продолжите в его окне.",
                    "install": "Steam открыл окно установки.",
                    "store": "Магазин Steam открыт."}[self.action]
            # Окно закрывается сразу, чтобы при возврате в программу его уже не было
            self.finish(text, delay=0)

    def fail(self, message):
        if self.finished_waiting:
            return
        self.finish(f"Не удалось открыть Steam: {message}", delay=6000, ok=False)

    def finish(self, text, delay=1500, ok=True):
        self.finished_waiting = True
        self.timer.stop()
        self.busy_bar.hide()
        self.done_bar.setVisible(ok)
        self.set_status(text)
        core.log.info("Steam (%s, %s): %s за %.1f с", self.action, self.appid, text, self._elapsed())
        self.cancelButton.setText("Закрыть")
        QTimer.singleShot(delay, self._close)

    def reject(self):
        # Закрытие кнопкой: перестаём следить за Steam
        self.finished_waiting = True
        self.timer.stop()
        self._disconnect()
        super().reject()

    def _disconnect(self):
        try:
            QApplication.instance().applicationStateChanged.disconnect(self._on_app_state)
        except (RuntimeError, TypeError):
            pass

    def _close(self):
        if self.isVisible():
            self.reject()


class ProgressRelay(QObject):
    """Передаёт прогресс из фонового потока в окно: сигнал доставляется в главный поток через очередь Qt."""

    progress = Signal(str, int)

    def report(self, text, percent):
        self.progress.emit(text, percent)


class ImportProgressDialog(MessageBoxBase):
    """Окно прогресса загрузки библиотеки Steam. «Скрыть» убирает окно, загрузка продолжается."""

    def __init__(self, parent, title):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel(title, self))
        self.status = CaptionLabel("Подключаюсь к Steam…", self)
        self.status.setWordWrap(True)
        self.viewLayout.addWidget(self.status)
        self.bar = ProgressBar(self)
        self.bar.setRange(0, 100)
        self.viewLayout.addWidget(self.bar)
        self.hint = CaptionLabel("Семейную группу программа проверяет у Steam, если вы вошли в магазин Steam "
                                 "во встроенном браузере. Первый раз загрузка может занять до минуты.", self)
        self.hint.setWordWrap(True)
        self.viewLayout.addWidget(self.hint)

        self.yesButton.hide()
        self.cancelButton.setText("Скрыть")
        self.widget.setMinimumWidth(460)
        self.was_hidden = False  # не «closed»/«done» — чтобы не задеть встроенные имена Qt

    def set_progress(self, text, percent):
        if self.was_hidden:
            return
        self.status.setText(text)
        self.bar.setValue(max(self.bar.value(), percent))  # полоса не откатывается назад

    def reject(self):
        self.was_hidden = True
        super().reject()

    def close_now(self):
        if not self.was_hidden and self.isVisible():
            self.reject()


class ClearDialog(MessageBoxBase):
    def __init__(self, parent, count):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel("Очистить список?", self))
        text = BodyLabel(f"Из списка будут удалены все игры: {count}. Ключи и настройки останутся.", self)
        text.setWordWrap(True)
        self.viewLayout.addWidget(text)
        self.covers = CheckBox("Удалить и скачанные обложки (в том числе выбранные вручную)", self)
        self.viewLayout.addWidget(self.covers)
        self.widget.setMinimumWidth(460)
        self.yesButton.setText("Очистить")
        self.cancelButton.setText("Отмена")


WARNING_TEXT = (QColor(157, 93, 0), QColor(252, 225, 0))  # цвет предупреждений Fluent: светлая и тёмная тема

# Шрифт текста в мастере подключения: основной — 14 px, подсказки — 13 (у обычных подписей Fluent 12 —
# в длинных пояснениях это мелко)
WIZARD_BODY_PX, WIZARD_CAPTION_PX = 14, 13


def wizard_text(text, parent, caption=False, warning=False):
    """Абзац текста в мастере подключения и в окне ключа SteamGridDB: с переносом строк и ровным шрифтом."""
    label = (CaptionLabel if caption else BodyLabel)(text, parent)
    label.setWordWrap(True)
    font = QFont(label.font())
    font.setPixelSize(WIZARD_CAPTION_PX if caption else WIZARD_BODY_PX)
    label.setFont(font)
    if warning:
        label.setTextColor(*WARNING_TEXT)
    return label


# Что работает без ключа Steam Web API — в мастере подключения и в окне после «Пропустить»
KEYLESS_FEATURES = (
    "Игры добавляются через «Игры Steam» → «Добавить» — с поиском по магазину Steam, описанием, трейлерами "
    "и установкой.",
    "После входа в магазин Steam во встроенном браузере видно, что есть на аккаунте: игры и саундтреки.",
    "Рулетка, музыка и браузер работают как обычно.",
)
KEYLESS_MISSING = "Без ключа не будет только коллекций при импорте, «Синхронизации» и достижений."


class SteamLaterDialog(MessageBoxBase):
    """После «Пропустить» в мастере подключения: что работает без Steam и где подключить его потом."""

    def __init__(self, parent):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel("Steam можно подключить позже", self))
        for text, caption in [("Программа работает и без подключения к Steam:", False)] \
                + [("• " + line, False) for line in KEYLESS_FEATURES] \
                + [(KEYLESS_MISSING, True),
                   ("Подключить: «Настройки» → «Войти через Steam» или «Импорт из Steam» на вкладке «Игры Steam».",
                    True)]:
            self.viewLayout.addWidget(wizard_text(text, self, caption))
        self.widget.setMinimumWidth(520)
        self.widget.setMaximumWidth(520)
        self.yesButton.setText("Добавить игру")
        self.cancelButton.setText("Понятно")


class GridKeyPanel(QWidget):
    """Ключ SteamGridDB: что он даёт, как его получить, поле и проверка. Стоит в мастере подключения
    (необязательный шаг) и в отдельном окне «Настройки» → «Ключ SteamGridDB».

    Ключ проверяется одним запросом к SteamGridDB и хранится зашифрованным в settings.json (как ключ Steam).
    checked(ключ) — проверен и сохранён; busyChanged(True/False) — идёт проверка.
    """

    checked = Signal(str)
    busyChanged = Signal(bool)

    def __init__(self, win, parent=None, in_wizard=False):
        super().__init__(parent)
        self.win = win
        self._closed = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(10)

        def text(value, caption=False, warning=False):
            label = wizard_text(value, self, caption, warning)
            layout.addWidget(label)
            return label

        self.note = text("", caption=True)  # в мастере: что уже готово перед этим шагом
        self.note.setTextColor(themeColor(), themeColor())
        self.note.hide()
        layout.addWidget(StrongBodyLabel("Ещё красивее — с ключом SteamGridDB", self))
        text("SteamGridDB — сайт, где игроки выкладывают картинки для игр. С ключом программа возьмёт оттуда "
             "то, чего нет в Steam: вертикальные обложки, фоны и логотипы на странице игры, живые фоны.")
        text("Без ключа — официальные картинки Steam, большинству игр их хватает. "
             + ("Шаг можно пропустить: «Настройки» → «Ключ SteamGridDB»." if in_wizard else "Ключ бесплатный."),
             caption=True)
        text("1. «Открыть страницу ключа» и войдите на SteamGridDB (можно через Steam).\n"
             "2. Нажмите «Generate API Key».\n"
             "3. Скопируйте ключ и вставьте сюда.")
        open_button = PushButton("Открыть страницу ключа", self, FIF.LINK)
        open_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(core.STEAMGRIDDB_KEY_PAGE)))
        layout.addWidget(open_button, 0, Qt.AlignLeft)
        self.key_edit = PasswordLineEdit(self)
        self.key_edit.setPlaceholderText("Ключ SteamGridDB")
        self.key_edit.setText(core.griddb_key())
        self.key_edit.returnPressed.connect(self.check)
        layout.addWidget(self.key_edit)
        self.bar = IndeterminateProgressBar(self)
        self.bar.hide()
        layout.addWidget(self.bar)
        self.status = text("", caption=True)
        self.status.hide()
        text("Ключ личный: он хранится только на этом ПК, зашифрованным, и уходит только в SteamGridDB.",
             caption=True, warning=True)
        layout.addStretch(1)

    def set_note(self, value):
        self.note.setText(value)
        self.note.setVisible(bool(value))

    def focus(self):
        self.key_edit.setFocus()

    def check(self):
        key = self.key_edit.text().strip()
        if not key:
            self._set_status("Сначала вставьте ключ — или пропустите этот шаг.", warning=True)
            return
        self.bar.show()
        self.status.hide()
        self.busyChanged.emit(True)
        worker = Worker(core.check_griddb_key, key, parent=self.win)  # окно могут закрыть раньше ответа
        worker.finished.connect(self._on_checked)
        worker.failed.connect(self._on_failed)
        worker.start()

    def _set_status(self, value, warning=False):
        self.status.setText(value)
        self.status.setTextColor(*(WARNING_TEXT if warning else (QColor(0, 0, 0, 160), QColor(255, 255, 255, 170))))
        self.status.show()

    def _on_checked(self, key):
        if self._closed:
            return
        self.bar.hide()
        self.busyChanged.emit(False)
        try:
            core.save_settings(griddb_api_key=key)
        except OSError as e:
            self._set_status(f"Не удалось сохранить ключ: {e}", warning=True)
            return
        core.log.info("Ключ SteamGridDB сохранён (зашифрованным)")
        self.checked.emit(key)

    def _on_failed(self, message):
        if self._closed:
            return
        self.bar.hide()
        self.busyChanged.emit(False)
        self._set_status(message.split(": ", 1)[-1] + ".", warning=True)

    def close_panel(self):
        self._closed = True  # опоздавший ответ проверки больше не нужен


class SteamGridDialog(MessageBoxBase):
    """«Настройки» → «Ключ SteamGridDB»: то же, что шаг мастера, отдельным окном."""

    def __init__(self, parent):
        super().__init__(parent)
        self.saved = False
        self.viewLayout.addWidget(SubtitleLabel("Ключ SteamGridDB", self))
        self.panel = GridKeyPanel(parent, self)
        if core.griddb_key():
            self.panel.set_note("Ключ уже сохранён. Вставьте новый, чтобы заменить его.")
        self.viewLayout.addWidget(self.panel)
        self.yesButton.setText("Проверить и сохранить")
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self.panel.check)
        self.panel.busyChanged.connect(self._on_busy)
        self.panel.checked.connect(self._on_saved)
        self.cancelButton.setText("Отмена")
        self.widget.setMinimumWidth(560)
        self.widget.setMaximumWidth(560)
        QTimer.singleShot(0, self.panel.focus)

    def _on_busy(self, busy):
        self.yesButton.setEnabled(not busy)
        self.yesButton.setText("Проверяю…" if busy else "Проверить и сохранить")

    def _on_saved(self, _key):
        self.saved = True
        self.accept()

    def done(self, code):
        self.panel.close_panel()
        super().done(code)


class SteamSetupDialog(MessageBoxBase):
    """Подключение к Steam: вход через сайт Steam во внешнем браузере, затем ключ Steam Web API.

    Пароль вводится только на сайте Steam в браузере пользователя — программа получает лишь SteamID,
    и Steam подтверждает его отдельным запросом (см. core.SteamLogin). Ключ пользователь создаёт сам
    и вставляет сюда, программа сразу проверяет его и хранит зашифрованным.

    Steam выдаёт ключ не всем аккаунтам. Тогда шаг «Без ключа» рассказывает, что работает и так, и спрашивает,
    можно ли запомнить SteamID. Запомнили — в следующий раз мастер откроется сразу на шаге ключа. Не запомнили —
    SteamID помнится до закрытия программы (MainWindow.session_steam_id), чтобы не водить по входу заново.
    Второй раз «Без ключа» с тем же аккаунтом ничего не спрашивает — просто закрывает мастер.
    """

    LOGIN, KEY, NOKEY, GRID, DONE = range(5)

    def __init__(self, parent):
        super().__init__(parent)
        self.win = parent
        settings = core.load_settings()
        self.had_key = bool(settings["steam_api_key"])  # ключ уже есть — «Без ключа» не предлагаем
        no_key = settings.get("steam_setup") == "no_key" and not self.had_key
        self.was_no_key = no_key  # раньше работали без ключа — в конце расскажем, что с ключом добавилось
        saved_id = settings["steam_id"] if no_key else ""  # вход с прошлого раза уже подтверждён Steam
        session_id = getattr(parent, "session_steam_id", "") if no_key else ""  # вход в этом запуске, не запомнен
        self.steam_id = saved_id or session_id
        self.remembered = bool(saved_id)
        self._repeat_id = self.steam_id  # «Без ключа» с этим аккаунтом уже выбирали — второй раз не спрашиваем
        self.session_id = ""  # не запомнили SteamID — программа помнит его до закрытия
        self.repeated = False
        self.names = {}  # SteamID → имя профиля Steam
        self.connected = False  # ключ проверен и сохранён
        self.no_key = False  # выбрали «Без ключа»
        # Нажали «Пропустить» на первом шаге. Мастер закрыли иначе (Alt+F4, Esc, закрыли программу) —
        # это не отказ: при следующем запуске мастер откроется снова
        self.skipped = False
        self.want_import = False
        self._login = None
        self._closed = False
        self._switch_from = ""  # «Сменить аккаунт»: с какого аккаунта уходим
        self._pending_id = ""
        # Необязательный шаг «ключ SteamGridDB» — после ключа Steam (или «Без ключа»), если ключа SteamGridDB ещё нет
        self.need_grid = not settings["griddb_api_key"]
        self.grid_saved = False
        self._after_grid = None  # "done" — дальше страница «Готово», "accept" — закрыть мастер

        self.viewLayout.addWidget(SubtitleLabel("Подключение к Steam", self))
        self.step_label = CaptionLabel("", self)
        self.viewLayout.addWidget(self.step_label)
        self.pages = QStackedWidget(self)
        self.pages.addWidget(self._login_page())
        self.pages.addWidget(self._key_page())
        self.pages.addWidget(self._nokey_page())
        self.grid_panel = GridKeyPanel(parent, in_wizard=True)
        self.grid_panel.busyChanged.connect(self._on_grid_busy)
        self.grid_panel.checked.connect(lambda _key: self._leave_grid(saved=True))
        self.pages.addWidget(self.grid_panel)
        self.pages.addWidget(self._done_page())
        self.viewLayout.addWidget(self.pages)

        # Что делают кнопки, решает шаг: войти, проверить ключ, запомнить SteamID, импортировать
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._on_primary)
        self.cancelButton.clicked.disconnect()
        self.cancelButton.clicked.connect(self._on_secondary)
        self.widget.setMinimumWidth(560)
        self.widget.setMaximumWidth(560)
        if self.steam_id:
            self._show_account(self.steam_id)
            self.previous_label.show()
            core.log.info("Мастер подключения: в прошлый раз ключа не было — открываю шаг ключа (SteamID %s)",
                          core.short_steam_id(self.steam_id))
            self._show_step(self.KEY)
        else:
            self.login_note.setVisible(no_key)
            self._show_step(self.LOGIN)

    # --- Аккаунт ---
    def _who(self, steam_id):
        """«Имя (SteamID …1234)» — имя, если уже узнали, иначе только последние цифры SteamID."""
        name = self.names.get(steam_id)
        return f"{name} (SteamID {core.short_steam_id(steam_id)})" if name else f"SteamID {core.short_steam_id(steam_id)}"

    def _show_account(self, steam_id):
        """Строка «Вы вошли в Steam»: сразу с SteamID, имя профиля подставляется, когда придёт."""
        self.account_label.setText(f"Вы вошли в Steam: {self.names.get(steam_id, '')} (SteamID {steam_id})"
                                   if self.names.get(steam_id) else f"Вы вошли в Steam: SteamID {steam_id}")
        if steam_id in self.names:
            return
        worker = Worker(core.steam_persona_name, steam_id, parent=self.win)  # окно могут закрыть раньше ответа
        worker.finished.connect(lambda name: self._on_persona(steam_id, name))
        worker.start()

    def _on_persona(self, steam_id, name):
        if self._closed or not name:
            return
        self.names[steam_id] = name
        if steam_id == self.steam_id:
            self._show_account(steam_id)
            if self.pages.currentIndex() == self.NOKEY:
                self._show_step(self.NOKEY)  # в вопросе про SteamID — тоже с именем

    # --- Шаги ---
    @staticmethod
    def _page():
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(10)
        return page, layout

    @staticmethod
    def _text(text, parent, caption=False, warning=False):
        return wizard_text(text, parent, caption, warning)

    def _login_page(self):
        page, layout = self._page()
        self.login_note = self._text(
            "В прошлый раз Steam не выдал ключ, а аккаунт не запомнен — поэтому снова вход. Ключа всё ещё нет? "
            "На следующем шаге снова будет «Без ключа».", page, warning=True)
        self.login_note.hide()
        layout.addWidget(self.login_note)
        layout.addWidget(self._text(
            "Войдите в Steam — в вашем браузере откроется официальная страница входа. Программа возьмёт из Steam "
            "список ваших игр.", page))
        layout.addWidget(self._text(
            "Пароль и коды Steam Guard вводятся только на сайте Steam. Программа получает лишь номер аккаунта "
            "(SteamID).", page, caption=True))
        layout.addWidget(self._text(
            "«Sign into 127.0.0.1» на странице Steam — это сама программа на вашем ПК, а не чужой сайт.",
            page, caption=True))
        layout.addWidget(self._text(
            "Не проходит вход по QR-коду или Steam Guard? Отключите VPN или прокси и откройте страницу входа "
            "ещё раз.", page, caption=True))
        self.login_bar = IndeterminateProgressBar(page)
        self.login_bar.hide()
        self.login_status = self._text("", page, caption=True)
        self.login_status.hide()
        self.reopen_button = TransparentPushButton("Открыть страницу входа ещё раз", page, FIF.LINK)
        self.reopen_button.hide()
        self.reopen_button.clicked.connect(self._open_login_page)
        # Смена аккаунта: браузер помнит вход, поэтому сначала выйти из Steam на его сайте
        self.steam_site_button = TransparentPushButton("Открыть сайт Steam в браузере", page, FIF.GLOBE)
        self.steam_site_button.hide()
        self.steam_site_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://store.steampowered.com/")))
        self.same_button = TransparentPushButton("", page, FIF.ACCEPT)
        self.same_button.hide()
        self.same_button.clicked.connect(lambda: self._use_account(self._pending_id))
        layout.addWidget(self.login_bar)
        layout.addWidget(self.login_status)
        layout.addWidget(self.reopen_button, 0, Qt.AlignLeft)
        layout.addWidget(self.steam_site_button, 0, Qt.AlignLeft)
        layout.addWidget(self.same_button, 0, Qt.AlignLeft)
        layout.addStretch(1)
        return page

    def _key_page(self):
        page, layout = self._page()
        self.account_label = StrongBodyLabel("", page)
        layout.addWidget(self.account_label)
        other = TransparentPushButton("Не ваш аккаунт? Сменить", page, FIF.PEOPLE)
        other.setToolTip("Как войти в Steam другим аккаунтом — браузер помнит прошлый вход")
        other.clicked.connect(self._login_again)
        layout.addWidget(other, 0, Qt.AlignLeft)
        self.previous_label = self._text(
            "В прошлый раз Steam не выдал ключ этому аккаунту. Появился — вставьте ниже, нет — «Без ключа».",
            page, warning=True)
        self.previous_label.hide()
        layout.addWidget(self.previous_label)
        layout.addWidget(self._text(
            "Нужен ваш ключ Steam Web API — с ним программа читает список игр. Выдаёт его только сам Steam:", page))
        layout.addWidget(self._text(
            "1. «Открыть страницу ключа» — откроется в том же браузере.\n"
            "2. В «Domain Name» впишите localhost, отметьте согласие и нажмите «Register». Попросит "
            "подтверждение в приложении Steam — подтвердите.\n"
            "3. Скопируйте строку после «Key» и вставьте сюда.", page))
        open_button = PushButton("Открыть страницу ключа", page, FIF.LINK)
        open_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(core.STEAM_API_KEY_PAGE)))
        layout.addWidget(open_button, 0, Qt.AlignLeft)
        self.key_edit = PasswordLineEdit(page)
        self.key_edit.setPlaceholderText("Ключ: 32 знака из цифр и букв A–F")
        self.key_edit.returnPressed.connect(self._on_primary)
        layout.addWidget(self.key_edit)
        self.key_bar = IndeterminateProgressBar(page)
        self.key_bar.hide()
        self.key_status = self._text("", page, caption=True)
        self.key_status.hide()
        layout.addWidget(self.key_bar)
        layout.addWidget(self.key_status)
        layout.addWidget(self._text(
            "Никому не сообщайте ключ: кто его просит — мошенник. Программа хранит ключ только на этом ПК, "
            "зашифрованным.", page, caption=True, warning=True))
        layout.addWidget(self._text(
            "Steam выдаёт ключ не всем — например, если на аккаунте ещё нет игр («You will be granted access…»). "
            "Тогда нажмите «Без ключа».", page, caption=True))
        layout.addStretch(1)
        return page

    def _nokey_page(self):
        page, layout = self._page()
        layout.addWidget(StrongBodyLabel("Программа работает и без ключа", page))
        for line in KEYLESS_FEATURES:
            layout.addWidget(self._text("• " + line, page))
        layout.addWidget(self._text(KEYLESS_MISSING, page, caption=True))
        self.remember_text = self._text("", page)
        layout.addWidget(self.remember_text)
        layout.addWidget(self._text(
            "Ключ можно добавить позже: «Настройки» → «Войти через Steam».", page, caption=True))
        back = TransparentPushButton("Назад к ключу", page, FIF.LEFT_ARROW)
        back.clicked.connect(lambda: self._show_step(self.KEY))
        layout.addWidget(back, 0, Qt.AlignLeft)
        layout.addStretch(1)
        return page

    def _done_page(self):
        page, layout = self._page()
        self.done_title = StrongBodyLabel("", page)
        self.done_text = self._text("", page)
        layout.addWidget(self.done_title)
        layout.addWidget(self.done_text)
        self.private_text = self._text(
            "Steam не показал игры: в приватности профиля скрыта «Игровая информация». Сделайте её открытой — "
            "и импорт заработает.", page, caption=True, warning=True)
        self.private_button = PushButton("Открыть настройки приватности", page, FIF.LINK)
        self.private_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(core.STEAM_PRIVACY_PAGE)))
        layout.addWidget(self.private_text)
        layout.addWidget(self.private_button, 0, Qt.AlignLeft)
        layout.addStretch(1)
        return page

    def _show_step(self, step):
        self.pages.setCurrentIndex(step)
        total = 3 if self.need_grid else 2
        grid_label = ("Шаг 3 из 3 — картинки SteamGridDB (необязательно)" if self._after_grid == "done"
                      else "Картинки SteamGridDB (необязательно)")
        self.step_label.setText((f"Шаг 1 из {total} — вход в Steam", f"Шаг 2 из {total} — ключ Steam Web API",
                                 "Без ключа", grid_label, "Готово")[step])
        self.yesButton.setText(("Войти через Steam", "Проверить ключ", "Запомнить SteamID", "Проверить и сохранить",
                                "Импортировать игры")[step])
        self.yesButton.setEnabled(True)
        self.cancelButton.setText(("Пропустить", "Отмена" if self.had_key else "Без ключа", "Не запоминать",
                                   "Пропустить", "Позже")[step])
        self.cancelButton.setToolTip("")
        if step == self.GRID:
            self.grid_panel.focus()
            self.cancelButton.setToolTip("Без ключа SteamGridDB — картинки только из Steam. Добавить потом: "
                                         "«Настройки» → «Ключ SteamGridDB»")
        elif step == self.KEY:
            self.key_edit.setFocus()
            self.cancelButton.setToolTip("Ключа по-прежнему нет — закрыть мастер, программа работает как раньше"
                                         if self._known_no_key() else "")
        elif step == self.NOKEY:
            self.remember_text.setText(
                f"Запомнить аккаунт ({self._who(self.steam_id)}) на этом ПК? Это только номер — не пароль и не "
                "ключ. По нему программа проверит, что в клиент Steam вошли вы, и разделит саундтреки по "
                "аккаунтам. Стереть — «Настройки» → «Удалить ключ и выйти». Не запомните — программа забудет его "
                "при закрытии.")

    def _known_no_key(self):
        """«Без ключа» с этим аккаунтом уже выбирали — второй раз ничего не спрашиваем."""
        return bool(self._repeat_id) and self.steam_id == self._repeat_id

    def _on_primary(self):
        step = self.pages.currentIndex()
        if step == self.LOGIN:
            self._start_login()
        elif step == self.KEY:
            self._check_key()
        elif step == self.NOKEY:
            self._finish_no_key(remember=True)
        elif step == self.GRID:
            self.grid_panel.check()
        else:
            self.want_import = True
            self.accept()

    def _on_secondary(self):
        step = self.pages.currentIndex()
        if step == self.KEY and not self.had_key:
            if self._known_no_key():
                self._close_no_key()
            else:
                self._show_step(self.NOKEY)
        elif step == self.NOKEY:
            self._finish_no_key(remember=False)
        elif step == self.GRID:
            self._leave_grid(saved=False)
        else:
            self.skipped = step == self.LOGIN  # «Пропустить»; на остальных шагах тут «Отмена» и «Позже»
            self.reject()

    # --- Ключ SteamGridDB ---
    def _open_grid(self, after, note):
        """Необязательный шаг SteamGridDB, если ключа ещё нет; иначе сразу дальше."""
        self._after_grid = after
        if not self.need_grid:
            self._leave_grid(saved=False)
            return
        self.grid_panel.set_note(note)
        self._show_step(self.GRID)

    def _on_grid_busy(self, busy):
        self.yesButton.setEnabled(not busy)
        self.yesButton.setText("Проверяю…" if busy else "Проверить и сохранить")
        self.cancelButton.setEnabled(not busy)

    def _leave_grid(self, saved):
        self.cancelButton.setEnabled(True)
        if saved:
            self.grid_saved = True
            core.log.info("Мастер подключения: ключ SteamGridDB добавлен")
        elif self.need_grid:
            core.log.info("Мастер подключения: шаг SteamGridDB пропущен")
        if self._after_grid == "done":
            if saved:
                self.done_text.setText(self.done_text.text() + "\n\nКлюч SteamGridDB сохранён.")
            self._show_step(self.DONE)
        else:
            self.accept()

    def _login_again(self):
        """«Сменить аккаунт»: страница входа Steam сама откроет тот аккаунт, что помнит браузер, —
        поэтому объясняем, как сначала выйти из него на сайте Steam."""
        self._switch_from, self.steam_id = self.steam_id, ""
        self.previous_label.hide()
        self.login_status.hide()
        self.same_button.hide()
        self.login_note.setText(
            f"Браузер помнит вход, поэтому страница Steam снова откроет {self._who(self._switch_from)}. Сначала "
            f"выйдите: сайт Steam → имя аккаунта справа вверху → «Выйти из аккаунта». Потом — «Войти через Steam».")
        self.login_note.show()
        self.steam_site_button.show()
        self._show_step(self.LOGIN)

    def _use_account(self, steam_id):
        self._switch_from = ""
        self.same_button.hide()
        self.steam_site_button.hide()
        self.login_status.hide()
        self.login_note.hide()
        self.steam_id = steam_id
        self.previous_label.setVisible(self._known_no_key())
        self._show_account(steam_id)
        self._show_step(self.KEY)

    def _close_no_key(self):
        """Ключа по-прежнему нет, а «Без ключа» с этим аккаунтом уже выбирали: настройки не трогаем."""
        self.no_key = self.repeated = True
        self.session_id = "" if self.remembered else self.steam_id
        core.log.info("Мастер подключения: ключа по-прежнему нет — закрываю, всё остаётся как было")
        self.accept()

    def _finish_no_key(self, remember):
        try:
            core.save_settings(steam_setup="no_key", steam_id=self.steam_id if remember else "")
        except OSError as e:
            notify("error", self.win, "Не удалось сохранить настройки", str(e))
            return
        self.no_key = True
        self.session_id = "" if remember else self.steam_id
        core.log.info("Steam без ключа: SteamID %s", core.short_steam_id(self.steam_id) if remember
                      else "не запомнен — пользователь отказался, помню до закрытия программы")
        self._open_grid("accept", "✓ Готово: программа работает без ключа Steam. Остался один необязательный шаг.")

    # --- Вход ---
    def _start_login(self):
        if self._login:
            return
        try:
            self._login = core.SteamLogin()
        except OSError as e:
            self._set_login_status(f"Не удалось подготовить вход: {e}", warning=True)
            return
        core.log.info("Вход через Steam: открываю страницу входа во внешнем браузере")
        self._open_login_page()
        self.yesButton.setEnabled(False)
        self.yesButton.setText("Жду вход в браузере…")
        self.login_bar.show()
        self.reopen_button.show()
        self._set_login_status("Войдите на странице Steam — программа продолжит сама.")
        worker = Worker(self._login.wait, lambda: self._closed, parent=self.win)
        worker.finished.connect(self._on_login)
        worker.failed.connect(self._on_login_failed)
        worker.start()

    def _open_login_page(self):
        if self._login:
            QDesktopServices.openUrl(QUrl(self._login.url()))

    def _set_login_status(self, text, warning=False):
        self.login_status.setText(text)
        if warning:
            self.login_status.setTextColor(*WARNING_TEXT)
        else:
            self.login_status.setTextColor(QColor(0, 0, 0, 160), QColor(255, 255, 255, 170))
        self.login_status.show()

    def _reset_login(self):
        self._login = None
        self.login_bar.hide()
        self.reopen_button.hide()
        self.yesButton.setEnabled(True)
        self.yesButton.setText("Войти через Steam")

    def _on_login(self, steam_id):
        if self._closed or not steam_id:
            return
        self._reset_login()
        self.raise_()
        self.activateWindow()  # пользователь вернётся из браузера — окно уже на следующем шаге
        if self._switch_from and steam_id == self._switch_from:
            # Хотели сменить аккаунт, а браузер снова вошёл прежним — не идём дальше молча
            self._pending_id = steam_id
            self._set_login_status(f"Steam снова вошёл аккаунтом {self._who(steam_id)}: браузер всё ещё "
                                   f"помнит его. Выйдите из него на сайте Steam и нажмите «Войти через Steam» "
                                   f"ещё раз — или продолжайте с этим аккаунтом.", warning=True)
            self.same_button.setText(f"Продолжить с аккаунтом {self.names.get(steam_id) or core.short_steam_id(steam_id)}")
            self.same_button.show()
            return
        self._use_account(steam_id)

    def _on_login_failed(self, message):
        if self._closed:
            return
        self._reset_login()
        self._set_login_status("Не получилось войти: " + message.split(": ", 1)[-1] + ".", warning=True)

    # --- Ключ ---
    def _check_key(self):
        key = self.key_edit.text().strip()
        if not core.STEAM_KEY_RE.fullmatch(key):
            self._set_key_status("Ключ — это 32 знака из цифр и букв A–F. Скопируйте его со страницы целиком.",
                                 warning=True)
            return
        self.yesButton.setEnabled(False)
        self.yesButton.setText("Проверяю…")
        self.key_bar.show()
        self.key_status.hide()
        worker = Worker(core.check_steam_key, key, self.steam_id, parent=self.win)
        worker.finished.connect(lambda info: self._on_key_checked(key, info))
        worker.failed.connect(self._on_key_failed)
        worker.start()

    def _set_key_status(self, text, warning=False):
        self.key_status.setText(text)
        self.key_status.setTextColor(*(WARNING_TEXT if warning else (QColor(0, 0, 0, 160), QColor(255, 255, 255, 170))))
        self.key_status.show()

    def _end_key_check(self):
        self.key_bar.hide()
        self.yesButton.setEnabled(True)
        self.yesButton.setText("Проверить ключ")

    def _on_key_failed(self, message):
        if self._closed:
            return
        self._end_key_check()
        self._set_key_status(message.split(": ", 1)[-1] + ".", warning=True)

    def _on_key_checked(self, key, info):
        if self._closed:
            return
        self._end_key_check()
        try:
            core.save_settings(steam_api_key=key, steam_id=self.steam_id, steam_setup="done")
        except OSError as e:
            self._set_key_status(f"Не удалось сохранить ключ: {e}", warning=True)
            return
        self.connected = True
        core.log.info("Steam подключён: SteamID %s", core.short_steam_id(self.steam_id))
        name = f" — {info['name']}" if info.get("name") else ""
        self.done_title.setText(f"Steam подключён{name}")
        if info["private"]:
            self.done_text.setText("Ключ работает и сохранён.")
        else:
            # Ключ Steam Web API видит только ваши собственные игры — семейные и саундтреки Steam показывает
            # после входа в магазин, а он предлагается уже в окне импорта
            self.done_text.setText(
                f"Ваших игр в Steam: {info['games']} — пока это только купленные вами. Игры семейной группы и "
                "саундтреки появятся после входа в магазин Steam: окно импорта предложит войти («Войти и "
                "проверить»).\n\n«Импортировать игры» — " + ("откроет окно импорта с прошлым выбором."
                                                            if core.load_settings().get("import_done") else
                                                            "добавить все игры или только из выбранных коллекций."))
        if self.was_no_key:
            self.done_text.setText(self.done_text.text() + (
                "\n\nС ключом добавились импорт всей библиотеки и коллекций, «Синхронизировать» на вкладке "
                "«Игры Steam» и достижения в карточке игры. Уже добавленные игры останутся."))
        self.private_text.setVisible(info["private"])
        self.private_button.setVisible(info["private"])
        self._open_grid("done", f"✓ Steam подключён{name}: ключ проверен и сохранён. Остался один необязательный шаг.")

    def reject(self):
        self._closed = True  # вход в браузере, если он ещё ждёт, прекращается
        self.grid_panel.close_panel()
        super().reject()


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import notify
    from .media import ImageLoader
