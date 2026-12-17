"""Страница порта или дисковой игры.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import os
import time
from urllib.parse import quote_plus
from PySide6.QtCore import QEasingCurve, Qt, QTimer, QUrl, QVariantAnimation
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel, FluentIcon as FIF, PrimaryPushButton, PushButton, ScrollArea, SubtitleLabel,
    TransparentPushButton
)
import core

from ._base import Worker, _artwork_with_image, _backdrop_remembering, _remembered_art, _remembered_backdrop
from .game_page import GamePage

class PortPage(QWidget):
    """Страница порта: шапка с фоном и логотипом (из SteamGridDB, по названию), кнопки, версии и что нового
    в последнем релизе на GitHub.

    У дисковой игры вместо GitHub — описание: из магазина Steam, если игру связали с ним («Найти в Steam»; там же
    оценки, отзывы, обзоры изданий, скриншоты и трейлер), а если её в Steam нет — начало статьи из Википедии.
    Игра для эмулятора — так же, плюс консоль, эмулятор и ссылка на его сайт. Игра XBOX — так же, только без
    «Играть»: на ПК её не запустить."""

    SIDE_MARGIN, CONTENT_WIDTH, TEXT_WIDTH = GamePage.SIDE_MARGIN, GamePage.CONTENT_WIDTH, GamePage.TEXT_WIDTH
    ABOUT_TTL = 7 * 24 * 3600  # описание проекта с GitHub — раз в неделю
    WIKI_TTL = 30 * 24 * 3600  # статья из Википедии — раз в месяц (и сразу, если игру переименовали)
    WIKI_VERSION = 3  # 3: «007» — не номер части; статьи, найденные (и не найденные) раньше, ищутся заново

    def __init__(self, ports_page):
        super().__init__()
        self.ports_page, self.win = ports_page, ports_page.win
        self.port = None
        self.origin = None  # коллекция, из которой открыли игру, — для кнопки «К коллекции»
        self._token = 0
        # Дисковая игра, связанная со Steam: карточка магазина (None — ещё не пришла, {} — у Steam её нет)
        # и отзывы игроков. Хранятся только пока открыта страница — у Steam свой кэш карточек
        self.store, self.store_reviews = None, None
        self._store_translating = self._wiki_loading = False
        self.press_links = []
        # Скриншоты и трейлеры из магазина Steam — как на странице игры Steam
        self.media, self.thumbs, self.trailer_sources = [], [], []
        self.pixmaps = {}
        self._wanted = None
        self.overlay = None
        self.loader = ImageLoader(self)
        self.loader.loaded.connect(self._on_image)
        self.backdrop = None
        self.backdrop_opacity = 0.0
        self.backdrop_anim = QVariantAnimation(self)
        self.backdrop_anim.setDuration(900)
        self.backdrop_anim.setStartValue(0.0)
        self.backdrop_anim.setEndValue(1.0)
        self.backdrop_anim.setEasingCurve(QEasingCurve.OutCubic)
        self.backdrop_anim.valueChanged.connect(self._set_backdrop_opacity)

        self.header = HeroHeader(self)
        self.header.artRequested.connect(lambda kind, step: self.port and step_art(self, self.port, kind, step))
        self.header.playClicked.connect(self.play_trailer)
        self.play_button = PrimaryPushButton("Играть", self, FIF.PLAY)
        self.play_button.clicked.connect(lambda: self.ports_page.launch(self.port))
        # Прошли игру и удалили с диска — она остаётся здесь с наигранным временем и заметками, но запускать
        # её нечем: вместо «Играть» — выключенная «Пройдена». Снова поставили — «Вернуть в игру»
        self.complete_button = PushButton("Отметить пройденной", self, trophy_icon())
        self.complete_button.setToolTip("Игра останется здесь — с наигранным временем и заметками, но из рулетки уйдёт. "
                                        "Удалить её с диска можно и потом: программа сама ничего не удаляет")
        self.complete_button.clicked.connect(lambda: self.ports_page.mark_completed(self.port))
        self.replay_button = PushButton("Вернуть в игру", self, FIF.SYNC)
        self.replay_button.setToolTip("Снова «Играть» — например, если вы поставили игру ещё раз")
        self.replay_button.clicked.connect(lambda: self.ports_page.unmark_completed(self.port))
        self.update_button = PrimaryPushButton("Скачать обновление", self, FIF.DOWNLOAD)
        self.update_button.setToolTip("Страница нового релиза на GitHub — в браузере. Скачиваете и ставите вы сами")
        self.update_button.clicked.connect(lambda: self.ports_page.open_release(self.port))
        self.updated_button = PushButton("Я обновил", self, FIF.ACCEPT)
        self.updated_button.setToolTip("Отметить, что у вас уже стоит последняя версия")
        self.updated_button.clicked.connect(lambda: self.ports_page.mark_updated(self.port))
        self.repo_button = PushButton("Проект на GitHub", self, FIF.GITHUB)
        self.repo_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{self.port['repo']}")))
        self.folder_button = PushButton("Открыть папку", self, FIF.FOLDER)
        self.folder_button.clicked.connect(lambda: self.ports_page.open_folder(self.port))
        self.edit_button = PushButton("Изменить…", self, fluent_icon("EDIT", FIF.SETTING))
        self.edit_button.clicked.connect(lambda: self.ports_page.edit(self.port))
        self.cover_button = PushButton("Своя обложка", self, FIF.PHOTO)
        self.cover_button.clicked.connect(lambda: self.win.library_page.choose_cover(self.port))
        self.notes_button = PushButton("Заметки и Скриншоты", self, fluent_icon("QUICK_NOTE", FIF.EDIT))
        self.notes_button.clicked.connect(lambda: self.port and open_notes(self.win, self.port, self.notes_button))
        self.spin_button = PushButton("Крутить ещё", self, FIF.SYNC)
        self.spin_button.clicked.connect(self._spin_again)
        # Как у игр Steam: только из рулетки, в своём разделе и в коллекциях игра остаётся
        self.roulette_button = PushButton("Убрать из рулетки", self, fluent_icon("REMOVE", FIF.DELETE))
        self.roulette_button.setToolTip("Игра больше не будет выпадать в рулетке, но останется здесь и в коллекциях — "
                                        "там её можно крутить")
        self.roulette_button.clicked.connect(lambda: self.win.home_page.remove_from_roulette(self.port))
        self.win.rouletteChanged.connect(self.refresh)
        self.steam_button = PushButton("Найти в Steam", self, FIF.SEARCH)
        self.steam_button.setToolTip("Найдите игру в магазине Steam — здесь появятся её описание, оценки и отзывы. "
                                     "Запускаться она будет по-прежнему своим файлом")
        self.steam_button.clicked.connect(lambda: self.ports_page.link_steam(self.port))
        # Игра XBOX: описание, скриншоты и трейлеры — из магазина Microsoft (если в Steam её нет)
        self.ms_button = PushButton("Найти в магазине Microsoft", self, fluent_icon("SHOPPING_CART", FIF.SEARCH))
        self.ms_button.setToolTip("Найдите игру в магазине Microsoft — здесь появятся её описание и скриншоты. "
                                  "Если игра есть и в Steam, лучше «Найти в Steam»: там ещё трейлеры, отзывы и оценки")
        self.ms_button.clicked.connect(lambda: self.ports_page.link_msstore(self.port))
        # Игра XBOX, уже связанная с магазином: его страница на xbox.com — купить или поставить на консоль, как
        # «Установить» через Steam. Только в обычном браузере (NativePortsPage.open_ms_store), адрес — из кода товара
        self.ms_open_button = PushButton("Открыть в магазине Microsoft", self, FIF.SHOPPING_CART)
        self.ms_open_button.setToolTip("Страница игры на xbox.com — в вашем браузере. Там её можно купить или "
                                       "поставить на консоль Xbox, если вы вошли в учётную запись Microsoft")
        self.ms_open_button.clicked.connect(lambda: self.ports_page.open_ms_store(self.port))
        # Игра для эмулятора: вместо проекта на GitHub — сайт эмулятора (только https, во внешнем браузере)
        self.site_button = PushButton("Сайт эмулятора", self, FIF.GLOBE)
        self.site_button.clicked.connect(self._open_site)
        # Игра XBOX: отметка Game Pass — на обложке появляется зелёная рамка «GAME PASS»
        self.gamepass_button = PushButton("Game Pass", self, fluent_icon("TAG", FIF.ACCEPT))
        self.gamepass_button.clicked.connect(lambda: self.ports_page.toggle_game_pass(self.port))
        back_button = TransparentPushButton(ports_page.T["back"], self, FIF.LEFT_ARROW)
        back_button.clicked.connect(self.ports_page.show_list)
        # Открыли из коллекции — можно вернуться и туда
        self.collection_button = TransparentPushButton("К коллекции", self, fluent_icon("ALBUM", FIF.FOLDER))
        self.collection_button.clicked.connect(self.win.back_to_collection)
        self.collection_button.hide()
        buttons_box = QWidget(self)
        self.buttons = CenteredFlowLayout(buttons_box, spacing=12)
        for button in (self.play_button, self.update_button, self.updated_button, self.notes_button, self.repo_button,
                       self.site_button, self.steam_button, self.ms_button, self.ms_open_button,
                       self.gamepass_button, self.folder_button,
                       self.edit_button,
                       self.cover_button, self.spin_button, self.roulette_button, self.complete_button,
                       self.replay_button, self.collection_button, back_button):
            self.buttons.addWidget(button)

        # Скриншот на всю ширину колонки и лента превью — как на странице игры Steam; трейлер — ▶ в шапке
        self.media_view = MediaView(self)
        self.media_view.setMinimumHeight(200)
        self.media_view.hide()
        self.strip = QWidget()
        self.strip_layout = QHBoxLayout(self.strip)
        self.strip_layout.setContentsMargins(0, 0, 0, 0)
        self.strip_layout.setSpacing(6)
        self.strip_layout.addStretch(1)
        self.strip_layout.addStretch(1)  # превью встают между двумя растяжками
        self.strip_scroll = ScrollArea(self)
        self.strip_scroll.setWidget(self.strip)
        self.strip_scroll.setWidgetResizable(True)
        self.strip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.strip_scroll.setFixedHeight(Thumb.H + 6 + 14)
        self.strip_scroll.setStyleSheet(
            "QScrollArea, QScrollArea > QWidget > QWidget {background: transparent; border: none}")
        self.strip_scroll.hide()

        self.chips_box = QWidget(self)
        self.chips = CenteredFlowLayout(self.chips_box, spacing=10)

        self.about_box = QWidget(self)
        about = QVBoxLayout(self.about_box)
        about.setContentsMargins(0, 0, 0, 0)
        about.setSpacing(8)
        self.about_title = SubtitleLabel("О проекте", self.about_box)
        self.description = plain_label("", self.about_box, selectable=True)
        self.description.setFont(resized_font(self.description.font(), 2))
        self.notes_title = SubtitleLabel("", self.about_box)
        self.notes = plain_label("", self.about_box, selectable=True)
        # Тексты с GitHub обычно по-английски — переводятся теми же средствами, что описания игр Steam
        self.translated_note = CaptionLabel("", self.about_box)
        self.original_button = TransparentPushButton("Показать оригинал", self.about_box,
                                                     fluent_icon("LANGUAGE", FIF.GLOBE))
        self.original_button.clicked.connect(self._toggle_original)
        translate_row = QHBoxLayout()
        translate_row.setContentsMargins(0, 0, 0, 0)
        translate_row.addWidget(self.translated_note)
        translate_row.addWidget(self.original_button)
        translate_row.addStretch(1)
        self.hint = plain_label("", self.about_box, caption=True)
        self.source_note = plain_label("", self.about_box, caption=True)  # откуда описание дисковой игры
        # Что пишут игроки — у дисковой игры, связанной со Steam, как на странице игры Steam
        self.players_title = SubtitleLabel("Что пишут игроки", self.about_box)
        self.players_title.hide()
        self.players_box = QVBoxLayout()
        self.players_box.setSpacing(6)
        for widget in (self.about_title, self.description, self.notes_title, self.notes):
            about.addWidget(widget)
        about.addLayout(translate_row)
        about.addWidget(self.source_note)
        about.addWidget(self.hint)
        about.addSpacing(12)
        about.addWidget(self.players_title)
        about.addLayout(self.players_box)
        # История версий — под спойлером; описания старых версий переводятся, когда спойлер раскрыли
        self.history_box = Spoiler("История версий", self.about_box)
        self.history_box.toggled.connect(lambda expanded: expanded and self._build_history())
        about.addSpacing(8)
        about.addWidget(self.history_box)
        self._show_original = False
        self._translating = set()  # ключи текстов, перевод которых уже просили за это открытие страницы
        self._pending = set()  # и которые переводятся прямо сейчас
        self._history_dirty = True

        column = QWidget(self)
        inner = QVBoxLayout(column)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(16)
        inner.addWidget(buttons_box)
        inner.addWidget(self.media_view)
        inner.addWidget(self.strip_scroll)
        inner.addWidget(self.chips_box)
        inner.addSpacing(8)
        inner.addLayout(centered(self.about_box, self.TEXT_WIDTH))

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 24)
        layout.setSpacing(16)
        layout.addWidget(self.header)
        sides = centered(column, self.CONTENT_WIDTH)
        sides.setContentsMargins(self.SIDE_MARGIN, 0, self.SIDE_MARGIN, 0)
        layout.addLayout(sides)
        layout.addStretch(1)
        self.scroll = ScrollArea(self)
        self.scroll.setWidget(content)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background: transparent; border: none}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.scroll)

    def show_port(self, port, keep_origin=False):
        if not keep_origin:  # «Изменить…» и «Найти в Steam» перерисовывают ту же страницу — откуда открыли, не меняем
            self.origin = self.win.game_origin
        self._token += 1
        self.port = port
        self._translating = set()
        self._pending = set()
        self._history_dirty = True
        self.history_box.set_expanded(False)
        self.header.set_game(port["name"])
        self.backdrop = None
        self.backdrop_anim.stop()
        self.update()
        self.scroll.verticalScrollBar().setValue(0)
        key = core.griddb_key()
        self._art_shown = {}
        for kind in core.ART_KINDS:
            # Эту игру уже открывали — фон и логотип сразу из памяти, без серого кадра; фон всё равно
            # проверяется в фоне (вдруг картинку сменили) — та же картинка второй раз не ставится
            cached = _remembered_art(port, kind)
            if cached:
                self._on_art(kind, *cached)
            # Фон (1920 px) и логотип распаковываются из файла в фоне — раньше это делалось в главном потоке,
            # и страница дёргалась при каждом открытии, даже когда картинки уже лежат в кэше
            self._run(_artwork_with_image, (dict(port), kind, key),
                      lambda result, k=kind: self._on_art(k, *result))
        about = port.get("about") or {}
        if port.get("repo") and time.time() - (about.get("fetched") or 0) > self.ABOUT_TTL:
            self._run(core.fetch_port_about, (port["repo"],), self._on_about,
                      lambda message: core.log.info("Описание порта «%s» с GitHub не загрузилось: %s",
                                                    port["name"], message))
        self.store, self.store_reviews, self.press_links = None, None, []
        self._store_translating = self._wiki_loading = False
        self._reset_media()
        clear_layout(self.players_box)
        self.players_title.hide()
        if not self.ports_page.GITHUB:
            if self.ports_page.KIND == "xbox" and port.get("ms_id") and port.get("appid"):
                # «Комбо»: описание и скриншоты — из магазина Microsoft, трейлер, отзывы и обзоры — из Steam
                self._combo = {"left": 2}
                self._run(core.msstore_details, (port["ms_id"],), lambda d: self._on_combo("ms", d),
                          lambda message: self._on_combo("ms", None, message))
                self._run(core.get_game_details, (port["appid"],), lambda d: self._on_combo("steam", d),
                          lambda message: self._on_combo("steam", None, message))
                self._run(core.get_reviews, (port["appid"],), self._on_store_reviews,
                          lambda message: core.log.warning("Отзывы Steam не загрузились: %s", message))
            elif port.get("appid"):  # связана со Steam — описание, оценки и отзывы оттуда
                self._run(core.get_game_details, (port["appid"],), self._on_store_details,
                          lambda message: self._on_store_details(None, message))
                self._run(core.get_reviews, (port["appid"],), self._on_store_reviews,
                          lambda message: core.log.warning("Отзывы Steam не загрузились: %s", message))
            elif self.ports_page.KIND == "xbox" and port.get("ms_id"):  # связана с магазином Microsoft
                self._run(core.msstore_details, (port["ms_id"],), self._on_ms_details,
                          lambda message: self._on_ms_details(None, message))
            else:
                # Без привязки — описание из Википедии. Сама программа игру с магазином Microsoft больше не
                # связывает (раньше искала точное совпадение названия): связь подменяла уже настроенные описание
                # и картинки. Связать — только самому: «Найти в магазине Microsoft»
                self._load_wiki()
        show_notes_count(self.notes_button, port)
        self.refresh()

    def _run(self, fn, args, on_done, on_fail=None):
        token = self._token
        worker = Worker(fn, *args, parent=self)
        worker.finished.connect(lambda result: token == self._token and on_done(result))
        if on_fail:
            worker.failed.connect(lambda message: token == self._token and on_fail(message))
        worker.start()

    def _on_art(self, kind, path, image=None):
        if image is None:  # картинку не распаковали заранее (выбор другого фона/логотипа) — как раньше
            image = QImage(path) if path else QImage()  # файл мог смениться под тем же именем
        elif image.isNull():
            return
        else:
            shown = getattr(self, "_art_shown", None)
            if shown is not None:  # уже показали её же из памяти при открытии — второй раз не ставим
                mark = (path, image.cacheKey())
                if shown.get(kind) == mark:
                    return
                shown[kind] = mark
        pixmap = QPixmap.fromImage(image) if not image.isNull() else QPixmap()
        if pixmap.isNull():
            return
        if kind == "hero":
            self.header.set_hero(pixmap)
            backdrop = _remembered_backdrop(path)
            if backdrop is not None:
                self._on_backdrop(backdrop)
            else:
                self._run(_backdrop_remembering, (path,), self._on_backdrop)
        else:
            self.header.set_logo(pixmap)

    def _on_about(self, about):
        if self.port is None:
            return
        self.port["about"] = about
        self.ports_page.save()
        self.refresh()

    # --- Дисковая игра: описание из Steam или из Википедии ---
    def _on_store_details(self, details, error=None):
        """Карточка магазина Steam пришла. Нет её (сняли с продажи) или Steam не ответил — описание из Википедии."""
        if error:
            core.log.warning("Страница Steam для «%s» не загрузилась: %s", self.port["name"], error)
        self.store = details or {}
        if details:
            self._show_media(details)
            name = self.port["name"]
            self.press_links = [(title, f"https://www.google.com/search?q={quote_plus(f'site:{site} {name} обзор')}")
                                for title, site in REVIEW_SITES]
            if core.needs_translation(details) and core.translation_enabled():
                self._store_translating = True  # пока показываем оригинал, перевод подставим, когда придёт
                self._run(core.translate_details, (details,), self._on_store_translated,
                          lambda message: self._on_store_translated(None))
        else:
            self._load_wiki()
        self.refresh()

    # --- Игра XBOX: описание, скриншоты и трейлеры из магазина Microsoft ---
    def _on_ms_match(self, name, found, error=None):
        """Поиск по названию: нашлась игра с тем же названием — связываем; нет — описание из Википедии."""
        port = self.port
        if port is None or port["name"] != name:
            return
        if error:  # магазин не ответил — в другой раз спросим снова, а пока Википедия
            core.log.info("Магазин Microsoft не ответил для «%s»: %s", name, error)
            self._load_wiki()
            self.refresh()
            return
        port["ms_query"] = name  # под этим названием уже искали — заново не ищем, пока не переименуют
        if found:
            port["ms_id"] = found["id"]
            core.log.info("«%s»: связана с магазином Microsoft (%s)", name, found["id"])
            self.ports_page.save()
            self._run(core.msstore_details, (found["id"],), self._on_ms_details,
                      lambda message: self._on_ms_details(None, message))
        else:
            self.ports_page.save()
            self._load_wiki()
        self.refresh()

    def _on_ms_details(self, details, error=None):
        """Карточка магазина Microsoft пришла — как карточка Steam: скриншоты, трейлер, описание, плашки."""
        if error:
            core.log.warning("Магазин Microsoft для «%s» не ответил: %s", self.port["name"], error)
        self.store = details or {}
        if details:
            self._show_media(details)
        else:
            self._load_wiki()
        self.refresh()

    def _on_combo(self, part, details, error=None):
        """Игра XBOX «комбо»: ждём обе карточки, потом собираем одну — текст и скриншоты из магазина Microsoft,
        трейлер, Metacritic и обзоры — из Steam. Не ответил один магазин — показываем то, что дал другой."""
        if error:
            core.log.warning("%s для «%s» не ответил: %s", "Магазин Microsoft" if part == "ms" else "Steam",
                             self.port["name"], error)
        self._combo[part] = details or {}
        self._combo["left"] -= 1
        if self._combo["left"]:
            return
        ms, steam = self._combo.get("ms") or {}, self._combo.get("steam") or {}
        if not ms:
            self._on_store_details(steam or None)  # магазин Microsoft молчит — как обычная игра, связанная со Steam
            return
        merged = dict(ms, steam=bool(steam))
        if steam:
            merged.update(movies=steam.get("movies") or [], metacritic=steam.get("metacritic"),
                          metacritic_url=steam.get("metacritic_url"))
            name = self.port["name"]
            self.press_links = [(title, f"https://www.google.com/search?q={quote_plus(f'site:{site} {name} обзор')}")
                                for title, site in REVIEW_SITES]
        self.store = merged
        self._show_media(merged)
        self.refresh()

    def _on_store_translated(self, details):
        self._store_translating = False
        if details:
            self.store = dict(details, translated=True)
        self.refresh()

    def _on_store_reviews(self, reviews):
        self.store_reviews = reviews or None
        clear_layout(self.players_box)
        excerpts = (reviews or {}).get("excerpts") or []
        self.players_title.setVisible(bool(excerpts))
        for review in excerpts:
            verdict = "👍 Рекомендует" if review["up"] else "👎 Не рекомендует"
            meta = f"{verdict} · {review['hours']:g} ч в игре".replace(".", ",")
            if review.get("translated"):
                meta += " · переведено"
            self.players_box.addWidget(plain_label(meta, self.about_box, caption=True))
            self.players_box.addWidget(plain_label(f"«{review['text']}»", self.about_box))
            self.players_box.addSpacing(10)
        self.refresh()

    def _wiki(self):
        """Статья из Википедии для этого названия игры, если нашлась."""
        wiki = self.port.get("wiki") or {}
        fresh = wiki.get("v") == self.WIKI_VERSION and wiki.get("query") == self.port["name"]
        return wiki if fresh and wiki.get("found") else None

    def _load_wiki(self):
        """Описание из Википедии — раз в WIKI_TTL; переименовали игру — сразу заново, по новому названию."""
        wiki = self.port.get("wiki") or {}
        if (wiki.get("v") == self.WIKI_VERSION and wiki.get("query") == self.port["name"]
                and time.time() - (wiki.get("fetched") or 0) < self.WIKI_TTL):
            return
        name = self.port["name"]
        self._wiki_loading = True
        self._run(core.fetch_wiki_summary, (name,), lambda found: self._on_wiki(name, found),
                  lambda message: self._on_wiki_failed(name, message))

    def _on_wiki(self, name, found):
        self._wiki_loading = False
        self.port["wiki"] = dict(found or {}, query=name, found=bool(found), fetched=int(time.time()),
                                 v=self.WIKI_VERSION)
        self.ports_page.save()
        self.refresh()

    def _on_wiki_failed(self, name, message):
        self._wiki_loading = False
        core.log.info("Описание «%s» из Википедии не загрузилось: %s", name, message)
        self.refresh()

    def refresh(self):
        """Кнопки, плашки и тексты — по тому, что известно о порте сейчас."""
        port = self.port
        if port is None:
            return
        disc = not self.ports_page.GITHUB
        kind, launch = self.ports_page.KIND, self.ports_page.LAUNCH
        latest = port.get("latest") or {}
        completed = bool(port.get("completed_at"))
        update = core.port_has_update(port) and not completed  # пройденную обновлять незачем
        self.update_button.setVisible(update)
        self.updated_button.setVisible(update)
        # Игру XBOX на ПК не запустить — «Играть» у неё нет, но пройденная, как и остальные, показывает
        # неактивную кнопку с кубком «Пройдена»
        self.play_button.setVisible(launch or completed)
        self.play_button.setEnabled(not completed)
        self.play_button.setText("Пройдена" if completed else "Играть")
        self.play_button.setIcon(trophy_icon() if completed else FIF.PLAY)
        self.play_button.setToolTip(completed_text(port)[:1].upper() + completed_text(port)[1:]
                                    + ". Снова играть — «Вернуть в игру»" if completed else "")
        self.complete_button.setIcon(trophy_icon())  # цвет — под тему, её могли сменить
        self.complete_button.setVisible(not completed)
        self.replay_button.setVisible(completed)
        self.repo_button.setVisible(bool(port.get("repo")))
        self.folder_button.setVisible(launch)
        self.folder_button.setText("Папка с игрой" if kind == "emu" else "Открыть папку")
        site = core.emulator_site(port.get("emulator")) if kind == "emu" else ""
        self.site_button.setVisible(bool(site))
        if site:
            self.site_button.setToolTip(f"{core.emulator_title(port.get('emulator'))} — {site}")
        self.gamepass_button.setVisible(kind == "xbox")
        if kind == "xbox":
            self.gamepass_button.setText("Убрать Game Pass" if port.get("game_pass") else "Отметить Game Pass")
            self.gamepass_button.setToolTip("Игра из подписки Game Pass — на обложке зелёная рамка «GAME PASS»")
        self.steam_button.setVisible(disc and not port.get("appid"))
        # Найти в магазине Microsoft — пока игра с ним не связана; связана — «Открыть…», а связать с другой игрой
        # или отвязать — правый клик по игре в списке, как со Steam
        self.ms_button.setVisible(kind == "xbox" and not port.get("ms_id"))
        self.ms_button.setText("Найти в магазине Microsoft")
        self.ms_open_button.setVisible(kind == "xbox" and bool(self.ports_page.ms_store_url(port)))
        if kind == "xbox":  # «Установить на Xbox» / «Купить в Microsoft Store» — по галочке «Куплена»
            text, icon, tip = self.ports_page.ms_store_action(port)
            self.ms_open_button.setText(text)
            self.ms_open_button.setIcon(icon)
            self.ms_open_button.setToolTip(tip)
        origin = self.origin
        self.collection_button.setVisible(origin is not None)
        if origin is not None:
            self.collection_button.setText(f"К коллекции «{origin['name']}»")
        # «Крутить ещё» — когда эта игра сама крутится в рулетке
        self.spin_button.setVisible(any(g is port for g in self.win.roulette_games()))
        self.roulette_button.setVisible(not completed and not self.win.roulette.has(port))
        self.buttons.invalidate()

        # Дисковая игра: карточка Steam (если связана и Steam её отдал), у игры XBOX — ещё и карточка магазина
        # Microsoft; иначе статья из Википедии
        ms = kind == "xbox" and bool(port.get("ms_id"))
        store = (self.store or None) if disc and (port.get("appid") or ms) else None
        ms_card = bool(store and store.get("source") == "msstore")
        wiki = self._wiki() if disc and not store else None
        searching = kind == "xbox" and not port.get("appid") and not port.get("ms_id") \
            and port.get("ms_query") != port["name"]
        loading = bool(disc and not store and not wiki and (
            ((port.get("appid") or ms) and self.store is None) or self._wiki_loading or searching))

        clear_layout(self.chips)
        if kind == "emu":
            system = port.get("system") or "other"
            chips = [InfoChip("Консоль", core.emu_system_title(system), None, self.chips_box),
                     InfoChip("Эмулятор", core.emulator_title(port.get("emulator"), port["exe"]), site or None,
                              self.chips_box),
                     InfoChip("Образ", os.path.basename(port.get("rom") or "") or "не выбран", None, self.chips_box)]
            discs = core.game_discs(port)
            if len(discs) > 1:
                number = next((i for i, d in enumerate(discs, 1) if core.same_path(d, port.get("rom"))), 1)
                chips.append(InfoChip("Диски", f"{len(discs)} · сейчас диск {number}", None, self.chips_box))
                if not completed:
                    self.play_button.setToolTip(f"Дисков у игры: {len(discs)} — программа спросит, какой вставить")
        elif kind == "xbox":
            chips = [InfoChip("Платформа", "Xbox · Game Pass" if port.get("game_pass") else "Xbox", None,
                              self.chips_box)]
        else:
            chips = [InfoChip("Запуск", os.path.basename(port["exe"]), None, self.chips_box)]
        if self.win.play_tracker.playing(port):
            chips.append(InfoChip("Наиграно", "играете сейчас", None, self.chips_box))
        elif port.get("playtime"):
            played = core.playtime_text(port["playtime"])
            if port.get("last_played"):
                played += " · последний раз " + time.strftime("%d.%m.%Y", time.localtime(port["last_played"]))
            chips.append(InfoChip("Наиграно", played, None, self.chips_box))
        if completed:
            chips.append(InfoChip("Пройдена", time.strftime("%d.%m.%Y", time.localtime(port["completed_at"])), None,
                                  self.chips_box))
        if port.get("installed_tag"):
            chips.append(InfoChip("Версия у вас", port["installed_tag"], None, self.chips_box))
        if latest.get("tag"):
            value = latest["tag"] + (f" · {latest['published']}" if latest.get("published") else "")
            chips.append(InfoChip("Последняя на GitHub", value, latest.get("url"), self.chips_box))
        if store:
            release = (store.get("release_date") or "") + (" (ещё не вышла)" if store.get("coming_soon") else "")
            for caption, value in (("Жанры", ", ".join(store.get("genres") or [])), ("Дата выхода", release),
                                   ("Разработчик", ", ".join(store.get("developers") or [])),
                                   ("Издатель", ", ".join(store.get("publishers") or []) if ms_card else "")):
                if value.strip():
                    chips.append(InfoChip(caption, value, None, self.chips_box))
        if ms_card:
            chips.append(InfoChip("Магазин Microsoft", "Страница игры", store.get("url"), self.chips_box))
        if store and port.get("appid") and (not ms_card or store.get("steam")):
            reviews = self.store_reviews or {}
            if reviews.get("total"):
                percent = round(100 * reviews["positive"] / reviews["total"])
                count = f"{reviews['total']:,}".replace(",", " ")
                value = f"{reviews['score']} · {percent}% из {count}" if reviews.get("score") else f"{percent}% из {count}"
                chips.append(InfoChip("Отзывы в Steam", value,
                                      f"https://store.steampowered.com/app/{port['appid']}/#app_reviews_hash",
                                      self.chips_box))
            if store.get("metacritic"):
                chips.append(InfoChip("Metacritic", f"{store['metacritic']} из 100", store.get("metacritic_url"),
                                      self.chips_box))
            chips.append(InfoChip("Магазин Steam", "Страница игры",
                                  f"https://store.steampowered.com/app/{port['appid']}/", self.chips_box))
            for title, url in self.press_links:
                chips.append(InfoChip("Обзор", title, url, self.chips_box))
        chips.append(InfoChip("How Long To Beat", "Сколько проходить", hltb_url(port["name"]), self.chips_box))
        if kind == "disc":  # как запустить старую игру на современной системе
            chips.append(InfoChip("PCGamingWiki", "Исправления и улучшения", pcgamingwiki_url(port["name"]),
                                  self.chips_box))
        if wiki:
            chips.append(InfoChip("Википедия", wiki.get("title") or "Статья", wiki.get("url"), self.chips_box))
        for chip in chips:
            chip.linkClicked.connect(self._open_link)
            self.chips.addWidget(chip)
        self.chips.invalidate()

        if disc:
            if store:
                description, notes = store.get("description") or "", store.get("about") or ""
            else:
                description, notes = (wiki or {}).get("text") or "", ""
            own = [] if store else [description]  # Википедию переводим сами; карточку Steam переводит core
            self.about_title.setText("Об игре")
            self.notes_title.setText("")
        else:
            description = (port.get("about") or {}).get("description", "")
            notes = latest.get("notes") or ""
            own = [description, notes]
            title = latest.get("title") or latest.get("tag") or ""
            self.about_title.setText("О проекте")
            self.notes_title.setText(f"Что нового в {title}" if title else "")
        shown = description if store else self._shown(description)
        self.about_title.setVisible(bool(description) or loading)
        self.description.setText(shown or ("Загружаю описание…" if loading else ""))
        self.description.setVisible(bool(description) or loading)
        self.notes_title.setVisible(bool(notes) and bool(self.notes_title.text()))
        self.notes.setText(notes if store else self._shown(notes))
        self.notes.setVisible(bool(notes))
        self._translate(own)
        self._update_translate_row(own)
        if store:  # перевод карточки Steam — как на странице игры Steam, без «Показать оригинал»
            note = "Перевожу описание на русский…" if self._store_translating else (
                "Описание переведено автоматически" if store.get("translated") else "")
            self.translated_note.setText(note)
            self.translated_note.setVisible(bool(note))
            self.original_button.hide()
        source = ""
        if ms_card and description and store.get("steam"):
            source = "Описание и скриншоты — из магазина Microsoft; трейлер, оценки и отзывы — из Steam."
        elif ms_card and description:
            source = "Описание и скриншоты — из магазина Microsoft."
        elif store and description:
            source = "Описание, оценки и отзывы — из магазина Steam."
        elif wiki:
            source = f"Описание — из Википедии, статья «{wiki.get('title', '')}»."
        self.source_note.setText(source)
        self.source_note.setVisible(bool(source))

        history = self._history()
        self.history_box.setVisible(len(history) > 1)
        self.history_box.set_title(f"История версий ({len(history)})")
        self._history_dirty = True
        if self.history_box.expanded:
            self._build_history()
        if disc:  # обновлений с GitHub у дисковых игр нет — подсказка только о том, почему нет описания
            asked = (port.get("wiki") or {}).get("query") == port["name"]
            if description or loading:
                hint = ""
            elif not asked:
                hint = "Описание не загрузилось: Википедия не ответила. Откройте страницу игры чуть позже."
            elif port.get("appid"):
                hint = ("Магазин Steam не отдаёт страницу этой игры, а в Википедии статьи о ней не нашлось. "
                        "Связать с другой игрой Steam — правый клик по игре → «Найти в Steam».")
            else:
                hint = ("Описания нет: игра не связана с магазином Steam, а в Википедии статьи о ней не нашлось. "
                        "Есть в Steam — нажмите «Найти в Steam». Нашлось не то или ничего — поправьте название: "
                        "«Изменить…».")
            if kind == "xbox" and hint and not port.get("appid"):
                hint = ("Описания нет: в магазине Microsoft игра с таким названием не нашлась, в Википедии — тоже. "
                        "Найдите её сами: «Найти в магазине Microsoft» или «Найти в Steam».")
        elif update:
            hint = (f"Вышла новая версия {latest['tag']} (у вас {port['installed_tag']}). Обновление скачиваете "
                    "и ставите вы сами — со страницы релиза. Когда обновите, нажмите «Я обновил» или просто "
                    "запустите игру: программа заметит новый файл запуска.")
        elif not port.get("repo"):
            hint = ("Ссылки на проект на GitHub нет — проверять обновления не по чему. Добавить: «Изменить…».")
        elif port.get("check_error"):
            hint = f"Обновления не проверились: {port['check_error']}"
        elif latest.get("tag"):
            hint = "У вас последняя версия."
        else:
            hint = "Обновления ещё не проверялись — это случится само, в течение нескольких минут."
        self.hint.setText(hint)
        self.hint.setVisible(bool(hint))

    def _open_link(self, url):
        # Релизы GitHub качают в обычном браузере, How Long To Beat ломается во встроенном; остальное
        # (PCGamingWiki) — как выбрано в «Настройках» → «Открывать ссылки»
        if url.startswith("https://github.com/") or external_only(url) or not self.win.web_page:
            QDesktopServices.openUrl(QUrl(url))
            return
        choice = link_choice(self.win, url)
        if choice == "outside":
            QDesktopServices.openUrl(QUrl(url))
        elif choice == "inside":
            self.win.open_web(url)

    def _spin_again(self):
        self.win.switchTo(self.win.home_page)
        self.win.home_page.spin_again()

    def _open_site(self):
        site = core.emulator_site((self.port or {}).get("emulator"))
        if site:  # только https из таблицы эмуляторов — не из файла списка
            QDesktopServices.openUrl(QUrl(site))

    # --- Скриншоты и трейлер из магазина Steam ---
    def _reset_media(self):
        self.stop_video()
        self.media, self._wanted = [], None
        self.pixmaps.clear()
        self.loader.clear()
        for thumb in self.thumbs:
            self.strip_layout.removeWidget(thumb)  # сразу, иначе новые превью встанут вперемешку со старыми
            thumb.deleteLater()
        self.thumbs, self.trailer_sources = [], []
        self.header.set_trailer(False)
        self.media_view.hide()
        self.strip_scroll.hide()

    def _show_media(self, details):
        """Игра связана со Steam — её скриншоты лентой и трейлер (▶ в шапке), как на странице игры Steam."""
        self.trailer_sources = [url for movie in details.get("movies") or []
                                for url in (movie.get("sources") or [movie.get("url")]) if url]
        self.header.set_trailer(bool(self.trailer_sources))
        self.media = [{"thumb": s["thumb"], "full": s["full"]} for s in details.get("screenshots") or []]
        for i, item in enumerate(self.media):
            thumb = Thumb(False, self.strip)
            thumb.clicked.connect(lambda i=i: self.select(i))
            self.strip_layout.insertWidget(i + 1, thumb)  # после левой растяжки
            self.thumbs.append(thumb)
            if item["thumb"]:
                self.loader.request(item["thumb"])
        self.media_view.setVisible(bool(self.media))
        self.strip_scroll.setVisible(len(self.media) > 1)
        if self.media:
            self.select(0)
            QTimer.singleShot(0, self._fit_media)

    def select(self, index):
        item = self.media[index]
        for i, thumb in enumerate(self.thumbs):
            thumb.set_selected(i == index)
        self._wanted = item["full"]
        if item["full"] in self.pixmaps:
            self.media_view.show_pixmap(self.pixmaps[item["full"]])
            return
        preview = self.pixmaps.get(item["thumb"])
        if preview:
            self.media_view.show_pixmap(preview)
        else:
            self.media_view.show_text("Загружаю…")
        self.loader.request(item["full"], front=True)

    def _on_image(self, url, content):
        pixmap = QPixmap()
        if not content or not pixmap.loadFromData(content):
            return
        self.pixmaps[url] = pixmap
        for item, thumb in zip(self.media, self.thumbs):
            if item["thumb"] == url:
                thumb.set_pixmap(pixmap)
        if url == self._wanted:
            self.media_view.show_pixmap(pixmap)

    def play_trailer(self):
        if not self.trailer_sources or self.port is None:
            return
        if self.overlay is None:
            self.overlay = VideoOverlay(self.win)
            self.overlay.failed.connect(lambda: notify(
                "warning", self.win, "Трейлер не воспроизводится",
                "Проигрыватель не открыл видео из Steam. Трейлер можно посмотреть в магазине Steam."))
            self.overlay.closed.connect(lambda: self.header.hold_movie(False))
        self.header.hold_movie(True)
        self.overlay.play(self.trailer_sources, self.port["name"], self.backdrop)

    def stop_video(self):
        if self.overlay:
            self.overlay.close_video()

    def _fit_media(self):
        # 16:9 по ширине страницы, но не выше ~60% окна — как на странице игры Steam
        width = self.media_view.width()
        limit = max(220, round(self.scroll.viewport().height() * 0.6))
        self.media_view.setFixedHeight(max(220, min(round(width * 9 / 16), limit)))

    def hideEvent(self, event):
        super().hideEvent(event)
        self.stop_video()

    # --- Перевод ---
    # Переводы хранятся в порте ("translations": {ключ текста: перевод}): второй раз страница открывается
    # сразу на русском. Ключ — от самого текста, поэтому сменилось описание на GitHub — переводится заново.
    def _translation(self, text):
        return (self.port.get("translations") or {}).get(text_key(text)) if text and self.port else None

    def _shown(self, text):
        translated = None if self._show_original else self._translation(text)
        return translated or text

    def _translate(self, texts):
        """Перевести тексты, которых ещё нет на русском, — в фоне, по одному разу за открытие страницы."""
        if self.port is None or not core.translation_enabled():
            return
        wanted = []
        for text in texts:
            key = text_key(text) if text else None
            if key and key not in self._translating and core.needs_russian(text) and not self._translation(text):
                self._translating.add(key)
                wanted.append(text)
        if wanted:
            self._pending |= {text_key(t) for t in wanted}
            self._run(_translate_texts, (wanted,), self._on_translated)

    def _on_translated(self, result):
        self._pending -= set(result["tried"])
        if self.port is None:
            return
        if result["done"]:
            translations = dict(self.port.get("translations") or {})
            translations.update(result["done"])
            keep = {text_key(t) for t in self._port_texts() if t}
            self.port["translations"] = {k: v for k, v in translations.items() if k in keep}
            self.ports_page.save()
        self.refresh()

    def _port_texts(self):
        port = self.port
        return [(port.get("about") or {}).get("description", ""), (port.get("latest") or {}).get("notes", ""),
                (port.get("wiki") or {}).get("text", "")] + [item.get("notes", "") for item in port.get("history") or []]

    def _update_translate_row(self, texts):
        texts = list(texts) + ([item.get("notes", "") for item in self._history()] if self.history_box.expanded
                               else [])
        translated = any(self._translation(t) for t in texts if t)
        waiting = bool(self._pending & {text_key(t) for t in texts if t})
        if waiting and not translated:
            self.translated_note.setText("Перевожу описание на русский…")
        elif self._show_original:
            self.translated_note.setText("Оригинал с GitHub" if self.ports_page.GITHUB else "Оригинал из Википедии")
        else:
            self.translated_note.setText("Переведено автоматически" if translated else "")
        self.translated_note.setVisible(bool(self.translated_note.text()))
        self.original_button.setVisible(translated)
        self.original_button.setText("Показать перевод" if self._show_original else "Показать оригинал")

    def _toggle_original(self):
        self._show_original = not self._show_original
        self.refresh()

    # --- История версий ---
    def _history(self):
        if self.port is None:
            return []
        history = list(self.port.get("history") or [])
        latest = self.port.get("latest") or {}
        if latest.get("tag") and not any(item.get("tag") == latest["tag"] for item in history):
            history.insert(0, latest)
        return history

    HISTORY_TRANSLATE = 10  # переводим описания стольких последних версий — старые редко кому нужны

    def _build_history(self):
        if not self._history_dirty or self.port is None:
            return
        self._history_dirty = False
        body, layout = self.history_box.body, self.history_box.body_layout
        clear_layout(layout)
        history = self._history()
        installed = self.port.get("installed_tag")
        for item in history:
            title = item.get("title") or ""
            head = plain_label(item["tag"] + (f" — {title}" if title and title != item["tag"] else ""), body)
            head.setFont(resized_font(head.font(), 1))
            head_font = head.font()
            head_font.setBold(True)
            head.setFont(head_font)
            meta = [item["published"]] if item.get("published") else []
            if item["tag"] == installed:
                meta.append("у вас эта версия")
            if item.get("prerelease"):
                meta.append("предварительная")
            layout.addWidget(head)
            if meta:
                layout.addWidget(plain_label(" · ".join(meta), body, caption=True))
            layout.addWidget(plain_label(self._shown(item.get("notes") or "") or "Описания у этой версии нет.", body,
                                         selectable=True))
            layout.addSpacing(10)
        self._translate([item.get("notes") for item in history[:self.HISTORY_TRANSLATE]])
        self._update_translate_row([(self.port.get("about") or {}).get("description", ""),
                                    (self.port.get("latest") or {}).get("notes", "")])

    # --- Подложка, как у страницы игры ---
    def _on_backdrop(self, path):
        pixmap = QPixmap.fromImage(QImage(path)) if path else QPixmap()  # файл мог смениться под тем же именем
        if pixmap.isNull():
            return
        self.backdrop = pixmap
        self.backdrop_anim.stop()
        self.backdrop_anim.start()

    def _set_backdrop_opacity(self, value):
        self.backdrop_opacity = value
        self.update()

    def paintEvent(self, event):
        GamePage.paintEvent(self, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, lambda: self.header.fit_width(self.scroll.viewport().width()))
        if self.media:
            QTimer.singleShot(0, self._fit_media)


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .common import notify
    from .player import fluent_icon
    from .media import HeroHeader, ImageLoader, MediaView, Thumb
    from .game_widgets import (
        CenteredFlowLayout, InfoChip, REVIEW_SITES, Spoiler, VideoOverlay, centered, clear_layout, resized_font,
        step_art
    )
    from .notes import open_notes, show_notes_count
    from .port_widgets import (
        _translate_texts, completed_text, external_only, hltb_url, link_choice, pcgamingwiki_url, plain_label,
        text_key, trophy_icon
    )
