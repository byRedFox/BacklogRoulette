"""Страницы «Нативные ИИ порты» и «Дисковые игры».

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import os
import time
from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
    QStackedWidget, QVBoxLayout, QWidget
)
from qfluentwidgets import (
    Action, CaptionLabel, FluentIcon as FIF, ListWidget, PrimaryPushButton, PushButton, RoundMenu, SearchLineEdit,
    SubtitleLabel, TitleLabel, TransparentToggleToolButton
)
import core

from ._base import SmoothScrollDelegate, Worker

class NativePortsPage(QWidget):
    """Вкладка «Нативные ИИ порты»: порты и другие игры, которые уже стоят на ПК и запускаются своим .exe.

    Добавить — папкой, где у каждого порта своя папка, или по одному. Плитка с обложками, правый клик, двойной
    клик — запуск. Страница порта — по клику «Открыть страницу». Обновления проверяются на GitHub сами.
    Вкладка «Дисковые игры» — та же самая, только со своим списком, своей папкой и без GitHub (DiscGamesPage).
    """

    OBJECT_NAME = "nativePortsPage"
    LIBRARY = "ports"  # список на главном окне: win.ports
    ROOT_SETTING = "ports_root"
    GITHUB = True
    KIND = "port"  # вид игр в списке (core.OWN_KINDS)
    LAUNCH = True  # игры запускаются на этом ПК (у игр XBOX — нет)
    EXTRA_FIELDS = ()  # поля новой игры сверх папки и файла запуска (у игр для эмулятора — образ и консоль)
    T = {
        "title": "Нативные ИИ порты",
        "empty_title": "Порты и игры, которые уже стоят на ПК",
        "empty_text": "Фанатские порты (Ship of Harkinian, OpenMW и другие) и любые игры, которые запускаются своим "
                      ".exe. Укажите папку, в которой у каждой игры своя папка, — программа найдёт файлы запуска. "
                      "Обложки, фоны и логотипы — из SteamGridDB, а по ссылке на проект на GitHub программа "
                      "сообщит о новой версии.",
        "root_button": "Добавить папку с портами",
        "add_button": "Добавить порт",
        "add_title": "Добавить порт",
        "one_folder": "Папка порта — где лежит сама игра",
        "count": "Портов: {n}",
        "none": "Портов пока нет",
        "scan_busy": "Ищу порты…",
        "scan_title": "Найдены порты",
        "nothing_new": "Новых портов не нашлось",
        "all_known": "Все порты из этой папки уже в списке ({n}).",
        "add_busy": "Добавляю порты…",
        "added": "Добавлено портов: {n}",
        "not_added": "Порты не добавлены",
        "already": "Этот порт уже в списке",
        "no_folder": "Папки порта нет",
        "no_folder_text": "Порт перенесли или удалили. Укажите новую: «Изменить…».",
        "root_missing": "Папки с портами нет",
        "root_missing_text": "Выберите её заново: «Добавить папку с портами».",
        "saved": "Порт сохранён",
        "removed": "Убрано портов: {n}",
        "remove_confirm": "{names} — портов: {n}. Сами файлы на диске останутся, программа их не трогает.",
        "remove_tip": "Сами файлы порта на диске останутся",
        "edit_tip": "Название, папка, файл запуска и ссылка на GitHub",
        "exe_missing": "«{name}»: {exe} не найден — порт перенесли или удалили. Укажите новое место: «Изменить…».",
        "exe_changed": "«{name}»: {exe} — уже не тот файл, что был при добавлении порта. Если вы обновили порт — "
                       "всё в порядке. Если нет — файл мог заменить кто-то другой, и запускать его не стоит."
                       "\n\nЗапустить?",
        "not_launched": "Порт не запустился",
        "back": "К портам",
    }

    def __init__(self, window):
        super().__init__()
        self.setObjectName(self.OBJECT_NAME)
        self.win = window
        self._checking = False
        T = self.T

        # Список
        self.list_view = QWidget(self)
        self.title = TitleLabel(T["title"], self.list_view)
        self.count_label = CaptionLabel("", self.list_view)
        self.search = SearchLineEdit(self.list_view)
        self.search.setPlaceholderText("Поиск по названию")
        self.search.textChanged.connect(self.refresh)
        self.thumbs = CoverThumbs(CoverTileDelegate.COVER, self)
        self.grid = QListWidget(self.list_view)
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setSpacing(4)
        self.grid.setFrameShape(QFrame.NoFrame)
        self.grid.setMouseTracking(True)
        self.grid.viewport().setMouseTracking(True)
        self.grid.viewport().setAttribute(Qt.WA_Hover)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.grid.verticalScrollBar().setSingleStep(30)
        self.grid.setItemDelegate(PortTileDelegate(self.thumbs, self.grid))
        self.grid.setStyleSheet("QListWidget {background: transparent; border: none; outline: none}")
        if SmoothScrollDelegate:
            self._grid_scroll = SmoothScrollDelegate(self.grid)
        self.thumbs.updated = self.grid.viewport().update
        # Как на вкладке «Игры Steam»: списком или плиткой, выбор запоминается
        self.list = ListWidget(self.list_view)
        for view in (self.list, self.grid):
            view.setSelectionMode(QAbstractItemView.ExtendedSelection)
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(lambda pos, v=view: self.show_menu(v, pos))
            # Двойной щелчок — страница игры (как на «Играх Steam» и в коллекциях); запуск — с неё или из меню
            view.itemDoubleClicked.connect(lambda item: self.open_from_list(self.port_of(item)))
        self.views = QStackedWidget(self.list_view)
        self.views.addWidget(self.list)
        self.views.addWidget(self.grid)
        self.list_button = TransparentToggleToolButton(FIF.MENU, self.list_view)
        self.list_button.setToolTip("Списком")
        self.list_button.clicked.connect(lambda: self.set_view("list"))
        self.grid_button = TransparentToggleToolButton(FIF.PHOTO, self.list_view)
        self.grid_button.setToolTip("Плиткой с обложками")
        self.grid_button.clicked.connect(lambda: self.set_view("grid"))
        self.sort_box = make_sort_box(self.list_view, self.SORTS, f"{self.LIBRARY}_sort", self.refresh)
        self.search_box = QWidget(self.list_view)
        search_row = QHBoxLayout(self.search_box)
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.setSpacing(6)
        search_row.addWidget(self.search, 1)
        search_row.addSpacing(6)
        search_row.addWidget(self.sort_box)
        search_row.addSpacing(6)
        search_row.addWidget(self.list_button)
        search_row.addWidget(self.grid_button)

        # Пусто — объясняем, что это за раздел
        self.empty_box = QWidget(self.list_view)
        empty = QVBoxLayout(self.empty_box)
        empty.addStretch(1)
        empty_title = SubtitleLabel(T["empty_title"], self.empty_box)
        empty_text = plain_label(T["empty_text"], self.empty_box)
        empty_text.setAlignment(Qt.AlignCenter)
        # С переносом строк и выравниванием по центру Qt даёт надписи высоту по своей прикидке, и конец текста
        # обрезался. Поэтому ширину и высоту считаем сами — под окно (_fit_empty_text)
        self.empty_text = empty_text
        empty.addWidget(empty_title, 0, Qt.AlignHCenter)
        empty.addWidget(empty_text, 0, Qt.AlignHCenter)
        empty.addStretch(1)

        self.root_button = PrimaryPushButton(T["root_button"], self.list_view,
                                             fluent_icon("FOLDER_ADD", FIF.FOLDER))
        self.root_button.setToolTip("Папка, в которой у каждой игры своя папка. Ничего не запускается — "
                                    "программа только смотрит, какие .exe там лежат")
        self.root_button.clicked.connect(self.add_root)
        self.rescan_button = PushButton("Найти новые", self.list_view, FIF.SYNC)
        self.rescan_button.clicked.connect(self.find_new)
        self.add_button = PushButton(T["add_button"], self.list_view, FIF.ADD)
        self.add_button.clicked.connect(self.add_one)
        self.updates_button = PushButton("Проверить обновления", self.list_view, FIF.UPDATE)
        self.updates_button.setToolTip("Спросить GitHub о новых версиях всех портов со ссылкой на проект")
        self.updates_button.clicked.connect(lambda: self.check_updates(force=True))
        self.delete_button = PushButton("Убрать выбранные", self.list_view, FIF.DELETE)
        self.delete_button.setToolTip("Убрать из списка — " + T["remove_tip"][:1].lower() + T["remove_tip"][1:])
        self.delete_button.clicked.connect(self.remove_selected)
        # Кнопки — по левому краю; в узком окне (половина экрана) переносятся на вторую строку, а не сжимаются
        buttons_box = QWidget(self.list_view)
        buttons = CenteredFlowLayout(buttons_box, spacing=12, center=False)
        for button in (self.root_button, self.rescan_button, self.add_button, self.updates_button,
                       self.delete_button):
            buttons.addWidget(button)
        self.buttons = buttons

        list_layout = QVBoxLayout(self.list_view)
        list_layout.setContentsMargins(36, 20, 36, 28)
        list_layout.setSpacing(12)
        list_layout.addWidget(self.title)
        # Под заголовком: число игр, а если на GitHub вышли новые версии — тот же значок, что на обложке,
        # и «Есть обновления» (сколько и как скачать — в подсказке)
        self.update_icon = QLabel(self.list_view)
        self.update_note = CaptionLabel("Есть обновления", self.list_view)
        count_row = QHBoxLayout()
        count_row.setContentsMargins(0, 0, 0, 0)
        count_row.setSpacing(6)
        count_row.addWidget(self.count_label)
        count_row.addSpacing(10)
        count_row.addWidget(self.update_icon)
        count_row.addWidget(self.update_note)
        count_row.addStretch(1)
        list_layout.addLayout(count_row)
        list_layout.addWidget(self.search_box)
        list_layout.addWidget(self.views, 1)
        list_layout.addWidget(self.empty_box, 1)
        list_layout.addWidget(buttons_box)

        # Страница порта
        self.page = PortPage(self)
        self.stack = QStackedWidget(self)
        self.stack.addWidget(self.list_view)
        self.stack.addWidget(self.page)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.stack)
        self.mini = MiniPlayerSpot(self, self.title)
        # Выделили игры — за списком их обложки под матовым стеклом (у страницы игры своя подложка)
        self.backdrop = SelectionBackdrop(self.list_view)
        for view in (self.list, self.grid):
            view.itemSelectionChanged.connect(self._on_selection)

        escape = QShortcut(QKeySequence(Qt.Key_Escape), self)
        escape.setContext(Qt.WidgetWithChildrenShortcut)
        escape.activated.connect(self._on_escape)
        self.win.portsChanged.connect(self._remember_art_source)
        self.win.portsChanged.connect(self.refresh)
        self.win.covers.coverReady.connect(self.cover_changed)
        view = core.load_settings().get(f"{self.LIBRARY}_view", "grid")
        self.set_view(view if view in ("list", "grid") else "grid", save=False)
        self._remember_art_source()
        self.refresh()

    def _remember_art_source(self):
        """Игра XBOX, связанная со Steam (и ещё не с магазином Microsoft), — оформление по номеру Steam, его же
        выбирали стрелками. Отметка art_steam: потом связали с магазином Microsoft — фон и логотип прежние.
        Связали со Steam игру, которая уже из магазина, — отметки нет: оформление по названию, как было
        (см. core.art_identity). Отметка сохранится в файл вместе со следующим изменением списка."""
        if self.KIND != "xbox":
            return
        for port in self.lib.ports:
            if not port.get("appid"):
                port.pop("art_steam", None)
            elif not port.get("ms_id"):
                port["art_steam"] = True

    SORTS = ("name", "name_desc", "new", "old", "played", "recent")

    def _on_selection(self):
        self.backdrop.set_names([item.data(Qt.UserRole) for item in self.current_view().selectedItems()])

    def set_view(self, view, save=True):
        self.views.setCurrentWidget(self.grid if view == "grid" else self.list)
        self.list_button.setChecked(view == "list")
        self.grid_button.setChecked(view == "grid")
        self._on_selection()
        if save:
            core.save_settings(**{f"{self.LIBRARY}_view": view})
            core.log.info("Вкладка «%s»: вид — %s", self.T["title"], "плиткой" if view == "grid" else "списком")

    def current_view(self):
        return self.views.currentWidget()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.mini.place()
        self._fit_empty_text()

    def _fit_empty_text(self):
        """Пояснение на пустой вкладке: до 560 точек в ширину (уже — если окно узкое) и ровно той высоты,
        сколько строк получилось, — чтобы конец текста не обрезался ни на весь экран, ни на половину."""
        label = self.empty_text
        width = max(240, min(560, self.width() - 2 * 36 - 24))
        rect = QFontMetrics(label.font()).boundingRect(QRect(0, 0, width, 10000),
                                                       int(Qt.AlignCenter | Qt.TextWordWrap), label.text())
        label.setFixedSize(width, rect.height() + 6)

    # --- Список ---
    @property
    def lib(self):
        """Свой список: порты или дисковые игры (core.PortLibrary)."""
        return getattr(self.win, self.LIBRARY)

    def save(self):
        return self.win.save_ports(self.lib)

    def refresh(self):
        ports = self.lib.ports
        query = self.search.text().casefold().strip()
        selected = {item.data(Qt.UserRole + 1) for item in self.current_view().selectedItems()}
        self.list.clear()
        self.grid.clear()
        tile = CoverTileDelegate.COVER
        tracker = self.win.play_tracker
        for port in sort_games(ports, self.sort_box.mode()):
            if query and query not in port["name"].casefold():
                continue
            update = core.port_has_update(port) and not port.get("completed_at")
            details = []
            if self.KIND == "emu":
                details.append(core.emu_system_title(port.get("system") or "other"))
            elif self.KIND == "xbox" and port.get("game_pass"):
                details.append("Game Pass")
            if tracker.playing(port):
                details.append("играете сейчас")
            elif port.get("playtime"):
                details.append("наиграно " + core.playtime_text(port["playtime"]))
            if port.get("completed_at"):
                details.append(completed_text(port))
            if update:
                details.append(f"новая версия {port['latest']['tag']}")
            for view in (self.list, self.grid):
                text = port["name"] + (f"   ·   {', '.join(details)}" if details else "")
                item = QListWidgetItem(text if view is self.list else "")
                item.setData(Qt.UserRole, port["name"])
                item.setData(Qt.UserRole + 1, port["id"])
                item.setToolTip(port["name"] + "".join(f"\n{d[:1].upper()}{d[1:]}" for d in details))
                if view is self.grid:
                    item.setData(PortTileDelegate.UPDATE_ROLE, update)
                    item.setData(PortTileDelegate.COMPLETED_ROLE, bool(port.get("completed_at")))
                    item.setData(CoverTileDelegate.FRAME_ROLE, cover_frame(port))
                    item.setSizeHint(QSize(tile.width() + 2 * CoverTileDelegate.PAD,
                                           tile.height() + CoverTileDelegate.TEXT_H + 2 * CoverTileDelegate.PAD))
                view.addItem(item)
                item.setSelected(port["id"] in selected)
        updates = sum(core.port_has_update(p) and not p.get("completed_at") for p in ports)
        completed = sum(bool(p.get("completed_at")) for p in ports)
        text = self.T["count"].format(n=len(ports)) if ports else self.T["none"]
        total = sum(p.get("playtime") or 0 for p in ports)
        if total >= 60:
            text += f" · наиграно всего: {core.playtime_text(total)}"
        if completed:
            text += f" · пройдено: {completed}"
        self.count_label.setText(text)
        self.update_icon.setVisible(bool(updates))
        self.update_note.setVisible(bool(updates))
        if updates:  # значок — заново: цвет темы могли сменить
            self.update_icon.setPixmap(PortTileDelegate.update_badge_pixmap(18, self.devicePixelRatioF()))
            games = "игры" if updates % 10 == 1 and updates % 100 != 11 else "игр"  # «у 1 игры», «у 2 игр»
            tip = (f"Новая версия на GitHub вышла у {updates} {games} — на их обложках такая же стрелка. "
                   "Скачать — правый клик по игре → «Скачать обновление»")
            self.update_icon.setToolTip(tip)
            self.update_note.setToolTip(tip)
        self.views.setVisible(bool(ports))
        self.search_box.setVisible(bool(ports))
        self.empty_box.setVisible(not ports)
        self.delete_button.setVisible(bool(ports))
        self.updates_button.setVisible(self.GITHUB and any(p.get("repo") for p in ports))
        self.rescan_button.setVisible(bool(core.load_settings().get(self.ROOT_SETTING)))
        self.buttons.invalidate()
        if self.page.port is not None:
            if any(p is self.page.port for p in ports):
                self.page.refresh()
            elif self.stack.currentWidget() is self.page:
                self.show_list()  # игру убрали из списка

    def port_of(self, item):
        return self.lib.find(item.data(Qt.UserRole + 1)) if item else None

    def cover_changed(self, name):
        self.thumbs.forget(name)
        self.grid.viewport().update()
        self.backdrop.refresh(name)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.mini.place)
        self._fit_empty_text()
        ratio = self.devicePixelRatioF()
        if ratio != self.thumbs.ratio:
            self.thumbs.ratio = ratio
            self.thumbs.clear()

    def _on_escape(self):
        if self.stack.currentWidget() is self.page:
            self.show_list()
        elif self.search.hasFocus() and self.search.text():
            self.search.clear()
        else:
            for view in (self.list, self.grid):
                view.clearSelection()

    def show_menu(self, view, pos):
        item = view.itemAt(pos)
        port = self.port_of(item)
        if not port:
            return
        if not item.isSelected():
            view.clearSelection()
            item.setSelected(True)
        menu = RoundMenu(parent=self)
        completed = bool(port.get("completed_at"))
        play = Action(FIF.PLAY, "Играть", menu)
        play.triggered.connect(lambda: self.launch(port))
        page = Action(FIF.GAME, "Открыть страницу", menu)
        page.triggered.connect(lambda: self.open_from_list(port))
        folder = Action(FIF.FOLDER, "Папка с игрой" if self.KIND == "emu" else "Открыть папку", menu)
        folder.triggered.connect(lambda: self.open_folder(port))
        if not self.LAUNCH:
            menu.addAction(page)
        else:
            menu.addActions([page, folder] if completed else [play, page, folder])
        if core.port_has_update(port) and not completed:
            release = Action(FIF.DOWNLOAD, f"Скачать обновление {port['latest']['tag']}", menu)
            release.triggered.connect(lambda: self.open_release(port))
            done = Action(FIF.ACCEPT, "Я обновил", menu)
            done.triggered.connect(lambda: self.mark_updated(port))
            menu.addActions([release, done])
        if completed:
            replay = Action(FIF.SYNC, "Вернуть в игру", menu)
            replay.triggered.connect(lambda: self.unmark_completed(port))
            menu.addAction(replay)
        else:
            complete = Action(trophy_icon(), "Отметить пройденной", menu)
            complete.triggered.connect(lambda: self.mark_completed(port))
            menu.addAction(complete)
        menu.addSeparator()
        edit = Action(fluent_icon("EDIT", FIF.SETTING), "Изменить…", menu)
        edit.setToolTip(self.T["edit_tip"])
        edit.triggered.connect(lambda: self.edit(port))
        own_cover = Action(FIF.PHOTO, "Своя обложка…", menu)
        own_cover.triggered.connect(lambda: self.win.library_page.choose_cover(port))
        menu.addActions([edit, own_cover])
        if self.KIND == "xbox":
            game_pass = Action(fluent_icon("TAG", FIF.ACCEPT),
                               "Убрать Game Pass" if port.get("game_pass") else "Отметить Game Pass", menu)
            game_pass.triggered.connect(lambda: self.toggle_game_pass(port))
            menu.addAction(game_pass)
            # Купленную игру не вернуть, поэтому в меню — только «Отметить купленной»; ошиблись — галочка «Куплена»
            # в «Изменить…»
            if not port.get("owned"):
                owned = Action(FIF.ACCEPT, "Отметить купленной", menu)
                owned.setToolTip("Кнопка магазина станет «Установить на Xbox» вместо «Купить в Microsoft Store»")
                owned.triggered.connect(lambda: self.toggle_owned(port))
                menu.addAction(owned)
            # Как со Steam: не связана с магазином Microsoft — найти; связана — «Установить» или «Купить», а связать
            # с другой игрой магазина или отвязать — в подменю «Магазин Microsoft», чтобы меню не разрасталось
            if port.get("ms_id"):
                text, icon, tip = self.ms_store_action(port)
                ms_open = Action(icon, text, menu)
                ms_open.setToolTip(tip)
                ms_open.triggered.connect(lambda: self.open_ms_store(port))
                menu.addAction(ms_open)
                ms_menu = RoundMenu("Магазин Microsoft", menu)
                ms_menu.setIcon(FIF.SHOPPING_CART)
                ms_link = Action(FIF.SEARCH, "Связать с другой игрой…", ms_menu)
                ms_link.triggered.connect(lambda: self.link_msstore(port))
                ms_unlink = Action(FIF.CLOSE, "Отвязать", ms_menu)
                ms_unlink.setToolTip("Описание — из Steam, если игра связана с ним, иначе из Википедии")
                ms_unlink.triggered.connect(lambda: self.unlink_msstore(port))
                ms_menu.addActions([ms_link, ms_unlink])
                menu.addMenu(ms_menu)
            else:
                ms = Action(fluent_icon("SHOPPING_CART", FIF.SEARCH), "Найти в магазине Microsoft…", menu)
                ms.triggered.connect(lambda: self.link_msstore(port))
                menu.addAction(ms)
        if not self.GITHUB:  # дисковая игра: описание, оценки и отзывы — из её страницы в Steam
            link = Action(FIF.SEARCH, "Связать с другой игрой Steam…" if port.get("appid") else "Найти в Steam…", menu)
            link.triggered.connect(lambda: self.link_steam(port))
            menu.addAction(link)
            if port.get("appid"):
                unlink = Action(FIF.CLOSE, "Отвязать от Steam", menu)
                unlink.setToolTip("Описание будет из Википедии")
                unlink.triggered.connect(lambda: self.unlink_steam(port))
                menu.addAction(unlink)
        if core.griddb_key():
            grid_cover = Action(FIF.DOWNLOAD, "Обложка из SteamGridDB", menu)
            grid_cover.triggered.connect(lambda: self.win.library_page.cover_from_griddb(port))
            menu.addAction(grid_cover)
        menu.addSeparator()
        add_collection_menu(self.win, menu, [self.port_of(i) for i in view.selectedItems()])
        menu.addSeparator()
        count = len(view.selectedItems())
        remove = Action(FIF.DELETE, "Убрать из списка" if count == 1 else f"Убрать выбранные ({count})", menu)
        remove.setToolTip(self.T["remove_tip"])
        remove.triggered.connect(self.remove_selected)
        menu.addAction(remove)
        menu.exec(view.viewport().mapToGlobal(pos))

    def open_from_list(self, port):
        """Страница игры, открытая из своего списка, — «назад» ведёт в этот список, а не в коллекцию."""
        if port:
            self.win.game_origin = None
            self.open_port(port)

    def open_port(self, port):
        self.page.show_port(port)
        self.stack.setCurrentWidget(self.page)

    def show_list(self):
        self.stack.setCurrentWidget(self.list_view)
        if self.page.port is not None:
            view = self.current_view()
            for row in range(view.count()):
                item = view.item(row)
                if item.data(Qt.UserRole + 1) == self.page.port["id"]:
                    view.clearSelection()
                    item.setSelected(True)
                    view.scrollToItem(item, QAbstractItemView.PositionAtCenter)
                    break

    def open_folder(self, port):
        if port and os.path.isdir(port["folder"]):
            QDesktopServices.openUrl(QUrl.fromLocalFile(port["folder"]))
        elif port:
            notify("warning", self.win, self.T["no_folder"], self.T["no_folder_text"])

    # --- Добавление ---
    def add_root(self):
        start = core.load_settings().get(self.ROOT_SETTING) or ""
        root = QFileDialog.getExistingDirectory(self, "Папка, в которой у каждой игры своя папка", start)
        if not root:
            return
        core.save_settings(**{self.ROOT_SETTING: os.path.normpath(root)})
        self._scan_root(root)

    def find_new(self):
        root = core.load_settings().get(self.ROOT_SETTING)
        if not root or not os.path.isdir(root):
            notify("warning", self.win, self.T["root_missing"], self.T["root_missing_text"])
            return
        self._scan_root(root)

    def _scan_root(self, root):
        show_busy(self.win, self.T["scan_busy"], "Смотрю, какие файлы .exe лежат в папках игр. Ничего не запускаю.")
        worker = Worker(core.scan_ports_root, root, self.lib.folders(), self.GITHUB, parent=self)
        worker.finished.connect(self._on_scanned)
        worker.failed.connect(lambda message: (hide_busy(self.win), notify(
            "error", self.win, "Папку не удалось просмотреть", message.split(": ", 1)[-1])))
        worker.start()

    def _on_scanned(self, scan):
        hide_busy(self.win)
        if not scan["found"]:
            text = (self.T["all_known"].format(n=scan["known"]) if scan["known"] else
                    "В папках нет файлов .exe. Нужна папка, в которой у каждой игры своя папка.")
            notify("info", self.win, self.T["nothing_new"], text, 6000)
            return
        dialog = PortScanDialog(self.win, scan, self.T["scan_title"], github=self.GITHUB)
        core.log.info("Открыто окно «%s»: %d", self.T["scan_title"], len(scan["found"]))
        accepted = dialog.exec()
        items = dialog.selected()
        dialog.deleteLater()
        if accepted and items:
            self._add_ports(items)

    def add_one(self):
        folder = QFileDialog.getExistingDirectory(self, self.T["one_folder"],
                                                  core.load_settings().get(self.ROOT_SETTING) or "")
        if not folder:
            return
        if any(core.same_path(folder, f) for f in self.lib.folders()):
            notify("info", self.win, self.T["already"], os.path.basename(folder))
            return
        # В фоне: поиск ссылки на GitHub читает и сами .exe — большие файлы это пара секунд
        show_busy(self.win, "Смотрю папку игры…", "Ищу файлы запуска" + (" и ссылку на проект на GitHub"
                                                                          if self.GITHUB else "") + ". Ничего не запускаю.")
        worker = Worker(core.scan_port_folder, folder, self.GITHUB, parent=self)
        worker.finished.connect(self._on_one_scanned)
        worker.failed.connect(lambda message: (hide_busy(self.win), notify(
            "error", self.win, "Папку не удалось просмотреть", message.split(": ", 1)[-1])))
        worker.start()

    def _on_one_scanned(self, found):
        hide_busy(self.win)
        if not found:
            notify("warning", self.win, "В папке нет файлов .exe",
                   "Выберите папку, где лежит сама игра (или её подпапку bin).", 6000)
            return
        dialog = PortEditDialog(self.win, found, self.T["add_title"], github=self.GITHUB)
        accepted = dialog.exec()
        result = dialog.result_port
        dialog.deleteLater()
        if accepted and result:
            self._add_ports([result])

    def _add_ports(self, items):
        """Отпечатки файлов запуска — в фоне (большие .exe считаются пару секунд), потом в список."""
        show_busy(self.win, self.T["add_busy"], "Запоминаю контрольные суммы файлов запуска: по ним программа "
                                                "заметит, если файл поменяется.")
        worker = Worker(_port_fingerprints, items, parent=self)
        worker.finished.connect(lambda prints: self._on_fingerprints(items, prints))
        worker.failed.connect(lambda message: (hide_busy(self.win), notify("error", self.win,
                                                                            self.T["not_added"], message)))
        worker.start()

    def _on_fingerprints(self, items, prints):
        hide_busy(self.win)
        added, failed = [], []
        for item, fingerprint in zip(items, prints):
            if fingerprint.get("error"):
                failed.append(f"«{item['name']}»: {fingerprint['error']}")
                continue
            added.append(self.lib.add(item["name"], item["folder"], item["exe"], item.get("repo") or "",
                                      fingerprint, **{k: item[k] for k in self.EXTRA_FIELDS if k in item}))
        if added and not self.save():
            return
        for port in added:
            core.log.info("%s: добавлена «%s», запуск %s%s", self.T["title"], port["name"],
                          os.path.basename(port["exe"]), f", GitHub {port['repo']}" if port["repo"] else "")
        self.win.portsChanged.emit()
        if failed:
            notify("warning", self.win, f"Не добавлено: {len(failed)}", "\n".join(failed[:4]), 8000)
        if added:
            names = ", ".join(f"«{p['name']}»" for p in added[:4]) + ("…" if len(added) > 4 else "")
            notify("success", self.win, self.T["added"].format(n=len(added)), names + ". Обложки скачиваются.", 6000)
            if any(p["repo"] for p in added):
                self.check_updates(force=True, quiet=True, only=[p["id"] for p in added])

    # --- Изменение и удаление ---
    def edit(self, port):
        if not port:
            return
        found = core.scan_port_folder(port["folder"], hint=False) if os.path.isdir(port["folder"]) else None
        dialog = PortEditDialog(self.win, dict(port, exes=(found or {}).get("exes") or []), f"«{port['name']}»",
                                find_repo=self.GITHUB and not port.get("repo"), github=self.GITHUB)
        accepted = dialog.exec()
        result = dialog.result_port
        dialog.deleteLater()
        if not accepted or not result or not any(p is port for p in self.lib.ports):
            return
        old_name = port["name"]
        name = self.lib.unique_name(result["name"], skip=port)
        if name != old_name:
            self._move_cover(old_name, name, port)
            port["name"] = name
        if result["repo"].casefold() != (port.get("repo") or "").casefold():
            # Другой проект — прежние версии, история и переводы к нему не относятся
            port.update(repo=result["repo"], latest=None, history=[], installed_tag="", checked=0,
                        about=result.get("about"), translations={})
            port.pop("check_error", None)
            port.pop("notified_tag", None)
        exe_changed = not core.same_path(result["folder"], port["folder"]) or result["exe"] != port["exe"]
        port.update(folder=result["folder"], exe=result["exe"])
        if exe_changed:
            port["fingerprint"] = {}  # пересчитаем: новый файл запуска выбрал сам пользователь
            worker = Worker(core.port_fingerprint, dict(port), parent=self)
            worker.finished.connect(lambda fingerprint: (port.update(fingerprint=fingerprint), self.save()))
            worker.start()
        if not self.save():
            return
        core.log.info("%s: «%s» изменена", self.T["title"], port["name"])
        self.win.portsChanged.emit()
        if port.get("repo") and not port.get("latest"):
            self.check_updates(force=True, quiet=True, only=[port["id"]])
        if self.page.port is port:
            self.page.show_port(port, keep_origin=True)
        notify("success", self.win, self.T["saved"], f"«{port['name']}»")

    # --- Связь дисковой игры со Steam ---
    def link_steam(self, port):
        """«Найти в Steam» для дисковой игры: из её страницы в магазине — описание, оценки и отзывы. Запуск не
        меняется: игра по-прежнему запускается своим файлом из своей папки, Steam для этого не нужен."""
        if not port:
            return
        dialog = AddGameDialog(self.win, port, for_disc=True, disc_hint=self.T.get("steam_hint", ""))
        core.log.info("Открыто окно «Найти в Steam» для «%s» (%s)", port["name"], self.T["title"])
        accepted = dialog.exec()
        choice = dialog.choice
        dialog.deleteLater()
        if not accepted or not choice or not any(p is port for p in self.lib.ports):
            return
        old = port.get("appid")
        old_art = port.pop("art_steam", None)  # новая связь со Steam — источник оформления решается заново
        port["appid"] = choice["appid"]
        if not self.save():
            port["appid"] = old
            if old_art:
                port["art_steam"] = old_art
            return
        core.log.info("«%s» (%s) связана со Steam: «%s» (%s)", port["name"], self.T["title"], choice["name"],
                      choice["appid"])
        if not port.get("ms_id"):  # игра XBOX из магазина Microsoft — оформление прежнее, по её названию
            self.win.covers.forget(port["name"])  # с номером в Steam найдутся и картинки Steam
        self.win.portsChanged.emit()
        if self.page.port is port:
            self.page.show_port(port, keep_origin=True)
        if self.KIND == "xbox" and port.get("ms_id"):
            text = ("Описание и скриншоты — по-прежнему из магазина Microsoft, а трейлер, оценки и отзывы — из Steam. "
                    "Обложка, фон и логотип остаются прежними.")
        else:
            text = self.T.get("steam_linked",
                              "Описание, оценки и отзывы — оттуда; запускается игра по-прежнему своим файлом.")
        notify("success", self.win, "Игра связана со Steam", f"«{port['name']}» → «{choice['name']}». {text}", 7000)

    def unlink_steam(self, port):
        if not port or not port.get("appid"):
            return
        old = port.pop("appid")
        old_art = port.pop("art_steam", None)
        if not self.save():
            port["appid"] = old
            if old_art:
                port["art_steam"] = old_art
            return
        core.log.info("«%s» (%s) отвязана от Steam", port["name"], self.T["title"])
        self.win.portsChanged.emit()
        if self.page.port is port:
            self.page.show_port(port, keep_origin=True)
        if self.KIND == "xbox" and port.get("ms_id"):
            text = "описание и скриншоты — из магазина Microsoft; трейлера и отзывов Steam больше нет."
        elif self.KIND == "xbox":
            text = "описание — из магазина Microsoft, если игра там найдётся, иначе из Википедии."
        else:
            text = "описание теперь из Википедии."
        notify("success", self.win, "Игра отвязана от Steam", f"«{port['name']}»: {text}")

    def _move_cover(self, old, new, port):
        """Обложки хранятся по названию — переименовали игру, переносим и обложку (если она только её)."""
        path = core.find_cover(old)
        if not path or self.win.name_in_use(old, skip=port) or core.find_cover(new):
            return
        try:
            os.replace(path, os.path.join(core.COVERS_DIR, core.clean_name(new) + os.path.splitext(path)[1]))
        except OSError as e:
            core.log.warning("Обложка «%s» не переименовалась: %s", old, e)

    def remove_selected(self):
        ports = [self.port_of(item) for item in self.current_view().selectedItems()]
        ports = [p for p in ports if p]
        if not ports:
            notify("info", self.win, "Ничего не выбрано", "Выделите игры в списке (Ctrl или Shift — несколько).")
            return
        names = ", ".join(f"«{p['name']}»" for p in ports[:3]) + ("…" if len(ports) > 3 else "")
        if not confirm(self.win, "Убрать из списка?", self.T["remove_confirm"].format(names=names, n=len(ports)),
                       "Убрать"):
            return
        for port in ports:
            self.lib.remove(port)
            if not self.win.name_in_use(port["name"]):  # у игры с тем же названием обложка общая
                try:
                    core.delete_cover(port["name"])
                except OSError:
                    pass
        if self.save():
            self.win.portsChanged.emit()
            notify("success", self.win, self.T["removed"].format(n=len(ports)), "Файлы на диске не тронуты.")

    # --- Запуск ---
    def launch(self, port):
        if not port:
            return
        if not self.LAUNCH:  # из рулетки или коллекции: игру XBOX на ПК не запустить
            notify("info", self.win, "Запускается на консоли",
                   f"«{port['name']}» — игра XBOX: включите её на консоли. Приятной игры 🎮", 5000)
            return
        if port.get("completed_at"):  # кнопка «Пройдена» выключена, но запуск мог прийти и из рулетки или коллекции
            notify("info", self.win, "Игра пройдена",
                   f"«{port['name']}»: {completed_text(port)}. Снова играть — «Вернуть в игру» на её странице.")
            return
        worker = Worker(core.check_port_exe, dict(port), parent=self)
        worker.finished.connect(lambda result: self._on_exe_checked(port, result))
        worker.failed.connect(lambda message: notify("error", self.win, self.T["not_launched"],
                                                     message.split(": ", 1)[-1]))
        worker.start()

    def _on_exe_checked(self, port, result):
        exe = os.path.basename(port["exe"])
        if result["state"] == "missing":
            notify("error", self.win, "Файла запуска нет", self.T["exe_missing"].format(name=port["name"], exe=exe),
                   8000)
            return
        if result["state"] == "changed":
            latest = (port.get("latest") or {}).get("tag")
            update = bool(latest and latest != port.get("installed_tag"))
            core.log.info("«%s»: файл запуска изменился с добавления", port["name"])
            if not confirm(self.win, "Файл запуска изменился", self.T["exe_changed"].format(name=port["name"], exe=exe),
                           "Запустить"):
                return
            port["fingerprint"] = result["fingerprint"]
            if update:
                port["installed_tag"] = latest  # файл новый — значит, обновили до последней версии
            self._share_fingerprint(port)
            self.save()
            self.win.portsChanged.emit()
        elif result["fingerprint"] != port.get("fingerprint"):
            port["fingerprint"] = result["fingerprint"]  # тот же файл, просто сменилось время — запоминаем
            self._share_fingerprint(port)
            self.save()
        try:
            core.launch_port(port)
        except OSError as e:
            core.log.warning("«%s» не запустилась: %s", port["name"], e)
            notify("error", self.win, self.T["not_launched"], f"«{port['name']}»: {e}", 8000)
            return
        self.win.play_tracker.start(port, self)  # время в игре — пока она запущена
        notify("success", self.win, "Запускаю", f"«{port['name']}». Приятной игры 🎮", 3000)

    # --- Обновления ---
    def _share_fingerprint(self, port):
        """Эмулятор обновили и запуск подтвердили — новый отпечаток у всех его игр: спрашивать про каждую незачем."""
        if self.KIND != "emu":
            return
        path = os.path.normcase(os.path.join(port["folder"], port["exe"]))
        for game in self.lib.ports:
            if game is not port and os.path.normcase(os.path.join(game["folder"], game["exe"])) == path:
                game["fingerprint"] = dict(port["fingerprint"])

    def open_release(self, port):
        url = (port.get("latest") or {}).get("url") if port else None
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def mark_updated(self, port):
        latest = (port.get("latest") or {}).get("tag") if port else None
        if not latest:
            return
        port["installed_tag"] = latest
        if self.save():
            core.log.info("Порт «%s»: отмечен как обновлённый до %s", port["name"], latest)
            self.win.portsChanged.emit()

    # --- Пройдена ---
    # Пройденная игра остаётся в списке: наигранное время, заметки, обложка и коллекции — при ней. Меняется только
    # то, что её больше не запустить: «Играть» становится выключенной «Пройдена», рулетка её не крутит, обновлений
    # не ищем. Сама программа с диска ничего не удаляет. «Вернуть в игру» — всё как было, в том числе рулетка
    # (если игру не убирали из неё вручную — тогда она так и остаётся убранной)
    def mark_completed(self, port):
        if not port or port.get("completed_at"):
            return
        when = ask_completed(self.win, port["name"],
                             "Останется в списке — с наигранным временем и заметками, но из общей рулетки уйдёт "
                             "(в коллекциях крутится, как и раньше), а вместо «Играть» будет «Пройдена». Файлы "
                             "на диске программа не трогает.\n\nСнова сыграть — «Вернуть в игру».")
        if when is None:
            return
        port["completed_at"] = when
        if not self.save():
            port.pop("completed_at", None)
            return
        core.log.info("«%s»: отмечена пройденной", port["name"])
        self._completed_changed()
        notify("success", self.win, "Игра пройдена 🏆", f"«{port['name']}». Поздравляю!", 5000)

    def unmark_completed(self, port):
        if not port or not port.get("completed_at"):
            return
        old = port.pop("completed_at")
        if not self.save():
            port["completed_at"] = old
            return
        core.log.info("«%s»: возвращена в игру", port["name"])
        self._completed_changed()
        notify("success", self.win, "Игра снова в игре", f"«{port['name']}»: «Играть» и рулетка — как раньше. Если "
               "игры уже нет на диске — поставьте её в ту же папку или укажите новую через «Изменить…».", 7000)

    def _completed_changed(self):
        self.win.portsChanged.emit()
        self.win.rouletteChanged.emit()  # барабан, «Крутить ещё» и счётчик игр рулетки

    # --- Игра XBOX: магазин Microsoft ---
    def link_msstore(self, port):
        """Выбрать игру в магазине Microsoft — её описание, скриншоты и трейлеры появятся на странице игры."""
        if not port or self.KIND != "xbox":
            return
        dialog = MsStoreDialog(self.win, port["name"])
        if not dialog.exec() or not dialog.chosen:
            return
        if port.get("appid") and not port.get("ms_id"):
            port["art_steam"] = True  # оформление уже по Steam (его и выбирали) — после связи остаётся прежним
        port["ms_id"], port["ms_query"] = dialog.chosen["id"], port["name"]
        if not self.save():
            return
        core.log.info("«%s»: связана с магазином Microsoft вручную (%s)", port["name"], port["ms_id"])
        if self.page.port is port:
            self.page.show_port(port, keep_origin=True)
        notify("success", self.win, "Связано с магазином Microsoft", f"«{port['name']}» — {dialog.chosen['name']}.")

    def unlink_msstore(self, port):
        """Отвязать игру XBOX от магазина Microsoft — как «Отвязать от Steam». Описание и скриншоты — снова из Steam,
        если игра связана с ним, иначе из Википедии. Сама программа игру с магазином больше не свяжет: ms_query
        остаётся на нынешнем названии (по нему «уже искали»)."""
        if not port or self.KIND != "xbox" or not port.get("ms_id"):
            return
        old_id, old_query = port.pop("ms_id"), port.get("ms_query")
        port["ms_query"] = port["name"]
        if not self.save():
            port["ms_id"] = old_id
            if old_query is None:
                port.pop("ms_query", None)
            else:
                port["ms_query"] = old_query
            return
        core.log.info("«%s»: отвязана от магазина Microsoft (было %s)", port["name"], old_id)
        self.win.portsChanged.emit()
        if self.page.port is port:
            self.page.show_port(port, keep_origin=True)
        text = ("описание, скриншоты, трейлер и отзывы — из Steam." if port.get("appid") else
                "описание — из Википедии. Связать снова — «Найти в магазине Microsoft».")
        notify("success", self.win, "Игра отвязана от магазина Microsoft", f"«{port['name']}»: {text}")

    @staticmethod
    def ms_store_url(port):
        """Страница игры XBOX в магазине на xbox.com — только по коду товара (12 букв и цифр). Кода нет или он
        не такой — пустая строка: тогда и кнопки магазина Microsoft нет."""
        ms_id = str((port or {}).get("ms_id") or "").upper()
        return f"https://www.xbox.com/ru-RU/games/store/-/{ms_id}" if core.MS_ID_RE.fullmatch(ms_id) else ""

    @staticmethod
    def ms_store_action(port):
        """Надпись, значок и подсказка кнопки магазина Microsoft — по отметке «Куплена» (поле owned): куплена или
        из Game Pass — «Установить на Xbox», иначе — «Купить в Microsoft Store» (и у игр, добавленных до этой
        отметки: купленные отмечаются один раз — правым кликом или в «Изменить…»). Программа сама покупки
        не проверяет: для этого нужен вход в учётную запись Microsoft."""
        port = port or {}
        if port.get("owned") or port.get("game_pass"):
            return ("Установить на Xbox", FIF.DOWNLOAD,
                    "Страница игры на xbox.com — в вашем браузере. «Установить» там отправит игру на консоль, если вы "
                    "вошли в учётную запись Microsoft")
        return ("Купить в Microsoft Store", FIF.SHOPPING_CART,
                "Страница игры на xbox.com — в вашем браузере. Уже куплена — правый клик по игре → «Отметить "
                "купленной», и здесь будет «Установить на Xbox»")

    def toggle_owned(self, port):
        """Отметка «Куплена» из меню — как «Отметить Game Pass»: сразу меняет кнопку магазина."""
        if not port or self.KIND != "xbox":
            return
        old = port.get("owned")
        port["owned"] = not old
        if not self.save():
            if old is None:
                port.pop("owned", None)
            else:
                port["owned"] = old
            return
        core.log.info("Игра XBOX «%s»: %s", port["name"], "отмечена купленной" if port["owned"] else "не куплена")
        self.win.portsChanged.emit()
        if self.page.port is port:
            self.page.show_port(port, keep_origin=True)

    def open_ms_store(self, port):
        """Страница игры в магазине на xbox.com — купить или поставить на консоль, как «Установить» через Steam.
        Только в обычном браузере: вход в учётную запись Microsoft — там, программа его не видит."""
        url = self.ms_store_url(port)
        if not url:
            return
        core.log.info("Игра XBOX «%s»: страница в магазине Microsoft (%s) — во внешнем браузере, кнопка «%s»",
                      port["name"], url.rsplit("/", 1)[-1], self.ms_store_action(port)[0])
        QDesktopServices.openUrl(QUrl(url))

    def check_updates(self, force=False, quiet=False, only=None):
        """Спросить GitHub о новых версиях. quiet — без уведомления «всё актуально» (при запуске программы)."""
        if self._checking or not self.GITHUB:
            return
        ports = [p for p in self.lib.ports if p.get("repo") and not p.get("completed_at")
                 and (only is None or p["id"] in only)]
        if not ports:
            return
        self._checking = True
        self.updates_button.setEnabled(False)
        self.updates_button.setText("Проверяю…")
        worker = Worker(core.check_ports_updates, [dict(p) for p in ports], force, parent=self)
        worker.finished.connect(lambda result: self._on_updates(result, quiet))
        worker.failed.connect(lambda message: self._on_updates({"results": {}, "limit": None, "error": message}, quiet))
        worker.start()

    def _on_updates(self, result, quiet):
        self._checking = False
        self.updates_button.setEnabled(True)
        self.updates_button.setText("Проверить обновления")
        now, fresh = int(time.time()), []
        for port_id, found in result["results"].items():
            port = self.lib.find(port_id)
            if not port:
                continue
            port["checked"] = now
            if found.get("error"):
                port["check_error"] = found["error"]
                continue
            port.pop("check_error", None)
            release = found.get("latest")
            port["latest"] = release
            port["history"] = core.merge_port_history(port.get("history"), found.get("history"))
            if release and not port.get("installed_tag"):
                port["installed_tag"] = release["tag"]  # первая проверка: считаем, что стоит последняя версия
            if core.port_has_update(port) and port.get("notified_tag") != release["tag"]:
                port["notified_tag"] = release["tag"]
                fresh.append(port)
        if result["results"]:
            self.save()
            self.win.portsChanged.emit()
        if fresh:
            names = ", ".join(f"«{p['name']}» {p['latest']['tag']}" for p in fresh[:4]) + ("…" if len(fresh) > 4 else "")
            notify("info", self.win, "Вышли новые версии портов",
                   f"{names}. Скачать — правый клик по порту → «Скачать обновление».", 9000)
        elif result.get("limit"):
            if not quiet:
                notify("warning", self.win, "GitHub просит подождать", result["limit"], 8000)
        elif result.get("error"):
            if not quiet:
                notify("warning", self.win, "Обновления не проверились", result["error"].split(": ", 1)[-1], 7000)
        elif not quiet:
            errors = [self.lib.find(i) for i, r in result["results"].items() if r.get("error")]
            if errors:
                notify("warning", self.win, f"Не проверились: {len(errors)}",
                       "; ".join(f"«{p['name']}»: {p['check_error']}" for p in errors[:3] if p), 8000)
            else:
                notify("success", self.win, "Обновлений нет", "У всех портов со ссылкой на GitHub последние версии.")


class DiscGamesPage(NativePortsPage):
    """Вкладка «Дисковые игры»: игры с дисков (и любые другие), установленные каждая в свою папку.

    Всё как у портов — папка с играми или по одной, плитка, страница игры с фоном из SteamGridDB, запуск
    с проверкой файла, — только без GitHub: обновлений у таких игр нет. Свой список — discs.json.
    """

    OBJECT_NAME = "discGamesPage"
    LIBRARY = "discs"
    ROOT_SETTING = "discs_root"
    GITHUB = False
    KIND = "disc"
    T = {
        "title": "Дисковые игры",
        "empty_title": "Игры с дисков, которые уже стоят на ПК",
        "empty_text": "Игры, установленные с дисков, и любые другие, у которых своя папка и свой .exe. Укажите "
                      "папку, в которой у каждой игры своя папка, — программа найдёт файлы запуска. Обложки, фоны "
                      "и логотипы — из SteamGridDB, описание — из Steam («Найти в Steam») или из Википедии. "
                      "Игры можно крутить в рулетке вместе с остальными.",
        "root_button": "Добавить папку с играми",
        "add_button": "Добавить игру",
        "add_title": "Добавить игру",
        "one_folder": "Папка игры — где она установлена",
        "count": "Игр: {n}",
        "none": "Игр пока нет",
        "scan_busy": "Ищу игры…",
        "scan_title": "Найдены игры",
        "nothing_new": "Новых игр не нашлось",
        "all_known": "Все игры из этой папки уже в списке ({n}).",
        "add_busy": "Добавляю игры…",
        "added": "Добавлено игр: {n}",
        "not_added": "Игры не добавлены",
        "already": "Эта игра уже в списке",
        "no_folder": "Папки игры нет",
        "no_folder_text": "Игру перенесли или удалили. Укажите новую папку: «Изменить…».",
        "root_missing": "Папки с играми нет",
        "root_missing_text": "Выберите её заново: «Добавить папку с играми».",
        "saved": "Игра сохранена",
        "removed": "Убрано игр: {n}",
        "remove_confirm": "{names} — игр: {n}. Сами игры на диске останутся, программа их не трогает.",
        "remove_tip": "Сама игра на диске останется",
        "edit_tip": "Название, папка и файл запуска",
        "exe_missing": "«{name}»: {exe} не найден — игру перенесли или удалили. Укажите новое место: «Изменить…».",
        "exe_changed": "«{name}»: {exe} — уже не тот файл, что был при добавлении игры. Если вы поставили патч "
                       "или переустановили игру — всё в порядке. Если нет — файл мог заменить кто-то другой, "
                       "и запускать его не стоит.\n\nЗапустить?",
        "not_launched": "Игра не запустилась",
        "back": "К дисковым играм",
    }


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import confirm, hide_busy, notify, show_busy
    from .player import fluent_icon
    from .dialogs import AddGameDialog
    from .game_widgets import CenteredFlowLayout
    from .backdrops import SelectionBackdrop
    from .library import CoverThumbs, CoverTileDelegate, MiniPlayerSpot, cover_frame, make_sort_box, sort_games
    from .port_widgets import (
        MsStoreDialog, PortEditDialog, PortScanDialog, PortTileDelegate, _port_fingerprints, ask_completed,
        completed_text, plain_label, trophy_icon
    )
    from .port_page import PortPage
    from .collections_page import add_collection_menu
